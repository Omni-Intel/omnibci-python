"""STM32 configuration, measurement and recovery with confirmed readback."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from .. import _native, impedance
from ..config import _IMPEDANCE_MODES, Stm32Config, _timeout
from ..models import ImpedanceResult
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


def measure(
    board: Board,
    *,
    mask: int | None = None,
    series_kohm: float | None = None,
    window_seconds: float = 4.0,
    timeout: float = 15.0,
) -> ImpedanceResult:
    """Measure STM32 electrode impedance, then leave acquisition stopped.

    The whole transaction holds the Board lock: confirm the current
    configuration, stop streaming, enable 31.25 Hz lead-off on the selected
    enabled channels with BIAS feedback off, read the requested sample window,
    stop, and restore the original configuration with LOFF disabled. The
    board stays ready; call start() to resume EEG.

    ``window_seconds`` selects 1 to 60 seconds of sample positions
    (default 4), rounded up to a whole sample. It is not a settling delay.
    ``timeout`` is a separate collection deadline; allow enough time for
    the window and delivery overhead. Control timeouts remain separate.

    ``mask`` is a 32-bit channel mask, intersected with the enabled
    channels; it defaults to every enabled channel. ``series_kohm``
    defaults to 9.98 kOhm. ``timeout`` bounds collection of the window.
    """
    window_seconds = validate_window(window_seconds)
    timeout = _timeout(timeout)
    if series_kohm is None:
        series_kohm = impedance.DEFAULT_SERIES_KOHM
    elif (
        isinstance(series_kohm, bool)
        or not isinstance(series_kohm, (int, float))
        or not 0.0 <= series_kohm <= 1000.0
    ):
        raise ValueError("series_kohm must be finite and within [0, 1000]")
    else:
        series_kohm = float(series_kohm)
    if mask is not None and (type(mask) is not int or not 0 <= mask <= 0xFFFFFFFF):
        raise ValueError("mask must be an integer in [0, 4294967295]")

    with board._lock:
        board._ensure_open()
        if board._device_type != "eeg32":
            raise _native.ConfigurationError(
                "impedance measurement requires an STM32 board"
            )
        original = board.get_config()
        if not isinstance(original, Stm32Config) or not original.verified:
            raise _native.InvalidStateError(
                "STM32 configuration has not been confirmed"
            )
        if original.mode not in _IMPEDANCE_MODES:
            raise _native.ConfigurationError(
                "impedance requires both_bias, eeg or no_bias mode"
            )
        effective_mask = (
            original.enabled_mask if mask is None else mask
        ) & original.enabled_mask
        if effective_mask == 0:
            raise ValueError("mask must select at least one enabled channel")
        measurement = replace(original, loff_mask=effective_mask, bias_mask=0)
        restore = replace(original, loff_mask=0)

        excitation_started = False
        try:
            stop_before_measurement(board)
            excitation_started = True
            board.configure(measurement)
            if board.get_config() != measurement:
                raise _native.ConfigurationError(
                    "impedance measurement configuration readback does not match"
                )
            board.start()
            window = collect_window(board, timeout, window_seconds)
            stop_acquisition(board)
            _discard_tail(board)
            board.configure(restore)
            if board.get_config() != restore:
                raise _native.TransportError(
                    "restored STM32 configuration readback does not match"
                )
        except BaseException as primary:
            recover(
                board,
                restore,
                primary,
                excitation_started,
                drain=lambda: _discard_tail(board),
            )
            raise
        return estimate(window, effective_mask, series_kohm)


def _discard_tail(board: Board) -> None:
    """Drain STM32 measurement batches from its shared EEG queue."""
    board._clear_pending()
    try:
        # The native queue holds at most 128 batches after confirmed STOP.
        for _ in range(129):
            board.read(None, timeout=0.001)
    except _native.DeviceTimeoutError:
        return
    raise _native.TransportError("impedance sample queue did not drain after stop")
