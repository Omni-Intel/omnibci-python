"""Shared validation, stop confirmation and sample windows for lead-off measurements."""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from .. import _native, impedance
from ..config import FrontendConfig, Stm32Config
from ..models import ImpedanceResult
from ..samples import _ARRAY_FIELDS, SampleBatch, _combine

if TYPE_CHECKING:
    from ..api import Board

# The GUI clears its impedance ring after this delivery outage.
_IMPEDANCE_DATA_TIMEOUT_S = 2.0


def validate_window(window_seconds: float) -> float:
    if (
        isinstance(window_seconds, bool)
        or not isinstance(window_seconds, (int, float))
        or not math.isfinite(window_seconds)
        or not 1.0 <= window_seconds <= 60.0
    ):
        raise ValueError("window_seconds must be finite and within [1, 60] seconds")
    return float(window_seconds)


def stop_before_measurement(board: Board) -> None:
    state = board.snapshot.state
    if state not in ("ready", "streaming"):
        raise _native.InvalidStateError(
            f"impedance measurement requires a ready or streaming board, got {state}"
        )
    # The GUI confirms a stop before enabling LOFF even when idle.
    stop_acquisition(board)
    board._clear_pending()


def stop_acquisition(board: Board) -> None:
    board.stop()
    state = board.snapshot.state
    if state != "ready":
        raise _native.InvalidStateError(
            f"{board._device_type.upper()} stop was not confirmed (state {state})"
        )


def collect_window(
    board: Board,
    timeout: float,
    window_seconds: float = 4.0,
    *,
    settle_samples: int = 0,
) -> SampleBatch:
    deadline = time.monotonic() + timeout
    parts: list[SampleBatch] = []
    slots = 0
    total_slots = 0
    first_index = 0
    while True:
        if parts:
            last_index = int(parts[-1].sample_indices[-1])
            if last_index - first_index + 1 >= total_slots:
                break
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise _native.DeviceTimeoutError(
                "impedance window did not complete before timeout"
            )
        batch = board.read(None, timeout=remaining)
        if len(batch) == 0:
            continue
        if time.monotonic() - batch.received_at >= _IMPEDANCE_DATA_TIMEOUT_S:
            parts.clear()
            continue
        if (
            parts
            and batch.received_at - parts[-1].received_at >= _IMPEDANCE_DATA_TIMEOUT_S
        ):
            parts.clear()
        if not parts:
            if batch.sample_rate_hz <= 0:
                raise _native.TransportError(
                    "impedance window has an invalid sample rate"
                )
            requested_slots = math.ceil(batch.sample_rate_hz * window_seconds)
            if settle_samples > 0:
                total_slots = max(
                    requested_slots,
                    batch.sample_rate_hz * impedance.MIN_VALID_SAMPLES_PER_SECOND
                    + settle_samples,
                )
                slots = total_slots - settle_samples
            else:
                total_slots = requested_slots
                slots = requested_slots
            first_index = int(batch.sample_indices[0])
        parts.append(batch)
    combined = _combine(parts)
    assert combined is not None
    # Keep the requested duration in sample positions, preserving gaps.
    start = int(combined.sample_indices[-1]) - (slots - 1)
    keep = combined.sample_indices >= start
    return SampleBatch(
        *(getattr(combined, name)[keep] for name in _ARRAY_FIELDS),
        combined.generation,
        combined.sample_rate_hz,
        combined.received_at,
        combined.source_timestamp_us[keep],
        combined.source_timestamp_valid[keep],
    )


def estimate(window: SampleBatch, mask: int, series_kohm: float) -> ImpedanceResult:
    values, clipped_mask = impedance.estimate_impedance_kohm(
        window.eeg_uv,
        window.raw_counts,
        window.sequence,
        window.valid,
        mask=mask,
        series_kohm=series_kohm,
        sample_rate_hz=window.sample_rate_hz,
    )
    return ImpedanceResult(
        mask=mask,
        series_kohm=series_kohm,
        values_kohm=values,
        clipped_mask=clipped_mask,
    )


def recover(
    board: Board,
    restore: FrontendConfig | Stm32Config,
    primary: BaseException,
    excitation_started: bool,
    *,
    disable_lead_off: Callable[[], None] | None = None,
    drain: Callable[[], None] | None = None,
) -> None:
    """Restore a stopped host measurement without hiding the initial error.

    STM32 turns off LOFF in the restore configuration after draining EEG.
    ESP32 needs a separate confirmed disable before restoring BIAS.
    """
    problems: list[str] = []
    restore_confirmed = False
    loff_disabled = False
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
        if disable_lead_off is not None:
            try:
                disable_lead_off()
                loff_disabled = True
            except BaseException as error:
                problems.append(f"LOFF disable failed: {error}")
        if drain is not None:
            try:
                drain()
            except BaseException as error:
                problems.append(f"stale sample drain failed: {error}")
        if disable_lead_off is None or loff_disabled:
            try:
                board.configure(restore)
                if board.get_config() != restore:
                    problems.append("restored configuration readback does not match")
                else:
                    restore_confirmed = True
            except BaseException as error:
                problems.append(f"restore failed: {error}")
    elif excitation_started:
        if state == "faulted" and drain is not None:
            # The SDK delivers queued samples before its fault. Discard
            # them, then accept the fault as the primary error.
            try:
                drain()
            except BaseException:
                pass
        problems.append(f"device did not reach a confirmed ready state (state {state})")
    board._clear_pending()
    if not problems:
        return

    detail = "; ".join(problems)
    if excitation_started and not restore_confirmed:
        board._isolate(primary)
        if loff_disabled:
            note = (
                "impedance cleanup disabled LOFF but did not confirm the "
                f"original configuration; the session was closed: {detail}"
            )
        else:
            note = (
                "impedance cleanup did not confirm LOFF disabled; "
                f"electrode excitation may remain enabled: {detail}"
            )
    else:
        note = f"impedance cleanup did not complete: {detail}"
    primary.add_note(note)
