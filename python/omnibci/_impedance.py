"""Shared validation, stop confirmation and sample windows for lead-off measurements."""

from __future__ import annotations

import math
import time
from typing import TYPE_CHECKING

from . import _native, impedance
from .samples import _ARRAY_FIELDS, SampleBatch, _combine

if TYPE_CHECKING:
    from .api import Board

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


def discard_tail(board: Board) -> None:
    """Drop queued measurement samples so a later read cannot return them."""
    board._pending.clear()
    try:
        # The native queue holds at most 128 batches after confirmed STOP.
        for _ in range(129):
            board.read(None, timeout=0.001)
    except _native.DeviceTimeoutError:
        return
    raise _native.TransportError("impedance sample queue did not drain after stop")
