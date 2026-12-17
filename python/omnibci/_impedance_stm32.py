"""STM32 configuration, measurement and recovery with confirmed readback."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from . import _native, impedance
from ._impedance import (
    collect_window,
    discard_tail,
    stop_acquisition,
    stop_before_measurement,
    validate_window,
)
from .config import _IMPEDANCE_MODES, Stm32Config, _timeout
from .models import ImpedanceResult

if TYPE_CHECKING:
    from .api import Board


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
        if board._device_type != "stm32":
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
            board._pending.clear()
            excitation_started = True
            board.configure(measurement)
            if board.get_config() != measurement:
                raise _native.ConfigurationError(
                    "impedance measurement configuration readback does not match"
                )
            board.start()
            window = collect_window(board, timeout, window_seconds)
            stop_acquisition(board)
        except BaseException as primary:
            _cleanup(board, restore, primary, excitation_started)
            raise
        try:
            discard_tail(board)
            board.configure(restore)
            if board.get_config() != restore:
                raise _native.TransportError(
                    "restored STM32 configuration readback does not match"
                )
        except BaseException as primary:
            _cleanup(board, restore, primary, True)
            raise
        values, clipped_mask = impedance.estimate_impedance_kohm(
            window.eeg_uv,
            window.raw_counts,
            window.sequence,
            window.valid,
            mask=effective_mask,
            series_kohm=series_kohm,
            sample_rate_hz=window.sample_rate_hz,
        )
        return ImpedanceResult(
            mask=effective_mask,
            series_kohm=series_kohm,
            values_kohm=values,
            clipped_mask=clipped_mask,
        )


def _cleanup(
    board: Board,
    restore: Stm32Config,
    primary: BaseException,
    excitation_started: bool,
) -> None:
    problems: list[str] = []
    restore_confirmed = False
    state = None
    try:
        state = board.snapshot.state
    except BaseException as error:
        problems.append(f"state check failed: {error}")
    if state in ("streaming", "starting", "stopping"):
        try:
            stop_acquisition(board)
            state = board.snapshot.state
        except BaseException as error:
            problems.append(f"stop failed: {error}")
    if excitation_started and state == "ready":
        try:
            discard_tail(board)
        except BaseException as error:
            problems.append(f"stale sample drain failed: {error}")
        try:
            board.configure(restore)
            if board.get_config() != restore:
                problems.append("restored configuration readback does not match")
            else:
                restore_confirmed = True
        except BaseException as error:
            problems.append(f"restore failed: {error}")
    elif excitation_started:
        if state == "faulted":
            # The SDK delivers queued samples before its fault. Discard
            # them, then accept the fault as the primary error.
            try:
                discard_tail(board)
            except BaseException:
                pass
        problems.append(f"device did not reach a confirmed ready state (state {state})")
    board._pending.clear()
    if problems and excitation_started and not restore_confirmed:
        # Match GUI recovery: isolate uncertain hardware and ask the native
        # owner for best-effort LOFF shutdown, without claiming restoration.
        try:
            board.close()
        except BaseException as error:
            problems.append(f"close failed: {error}")
        finally:
            board._closed = True
    if problems:
        detail = "; ".join(problems)
        if excitation_started and not restore_confirmed:
            note = (
                "impedance cleanup did not confirm LOFF disabled; "
                f"electrode excitation may remain enabled: {detail}"
            )
        else:
            note = f"impedance cleanup did not complete: {detail}"
        primary.add_note(note)
