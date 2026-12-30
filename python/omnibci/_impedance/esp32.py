"""ESP32 firmware scans and host A9 measurements, including safe restoration."""

from __future__ import annotations

import math
from dataclasses import replace
from typing import TYPE_CHECKING, Callable

from .. import _native, impedance
from ..config import _IMPEDANCE_MODES, FrontendConfig, _timeout
from ..models import ImpedanceResult, ImpedanceScanResult
from .common import (
    collect_window,
    estimate,
    recover,
    stop_acquisition,
    stop_before_measurement,
    validate_window,
)

if TYPE_CHECKING:
    from ..api import Board

_LEAD_OFF_TIMEOUT_S = 3.0


def measure(
    board: Board,
    *,
    mask: int | None = None,
    series_kohm: float | None = None,
    window_seconds: float = 4.0,
    timeout: float = 15.0,
) -> ImpedanceResult:
    """Measure ESP32 electrode impedance, then leave acquisition stopped.

    The whole transaction holds the Board lock: confirm the current
    configuration, stop streaming, disable BIAS feedback and enable 31.25 Hz
    lead-off on the selected enabled channels, read the requested sample window,
    stop, disable lead-off, and restore the original configuration. The
    board stays ready; call start() to resume EEG.

    ``window_seconds`` selects 1 to 60 seconds of sample positions
    (default 4), rounded up to a whole sample. It is not a settling delay.
    ``timeout`` is a separate collection deadline; allow enough time for
    the window and delivery overhead. Control timeouts remain separate.

    ``mask`` is an 8-bit channel mask, intersected with the enabled
    channels; it defaults to every enabled channel. ``series_kohm``
    defaults to 9.98 kOhm for SRB1 and 4.40 kOhm for SRB2. ``timeout``
    bounds collection of the window. If cleanup cannot confirm LOFF off
    or the restored configuration, the exception carries a note and the
    Board is closed.
    """
    window_seconds = validate_window(window_seconds)
    timeout = _timeout(timeout)
    with board._lock:
        original, mask, series_kohm = _measurement_config(board, mask, series_kohm)
        _prepare(board, original)
        return _measure_a9(board, original, mask, series_kohm, window_seconds, timeout)


def _measurement_config(
    board: Board, mask: int | None, series_kohm: float | None
) -> tuple[FrontendConfig, int, float]:
    if mask is not None and (type(mask) is not int or not 0 <= mask <= 0xFF):
        raise ValueError("mask must be an integer in [0, 255]")
    if series_kohm is not None and (
        isinstance(series_kohm, bool)
        or not isinstance(series_kohm, (int, float))
        or not math.isfinite(series_kohm)
        or not 0.0 <= series_kohm <= 1000.0
    ):
        raise ValueError("series_kohm must be finite and within [0, 1000]")

    board._ensure_open()
    if board._device_type != "eeg8":
        raise _native.ConfigurationError("ESP32 impedance scan requires an ESP32 board")
    original = board.get_config()
    if not isinstance(original, FrontendConfig) or not original.verified:
        raise _native.InvalidStateError("frontend configuration has not been confirmed")
    if original.mode not in _IMPEDANCE_MODES:
        raise _native.ConfigurationError(
            "impedance requires both_bias, eeg or no_bias mode"
        )
    effective_mask = (
        original.enabled_mask if mask is None else mask
    ) & original.enabled_mask
    if effective_mask == 0:
        raise ValueError("mask must select at least one enabled channel")
    if series_kohm is None:
        series_kohm = (
            impedance.LEAD_OFF_SERIES_SRB2_KOHM
            if original.reference == "srb2"
            else impedance.LEAD_OFF_SERIES_SRB1_KOHM
        )
    else:
        series_kohm = float(series_kohm)
    return original, effective_mask, series_kohm


def _prepare(board: Board, original: FrontendConfig) -> None:
    try:
        stop_before_measurement(board)
    except BaseException as primary:
        recover(board, original, primary, excitation_started=False)
        raise


def _measure_a9(
    board: Board,
    original: FrontendConfig,
    mask: int,
    series_kohm: float,
    window_seconds: float,
    timeout: float,
    *,
    settle_samples: int = 0,
) -> ImpedanceResult:
    """Run one host-controlled window after a confirmed stop."""
    measurement = replace(original, bias_mask=0)
    try:
        board.configure(measurement)
        if board.get_config() != measurement:
            raise _native.ConfigurationError(
                "impedance measurement configuration readback does not match"
            )
        _set_lead_off(board, mask)
        board.start()
        window = collect_window(
            board, timeout, window_seconds, settle_samples=settle_samples
        )
        stop_acquisition(board)
        # Confirmed LOFF disable also clears the SDK's isolated impedance
        # queue. A BLE stop can deliver more than the live queue limit.
        _set_lead_off(board, 0)
        board.configure(original)
        if board.get_config() != original:
            raise _native.TransportError(
                "restored frontend configuration readback does not match"
            )
    except BaseException as primary:
        recover(
            board,
            original,
            primary,
            excitation_started=True,
            disable_lead_off=lambda: _set_lead_off(board, 0),
        )
        raise
    return estimate(window, mask, series_kohm)


def scan(
    board: Board,
    *,
    mask: int | None = None,
    series_kohm: float | None = None,
    window_seconds: float = impedance.ESP32_SCAN_WINDOW_SECONDS,
    settle_samples: int = impedance.ESP32_SCAN_SETTLE_SAMPLES,
    open_threshold_kohm: float = impedance.ESP32_SCAN_OPEN_KOHM,
    timeout: float = 15.0,
    on_channel: Callable[[int, float | None, bool, bool], None] | None = None,
) -> ImpedanceScanResult:
    window_seconds = validate_window(window_seconds)
    if type(settle_samples) is not int or settle_samples < 0:
        raise ValueError("settle_samples must be a non-negative integer")
    if (
        isinstance(open_threshold_kohm, bool)
        or not isinstance(open_threshold_kohm, (int, float))
        or not math.isfinite(open_threshold_kohm)
        or open_threshold_kohm <= 0.0
    ):
        raise ValueError("open_threshold_kohm must be finite and positive")
    open_threshold_kohm = float(open_threshold_kohm)
    timeout = _timeout(timeout)
    with board._lock:
        original, effective_mask, resolved_series = _measurement_config(
            board, mask, series_kohm
        )
        _prepare(board, original)
        try:
            firmware = board._device.scan_impedance_esp32(
                effective_mask, resolved_series, timeout
            )
        except BaseException as primary:
            # The SDK owns EXIT. Never issue A9 or rewrite BIAS on this path.
            try:
                ready = board.snapshot.state == "ready"
            except BaseException as error:
                primary.add_note(f"firmware scan state unavailable: {error}")
                ready = False
            if not ready:
                primary.add_note(
                    "firmware scan did not confirm a ready state; session closed"
                )
                board._isolate(primary)
            raise

        values: list[float | None] = [None] * 8
        raw_values: list[float | None] = [None] * 8
        open_mask = 0
        clipped_mask = 0
        unmeasured_mask = 0
        if firmware is not None:
            if len(firmware) == 4:
                estimates, opened, clipped, unmeasured_mask = firmware
            else:
                estimates, opened, clipped = firmware

        channels = (ch for ch in range(8) if effective_mask & (1 << ch))
        for index, channel in enumerate(channels):
            bit = 1 << channel
            if firmware is None:
                # The first stop also covered the read-only capability check.
                if index:
                    _prepare(board, original)
                result = _measure_a9(
                    board,
                    original,
                    bit,
                    resolved_series,
                    window_seconds,
                    timeout,
                    settle_samples=settle_samples,
                )
                raw_val = result.values_kohm[channel]
                is_clipped = bool(result.clipped_mask & bit)
                firmware_open = False
            else:
                raw_val = estimates[channel]
                is_clipped = bool(clipped & bit)
                firmware_open = bool((opened | unmeasured_mask) & bit)
            is_open = (
                firmware_open
                or is_clipped
                or raw_val is None
                or raw_val >= open_threshold_kohm
            )
            connected_val = None if is_open else raw_val
            raw_values[channel] = raw_val
            values[channel] = connected_val
            if is_clipped:
                clipped_mask |= bit
            if is_open:
                open_mask |= bit
            if on_channel is not None:
                on_channel(channel + 1, connected_val, is_open, is_clipped)

        return ImpedanceScanResult(
            mask=effective_mask,
            series_kohm=resolved_series,
            values_kohm=tuple(values),
            raw_values_kohm=tuple(raw_values),
            open_mask=open_mask,
            clipped_mask=clipped_mask,
            open_threshold_kohm=open_threshold_kohm,
            unmeasured_mask=unmeasured_mask,
        )


def _set_lead_off(board: Board, mask: int) -> None:
    # The native call waits for a fresh 0xA9 readback matching the mask and
    # the confirmed reference, mode and enabled channels.
    board._device.set_lead_off(mask, _LEAD_OFF_TIMEOUT_S)
