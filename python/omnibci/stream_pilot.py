"""Explicit H563 wireless rate queries/writes and USB/radio ODSP stream pilots."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, fields
from typing import Any, Literal

from . import _native
from .config import _timeout
from .rate_pilot import RatePilotState, _uid, _unique_fields


@dataclass(frozen=True)
class RadioRateReading:
    transport: Literal["esb", "ble"]
    key: str
    peer: str
    uid: str | None
    revision: int
    sps: int


@dataclass(frozen=True)
class RadioRateReport:
    transport: Literal["esb", "ble"]
    key: str
    uid: str
    requested_sps: int
    state: RatePilotState
    baseline_sps: int | None
    baseline_revision: int | None
    applied_sps: int | None
    applied_revision: int | None
    pending_txid: int | None
    closed: bool | None
    error: str | None
    close_error: str | None


@dataclass(frozen=True)
class StreamCounterReport:
    allocated: int
    source_dropped: int
    queue_dropped: int
    retransmitted: int
    emitted: int
    unique: int
    duplicates: int
    sent_not_received: int
    source_missing: int
    missing_ranges: tuple[tuple[int, int], ...]
    ranges_truncated: bool


@dataclass(frozen=True)
class UsbStreamPilotReport:
    port: str
    uid: str
    sample_rate_hz: int
    stopped_applicable: int
    sd_closed: bool | None
    eeg: StreamCounterReport
    events: StreamCounterReport
    sample_span_us: int | None
    sample_discontinuities: int
    matched_anchors: int
    unknown_anchors: int
    conflicting_anchors: int
    event_time_reversals: int
    queue_overflow: int
    event_queue_overflow: int
    crc_errors: int
    sync_bytes_discarded: int
    trailing_partial: bool
    start_reconciled: bool
    stop_reconciled: bool


@dataclass(frozen=True)
class RadioStreamPilotReport:
    transport: Literal["esb", "ble"]
    key: str
    uid: str
    sample_rate_hz: int
    stopped_applicable: int
    sd_closed: bool | None
    eeg: StreamCounterReport
    events: StreamCounterReport
    sample_span_us: int | None
    sample_discontinuities: int
    matched_anchors: int
    unknown_anchors: int
    conflicting_anchors: int
    event_time_reversals: int
    queue_overflow: int
    event_queue_overflow: int
    crc_errors: int
    sync_bytes_discarded: int
    trailing_partial: bool
    ble_lost: int
    ble_duplicates: int
    start_reconciled: bool
    stop_reconciled: bool
    post_idle: bool


def _u64(value: object, name: str) -> int:
    if (
        not isinstance(value, str)
        or not re.fullmatch(r"0|[1-9][0-9]{0,19}", value)
        or int(value) >= 1 << 64
    ):
        raise ValueError(f"invalid {name}")
    return int(value)


def _peer(value: str) -> str:
    if (
        not isinstance(value, str)
        or not re.fullmatch(r"[0-9a-fA-F]{16}", value)
        or value.upper() in ("0" * 16, "F" * 16)
    ):
        raise ValueError("expected a 16-hex E73 peer UID")
    return value.upper()


def _parse_stream_counters(raw: object) -> StreamCounterReport:
    if not isinstance(raw, dict):
        raise ValueError("invalid stream counter object")
    ranges = raw.get("missing_ranges")
    if not isinstance(ranges, list):
        raise ValueError("invalid missing_ranges")
    parsed_ranges = tuple(
        (_u64(pair[0], "missing_start"), _u64(pair[1], "missing_end"))
        for pair in ranges
    )
    truncated = raw.get("ranges_truncated")
    if type(truncated) is not bool:
        raise ValueError("invalid ranges_truncated")
    return StreamCounterReport(
        allocated=_u64(raw.get("allocated"), "allocated"),
        source_dropped=_u64(raw.get("source_dropped"), "source_dropped"),
        queue_dropped=_u64(raw.get("queue_dropped"), "queue_dropped"),
        retransmitted=_u64(raw.get("retransmitted"), "retransmitted"),
        emitted=_u64(raw.get("emitted"), "emitted"),
        unique=_u64(raw.get("unique"), "unique"),
        duplicates=_u64(raw.get("duplicates"), "duplicates"),
        sent_not_received=_u64(raw.get("sent_not_received"), "sent_not_received"),
        source_missing=_u64(raw.get("source_missing"), "source_missing"),
        missing_ranges=parsed_ranges,
        ranges_truncated=truncated,
    )


def _parse_radio_rate_report(
    raw: str,
    transport: Literal["esb", "ble"],
    key: str,
    uid: str,
    expected: int,
    requested: int,
) -> RadioRateReport:
    data = json.loads(raw, object_pairs_hook=_unique_fields)
    if not isinstance(data, dict) or data.keys() != {
        f.name for f in fields(RadioRateReport)
    }:
        raise ValueError("invalid native radio rate report fields")
    data["uid"] = _uid(data["uid"])
    if (
        data["transport"] != transport
        or data["key"] != key
        or data["uid"] != uid
        or data["requested_sps"] != requested
    ):
        raise ValueError("native reply does not match the requested radio and rate")
    tx = data["pending_txid"]
    if tx is not None:
        val = _u64(tx, "pending_txid")
        if val == 0:
            raise ValueError("invalid pending_txid")
        data["pending_txid"] = val
    r = RadioRateReport(**data)
    if r.state not in ("unknown", "not_sent", "rejected", "verified"):
        raise ValueError("invalid radio rate state")
    if r.state == "verified" and (
        r.error is not None
        or r.baseline_sps != expected
        or r.baseline_revision is None
        or r.applied_sps != requested
        or r.applied_revision != r.baseline_revision + 1
    ):
        raise ValueError("unverified radio rate transition")
    return r


def _parse_stream_report(raw: str, cls: type[Any], *, expected_uid: str) -> Any:
    data = json.loads(raw, object_pairs_hook=_unique_fields)
    if not isinstance(data, dict) or data.keys() != {f.name for f in fields(cls)}:
        raise ValueError(f"invalid {cls.__name__} fields")
    data["uid"] = _uid(data["uid"])
    if data["uid"] != expected_uid:
        raise ValueError("stream pilot UID mismatch")
    data["eeg"] = _parse_stream_counters(data["eeg"])
    data["events"] = _parse_stream_counters(data["events"])
    if data["sample_span_us"] is not None:
        data["sample_span_us"] = _u64(data["sample_span_us"], "sample_span_us")
    for field_name in (
        "sample_discontinuities",
        "matched_anchors",
        "unknown_anchors",
        "conflicting_anchors",
        "event_time_reversals",
        "queue_overflow",
        "event_queue_overflow",
        "crc_errors",
        "sync_bytes_discarded",
    ):
        data[field_name] = _u64(data[field_name], field_name)
    if cls is RadioStreamPilotReport:
        data["ble_lost"] = _u64(data["ble_lost"], "ble_lost")
        data["ble_duplicates"] = _u64(data["ble_duplicates"], "ble_duplicates")
    return cls(**data)


def read_radio_rate(
    key: str,
    *,
    transport: Literal["esb", "ble"],
    peer: str | None = None,
    timeout: float = 15.0,
) -> RadioRateReading:
    """Read H563 sampling rate (`0002`) without opening a control session."""
    if transport not in ("esb", "ble") or not isinstance(key, str) or not key.strip():
        raise ValueError("expected a valid radio key and transport")
    expected_peer = (
        _peer(peer) if transport == "esb" else (None if peer is None else _peer(peer))
    )
    raw = _native.read_radio_rate_json(transport, key, expected_peer, _timeout(timeout))
    data = json.loads(raw, object_pairs_hook=_unique_fields)
    uid = None if data.get("uid") is None else _uid(data["uid"])
    return RadioRateReading(
        transport=data["transport"],
        key=data["key"],
        peer=_peer(data["peer"]),
        uid=uid,
        revision=int(data["revision"]),
        sps=int(data["sps"]),
    )


def set_radio_rate_pilot(
    key: str,
    *,
    transport: Literal["esb", "ble"],
    expected_uid: str,
    expected_sps: int,
    new_sps: int,
    peer: str | None = None,
    qualified_pilot: bool = False,
    timeout: float = 20.0,
) -> RadioRateReport:
    """Perform one guarded wireless ODCP rate change without automatic retries."""
    if qualified_pilot is not True:
        raise ValueError("confirm qualified_pilot")
    if transport not in ("esb", "ble") or not isinstance(key, str) or not key.strip():
        raise ValueError("expected a valid radio key and transport")
    uid = _uid(expected_uid)
    for rate in (expected_sps, new_sps):
        if type(rate) is not int or rate not in (250, 500, 1000):
            raise ValueError("rates must be 250, 500 or 1000 SPS")
    if expected_sps == new_sps:
        raise ValueError("new_sps must differ from expected_sps")
    expected_peer = (
        _peer(peer) if transport == "esb" else (None if peer is None else _peer(peer))
    )
    raw = _native.set_radio_rate_pilot_json(
        transport,
        key,
        uid,
        expected_sps,
        new_sps,
        expected_peer,
        True,
        _timeout(timeout),
    )
    return _parse_radio_rate_report(raw, transport, key, uid, expected_sps, new_sps)


def capture_usb_stream_pilot(
    port: str,
    *,
    expected_uid: str,
    duration_s: float = 3.0,
    controlled_start: bool = False,
    qualified_pilot: bool = False,
) -> UsbStreamPilotReport:
    """Capture one native V3 ODSP USB epoch with frozen statistics."""
    if controlled_start is not True or qualified_pilot is not True:
        raise ValueError("confirm controlled_start and qualified_pilot")
    uid = _uid(expected_uid)
    raw = _native.capture_usb_stream_pilot_json(
        port, uid, _timeout(duration_s), True, True
    )
    return _parse_stream_report(raw, UsbStreamPilotReport, expected_uid=uid)


def capture_radio_stream_pilot(
    key: str,
    *,
    transport: Literal["esb", "ble"],
    expected_uid: str,
    duration_s: float = 3.0,
    peer: str | None = None,
    qualified_pilot: bool = False,
    timeout: float = 20.0,
) -> RadioStreamPilotReport:
    """Capture one native V3 ODSP wireless epoch (ESB or E73 BLE)."""
    if qualified_pilot is not True:
        raise ValueError("confirm qualified_pilot")
    if transport not in ("esb", "ble") or not isinstance(key, str) or not key.strip():
        raise ValueError("expected a valid radio key and transport")
    uid = _uid(expected_uid)
    expected_peer = (
        _peer(peer) if transport == "esb" else (None if peer is None else _peer(peer))
    )
    raw = _native.capture_radio_stream_pilot_json(
        transport,
        key,
        uid,
        _timeout(duration_s),
        expected_peer,
        True,
        _timeout(timeout),
    )
    return _parse_stream_report(raw, RadioStreamPilotReport, expected_uid=uid)
