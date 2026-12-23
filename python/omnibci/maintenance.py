"""M6 standalone ODMP 1.0 maintenance helpers (isolated from acquisition control)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Literal

from . import _native
from .config import _timeout
from .rate_pilot import _uid


@dataclass(frozen=True)
class MaintenanceProfile:
    backend: int
    links: int
    operations: int
    image_max: int
    chunk_max: int
    alignment: int
    flags: int
    policy: int


@dataclass(frozen=True)
class MaintenanceInfo:
    uid: str
    boot_id: int
    path_id: int
    slot: int
    state: int
    policy: int
    backend: int
    generation: int


@dataclass(frozen=True)
class MaintenanceHealth:
    known: int
    passed: int
    fault: int
    uptime_s: int


@dataclass(frozen=True)
class MaintenanceInspection:
    target: int
    boot_id: int
    path_id: int
    profile: MaintenanceProfile
    info: MaintenanceInfo
    health: MaintenanceHealth


@dataclass(frozen=True)
class MaintenanceLogReport:
    target: int
    bytes: int
    text: str


@dataclass(frozen=True)
class MaintenanceRecordEntry:
    record_id_hex: str
    size: int
    sha256_hex: str
    format: int
    flags: int


@dataclass(frozen=True)
class MaintenanceExportedRecord:
    entry: MaintenanceRecordEntry
    data: bytes


@dataclass(frozen=True)
class ManifestCheckResult:
    manifest_sha256: str
    target: int
    backend: int
    layout: int
    generation: int
    image_size: int


InstallationVerdict = Literal[
    "Confirmed", "Trial", "RolledBack", "Failed", "Unconfirmed"
]


def inspect_odmx_maintenance(
    host: str,
    port: int,
    *,
    target: int = 1,
    timeout: float = 3.0,
) -> MaintenanceInspection:
    """Read-only ODMP GET_INFO / GET_HEALTH inspection without opening a session."""
    if not isinstance(host, str) or not host.strip():
        raise ValueError("host must be non-empty")
    if type(port) is not int or not 0 < port < 65536:
        raise ValueError("invalid port")
    raw = _native.inspect_odmx_maintenance_json(host, port, target, _timeout(timeout))
    data = json.loads(raw)
    info = data["info"]
    return MaintenanceInspection(
        target=int(data["target"]),
        boot_id=int(data["boot_id"]),
        path_id=int(data["path_id"]),
        profile=MaintenanceProfile(**data["profile"]),
        info=MaintenanceInfo(
            uid=_uid(info["uid"]),
            boot_id=int(info["boot_id"]),
            path_id=int(info["path_id"]),
            slot=int(info["slot"]),
            state=int(info["state"]),
            policy=int(info["policy"]),
            backend=int(info["backend"]),
            generation=int(info["generation"]),
        ),
        health=MaintenanceHealth(**data["health"]),
    )


def _authorized(value: bool, name: str) -> bool:
    if value is not True:
        raise ValueError(f"{name} must be explicitly confirmed with True")
    return True


def export_odmx_log(
    host: str,
    port: int,
    *,
    expected_uid: str,
    job_id_hex: str | None = None,
    max_bytes: int = 65536,
    local_authorized: bool = False,
    timeout: float = 5.0,
) -> MaintenanceLogReport:
    """Export the frozen sanitized UTF-8 diagnostic log (`0037`) via ODMP Target 01."""
    uid = _uid(expected_uid)
    raw = _native.export_odmx_log_json(
        host,
        port,
        uid,
        job_id_hex,
        max_bytes,
        _authorized(local_authorized, "local_authorized"),
        _timeout(timeout),
    )
    data = json.loads(raw)
    return MaintenanceLogReport(
        target=int(data["target"]),
        bytes=int(data["bytes"]),
        text=data["text"],
    )


def list_odmx_records(
    host: str,
    port: int,
    *,
    expected_uid: str,
    job_id_hex: str | None = None,
    local_authorized: bool = False,
    confidential_channel: bool = False,
    timeout: float = 5.0,
) -> tuple[MaintenanceRecordEntry, ...]:
    """List closed, digest-ready records (`0036`) without altering device storage."""
    uid = _uid(expected_uid)
    raw = _native.list_odmx_records_json(
        host,
        port,
        uid,
        job_id_hex,
        _authorized(local_authorized, "local_authorized"),
        _authorized(confidential_channel, "confidential_channel"),
        _timeout(timeout),
    )
    items = json.loads(raw)
    return tuple(
        MaintenanceRecordEntry(
            record_id_hex=item["record_id_hex"],
            size=int(item["size"]),
            sha256_hex=item["sha256_hex"],
            format=int(item["format"]),
            flags=int(item["flags"]),
        )
        for item in items
    )


def export_odmx_record(
    host: str,
    port: int,
    *,
    expected_uid: str,
    record_id_hex: str,
    job_id_hex: str | None = None,
    local_authorized: bool = False,
    confidential_channel: bool = False,
    timeout: float = 10.0,
) -> MaintenanceExportedRecord:
    """Export one closed record (`0036`) with exact-length and SHA-256 verification."""
    uid = _uid(expected_uid)
    meta_raw, payload = _native.export_odmx_record_json(
        host,
        port,
        uid,
        record_id_hex,
        job_id_hex,
        _authorized(local_authorized, "local_authorized"),
        _authorized(confidential_channel, "confidential_channel"),
        _timeout(timeout),
    )
    meta = json.loads(meta_raw)
    entry = MaintenanceRecordEntry(
        record_id_hex=meta["record_id_hex"],
        size=int(meta["size"]),
        sha256_hex=meta["sha256_hex"],
        format=int(meta["format"]),
        flags=int(meta["flags"]),
    )
    return MaintenanceExportedRecord(entry=entry, data=bytes(payload))


def check_odmp_manifest_file(
    manifest_192: bytes, image_bytes: bytes
) -> ManifestCheckResult:
    """Offline ODUM 128 B manifest structure and file SHA-256 validation (no Ed25519 key store)."""
    raw = _native.check_odmp_manifest_file_json(bytes(manifest_192), bytes(image_bytes))
    data = json.loads(raw)
    return ManifestCheckResult(
        manifest_sha256=data["manifest_sha256"],
        target=int(data["target"]),
        backend=int(data["backend"]),
        layout=int(data["layout"]),
        generation=int(data["generation"]),
        image_size=int(data["image_size"]),
    )


def evaluate_odmp_boot_report(
    manifest_192: bytes,
    *,
    target: int,
    original_uid: str,
    previous_boot: int,
    job_id_hex: str,
    expected_slot: int,
    through_bridge: bool,
    info_40: bytes,
    boot_report_96: bytes,
    original_board_uid: str | None = None,
    current_board_uid: str | None = None,
) -> InstallationVerdict:
    """Check the component and independent pre/post discovery board identities.

    Target 03 is a standalone receiver. Omit both board UIDs only for that target.
    """
    uid = _uid(original_uid)
    if type(through_bridge) is not bool:
        raise TypeError("through_bridge must be a boolean")
    if target == 3:
        if original_board_uid is not None or current_board_uid is not None:
            raise ValueError("independent receiver must not supply a board UID")
    elif original_board_uid is None or current_board_uid is None:
        raise ValueError("both original and rediscovered board UIDs are required")
    raw = _native.evaluate_odmp_boot_report_json(
        bytes(manifest_192),
        target,
        uid,
        previous_boot,
        job_id_hex,
        expected_slot,
        bool(through_bridge),
        bytes(info_40),
        bytes(boot_report_96),
        _uid(original_board_uid) if original_board_uid is not None else None,
        _uid(current_board_uid) if current_board_uid is not None else None,
    )
    return json.loads(raw)
