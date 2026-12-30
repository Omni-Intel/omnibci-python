"""Convert, slice and combine sample buffers and decode offline recordings."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.typing import NDArray

from . import _native
from .config import (
    DeviceType,
    DeviceTypeLike,
    FrontendConfig,
    Stm32Config,
    _device_type,
)
from .models import TriggerEvent, TriggerTiming
from .montage import ResolvedMontage


@dataclass(frozen=True, eq=False)
class SampleBatch:
    """Read-only arrays in sample-major order; gaps are preserved in sample_indices."""

    eeg_uv: NDArray[np.float32]
    raw_counts: NDArray[np.int32]
    sequence: NDArray[np.uint32]
    valid: NDArray[np.bool_]
    sample_indices: NDArray[np.uint64]
    status: NDArray[np.uint8]
    mode: NDArray[np.uint8]
    generation: int
    sample_rate_hz: int
    received_at: float
    source_timestamp_us: NDArray[np.uint32] | None = None
    source_timestamp_valid: NDArray[np.bool_] | None = None
    montage: ResolvedMontage | None = None

    def __post_init__(self):
        n = len(self.sequence)
        for name, dtype in (
            ("source_timestamp_us", "<u4"),
            ("source_timestamp_valid", "?"),
        ):
            value = getattr(self, name)
            if value is None:
                value = np.frombuffer(bytes(n * np.dtype(dtype).itemsize), dtype=dtype)
                object.__setattr__(self, name, value)
            if len(value) != n:
                raise ValueError("source timestamp length does not match samples")

    def __len__(self) -> int:
        return len(self.sequence)

    @property
    def sample_time_s(self) -> NDArray[np.float64]:
        return self.sample_indices.astype(np.float64) / self.sample_rate_hz

    def _slice(self, start: int, stop: int | None = None) -> SampleBatch:
        return SampleBatch(
            *(getattr(self, name)[start:stop] for name in _ARRAY_FIELDS),
            self.generation,
            self.sample_rate_hz,
            self.received_at,
            self.source_timestamp_us[start:stop],
            self.source_timestamp_valid[start:stop],
            self.montage,
        )

    @classmethod
    def _from_wire(cls, data: dict) -> SampleBatch:
        try:
            width = data.get("channel_count", 8)
            status_width = data.get("status_width", 3)
            if (
                type(width) is not int
                or type(status_width) is not int
                or (width, status_width) not in ((8, 3), (32, 12))
            ):
                raise ValueError("unsupported sample shape")
            arrays = [
                np.frombuffer(data[name], dtype=dtype) for name, dtype in _ARRAY_DTYPES
            ]
            n = len(arrays[2])
            arrays[0] = arrays[0].reshape(n, width)
            arrays[1] = arrays[1].reshape(n, width)
            arrays[5] = arrays[5].reshape(n, status_width)
            if any(len(a) != n for a in arrays):
                raise ValueError("inconsistent sample buffer lengths")
        except (ValueError, TypeError, KeyError) as error:
            raise _native.TransportError("invalid sample buffers") from error
        montage_raw = data.get("montage_json")
        montage = (
            ResolvedMontage._from_wire(json.loads(montage_raw))
            if montage_raw is not None
            else None
        )
        return cls(
            *arrays,
            data["generation"],
            data["sample_rate_hz"],
            time.monotonic() - data["received_age_s"],
            np.frombuffer(data.get("source_timestamp_us", bytes(n * 4)), dtype="<u4"),
            np.frombuffer(data.get("source_timestamp_valid", bytes(n)), dtype="?"),
            montage,
        )


_ARRAY_DTYPES = (
    ("eeg_uv", "<f4"),
    ("raw_counts", "<i4"),
    ("sequence", "<u4"),
    ("valid", "?"),
    ("sample_indices", "<u8"),
    ("status", "u1"),
    ("mode", "u1"),
)
_ARRAY_FIELDS = tuple(name for name, _ in _ARRAY_DTYPES)


def _combine(batches: list[SampleBatch]) -> SampleBatch | None:
    if not batches:
        return None
    if len(batches) == 1:
        return batches[0]
    first = batches[0]
    if any(
        (b.generation, b.sample_rate_hz) != (first.generation, first.sample_rate_hz)
        for b in batches
    ):
        raise _native.TransportError(
            "cannot concatenate different acquisition generations"
        )
    arrays = []
    for name in _ARRAY_FIELDS:
        joined = np.concatenate([getattr(b, name) for b in batches])
        # Byte-backed arrays preserve ownership and read-only semantics after native objects are freed.
        arrays.append(
            np.frombuffer(joined.tobytes(), dtype=joined.dtype).reshape(joined.shape)
        )
    return SampleBatch(
        *arrays,
        first.generation,
        first.sample_rate_hz,
        batches[-1].received_at,
        np.frombuffer(
            np.concatenate([b.source_timestamp_us for b in batches]).tobytes(),
            dtype="<u4",
        ),
        np.frombuffer(
            np.concatenate([b.source_timestamp_valid for b in batches]).tobytes(),
            dtype="?",
        ),
        first.montage,
    )


class PartialReadError(_native.DeviceTimeoutError):
    """A fixed-size read timed out; partial contains the samples already consumed."""

    def __init__(self, partial: SampleBatch | None):
        self.partial = partial
        super().__init__(
            f"read timed out after receiving {len(partial) if partial is not None else 0} samples"
        )


def _validate_decode_transport(transport: str, device_type: DeviceType) -> bool:
    if transport not in ("serial", "ble", "esb"):
        raise ValueError("transport must be serial, ble, or esb")
    if transport == "esb" and device_type != DeviceType.EEG32:
        raise ValueError(
            "transport='esb' requires device_type='eeg32' (legacy: 'stm32')"
        )
    return transport == "ble"


def decode_frames(
    data: bytes,
    *,
    gains: tuple[int, ...] | None = None,
    device_type: DeviceTypeLike = DeviceType.EEG8,
    sample_rate_hz: Literal[250, 500, 1000, 2000] | None = None,
    transport: Literal["serial", "ble", "esb"] = "serial",
) -> SampleBatch:
    """Decode a complete raw buffer using the SDK, without touching hardware.

    Not a streaming parser: trailing partial frames are not retained between calls.
    For EEG-32 BLE, pass concatenated E73 V3 envelopes from a single session.
    Use serial for already unwrapped, ordered STM32 records. Invalid CRCs are skipped.
    An STM32 buffer with mixed sample rates raises ValueError. Decode each rate
    separately. ESP32 serial frames omit the rate. Supply the recorded
    sample_rate_hz for captures above 250 Hz.
    """
    device_type = _device_type(device_type)
    is_ble = _validate_decode_transport(transport, device_type)
    if sample_rate_hz is not None:
        if device_type != DeviceType.EEG8:
            raise ValueError("STM32 sample rate is encoded in the frame")
        FrontendConfig(sample_rate_hz=sample_rate_hz)
    config_type = Stm32Config if device_type == DeviceType.EEG32 else FrontendConfig
    config = config_type() if gains is None else config_type(gains=gains)
    if not isinstance(data, bytes):
        raise TypeError("data must be bytes")
    packed = _native.decode_frames(data, config.gains, device_type, is_ble)
    if sample_rate_hz is not None:
        packed["sample_rate_hz"] = sample_rate_hz
    batch = SampleBatch._from_wire(packed)
    if batch.montage is None:
        object.__setattr__(
            batch,
            "montage",
            ResolvedMontage._raw(32 if device_type == DeviceType.EEG32 else 8),
        )
    return batch


def _trigger_events(value: dict) -> tuple[TriggerEvent, ...]:
    return tuple(
        TriggerEvent(
            e.get("generation", value["generation"]),
            e["code"],
            e["sequence"],
            e["source_timestamp_ms"],
            TriggerTiming(**e["timing"]) if e["timing"] is not None else None,
        )
        for e in value["events"]
    )


def decode_triggers(
    data: bytes,
    *,
    device_type: DeviceTypeLike = DeviceType.EEG32,
    transport: Literal["serial", "ble", "esb"] = "serial",
) -> tuple[TriggerEvent, ...]:
    """Decode triggers offline with the same transport framing as decode_frames."""
    if not isinstance(data, bytes):
        raise TypeError("data must be bytes")
    device_type = _device_type(device_type)
    is_ble = _validate_decode_transport(transport, device_type)
    return _trigger_events(
        json.loads(_native.decode_triggers_json(data, device_type, is_ble))
    )
