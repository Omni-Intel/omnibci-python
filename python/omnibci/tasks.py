"""M5 explicit ODMX TCP inspection, RK3506 recording cycle and Band IMU decoders."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Iterable, Literal

from . import _native
from .config import _timeout
from .inspection import _features, _target
from .models import TargetInspection
from .rate_pilot import _uid


@dataclass(frozen=True)
class HealthInfo:
    known: int
    passed: int
    faults: int
    uptime_s: int


@dataclass(frozen=True)
class TcpInspection:
    address: str
    target: TargetInspection
    health: HealthInfo | None


@dataclass(frozen=True)
class RecorderMarkerInfo:
    event_id: int
    tick: int
    clock_id: int


@dataclass(frozen=True)
class RecorderPreviewReport:
    record_id_hex: str
    task_id: int
    boot_id: int
    preview_epoch: int
    stopped_applicable: int
    unique_records: int
    emitted_records: int
    missing_ranges: tuple[tuple[int, int], ...]
    preview_dropped: int
    markers: tuple[RecorderMarkerInfo, ...]
    recording_still_active: bool


@dataclass(frozen=True)
class RecorderStopReport:
    task_id: int
    record_id_hex: str
    closed: bool
    durable: bool
    error: int
    lost: int
    records: int
    bytes: int
    session_closed: bool | None


@dataclass(frozen=True)
class RecorderCycleReport:
    preview: RecorderPreviewReport
    stop: RecorderStopReport


@dataclass(frozen=True)
class BandImuStatus:
    requested: bool
    state: Literal["Off", "Starting", "On", "Stopping", "Fault"]
    errors: int
    generation: int
    ranges: tuple[int, int] | None
    ready_for_stream: bool


@dataclass(frozen=True)
class BandImuSample:
    sequence: int
    tick: int
    missing: int
    acceleration_ug: tuple[int, int, int]
    angular_velocity_mdps: tuple[int, int, int]


def inspect_odmx_tcp(
    host: str,
    port: int,
    *,
    features: Iterable[int] = (2, 0x34, 0x35, 0x58, 0x59, 0x5D, 0x62),
    include_health: bool = False,
    timeout: float = 3.0,
) -> TcpInspection:
    """Explicitly inspect a dedicated ODMX TCP endpoint without probing OMNI/1."""
    if not isinstance(host, str) or not host.strip():
        raise ValueError("host must be non-empty")
    if type(port) is not int or not 0 < port < 65536:
        raise ValueError("invalid port")
    raw = _native.inspect_odmx_tcp_json(
        host, port, _features(features), bool(include_health), _timeout(timeout)
    )
    data = json.loads(raw)
    health_raw = data.get("health")
    health = None if health_raw is None else HealthInfo(**health_raw)
    return TcpInspection(
        address=data["address"],
        target=_target(data["target"], TargetInspection),
        health=health,
    )


def rk3506_record_cycle(
    host: str,
    port: int,
    *,
    expected_uid: str,
    marker_code: int | None = None,
    preview_blocks: int = 2,
    timeout: float = 10.0,
) -> RecorderCycleReport:
    """Run an explicit RK3506 loopback record -> preview/marker -> reconnect -> stop cycle."""
    uid = _uid(expected_uid)
    if marker_code is not None and (
        type(marker_code) is not int or not 0 <= marker_code <= 0xFFFF
    ):
        raise ValueError("marker_code must be in 0..=65535")
    if type(preview_blocks) is not int or not 1 <= preview_blocks <= 64:
        raise ValueError("preview_blocks must be in 1..=64")
    raw = _native.rk3506_record_cycle_json(
        host, port, uid, marker_code, preview_blocks, _timeout(timeout)
    )
    data = json.loads(raw)
    p = data["preview"]
    s = data["stop"]
    preview = RecorderPreviewReport(
        record_id_hex=p["record_id_hex"],
        task_id=int(p["task_id"]),
        boot_id=int(p["boot_id"]),
        preview_epoch=int(p["preview_epoch"]),
        stopped_applicable=int(p["stopped_applicable"]),
        unique_records=int(p["unique_records"]),
        emitted_records=int(p["emitted_records"]),
        missing_ranges=tuple((int(a), int(b)) for a, b in p["missing_ranges"]),
        preview_dropped=int(p["preview_dropped"]),
        markers=tuple(
            RecorderMarkerInfo(
                event_id=int(m["event_id"]),
                tick=int(m["tick"]),
                clock_id=int(m["clock_id"]),
            )
            for m in p["markers"]
        ),
        recording_still_active=bool(p["recording_still_active"]),
    )
    stop = RecorderStopReport(
        task_id=int(s["task_id"]),
        record_id_hex=s["record_id_hex"],
        closed=bool(s["closed"]),
        durable=bool(s["durable"]),
        error=int(s["error"]),
        lost=int(s["lost"]),
        records=int(s["records"]),
        bytes=int(s["bytes"]),
        session_closed=s["session_closed"],
    )
    return RecorderCycleReport(preview=preview, stop=stop)


def decode_band_imu_status(command: int, raw: bytes) -> BandImuStatus:
    """Decode a 20-byte BCI Band SET_IMU (0x13) or GET_IMU (0x14) reply."""
    if command not in (0x13, 0x14):
        raise ValueError("command must be 0x13 or 0x14")
    data = json.loads(_native.decode_band_imu_status_json(command, bytes(raw)))
    ranges = None if data["ranges"] is None else tuple(data["ranges"])
    return BandImuStatus(
        requested=bool(data["requested"]),
        state=data["state"],
        errors=int(data["errors"]),
        generation=int(data["generation"]),
        ranges=ranges,
        ready_for_stream=bool(data["ready_for_stream"]),
    )


def decode_band_imu_packets(
    generation: int,
    accel_range_g: int,
    gyro_range_dps: int,
    packets: Iterable[bytes],
) -> tuple[BandImuSample, ...]:
    """Decode BCI Band FFE5 16-byte IMU packets with wrap-aware sequence/tick tracking."""
    raw = json.loads(
        _native.decode_band_imu_packets_json(
            generation,
            accel_range_g,
            gyro_range_dps,
            [bytes(pkt) for pkt in packets],
        )
    )
    return tuple(
        BandImuSample(
            sequence=int(item["sequence"]),
            tick=int(item["tick"]),
            missing=int(item["missing"]),
            acceleration_ug=tuple(item["acceleration_ug"]),
            angular_velocity_mdps=tuple(item["angular_velocity_mdps"]),
        )
        for item in raw
    )
