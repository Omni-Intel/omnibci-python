"""Passive receiver inventory and explicit USB, BLE and ESB inspection."""

from __future__ import annotations

import json
import re
from typing import Iterable, Literal, TypeVar

from . import _native
from .config import _timeout
from .models import (
    CapabilityAssessments,
    DongleCandidate,
    EligibilityInfo,
    FeatureInfo,
    RadioInspection,
    TargetInspection,
    UsbInspection,
)

_T = TypeVar("_T", bound=TargetInspection)


def list_dongles() -> list[DongleCandidate]:
    """List USB receiver candidates without opening ports or scanning for boards."""
    return [DongleCandidate(**row) for row in json.loads(_native.list_dongles_json())]


def _counter(value: str, key: str) -> int:
    if (
        not isinstance(value, str)
        or not re.fullmatch(r"[1-9][0-9]{0,19}", value)
        or int(value) >= 2**64
    ):
        raise ValueError(f"invalid {key}")
    return int(value)


def _features(values: Iterable[int]) -> list[int]:
    ids: list[int] = []
    for value in values:
        if type(value) is not int or not 0 <= value < 65535 or len(ids) >= 128:
            raise ValueError("expected at most 128 valid Feature IDs")
        ids.append(value)
    return list(dict.fromkeys(ids))


def _rates(value: object) -> tuple[int, ...]:
    if not isinstance(value, (list, tuple)):
        raise ValueError("invalid effective_rates")
    rates: list[int] = []
    for rate in value:
        if type(rate) is not int or not 0 < rate <= 0xFFFF:
            raise ValueError("invalid effective_rates")
        if rates and rate <= rates[-1]:
            raise ValueError("invalid effective_rates")
        rates.append(rate)
    return tuple(rates)


def _target(data: dict, cls: type[_T]) -> _T:
    result = dict(data)
    uid = result.get("uid")
    if uid is not None and (
        not isinstance(uid, str)
        or not re.fullmatch(r"[0-9A-Fa-f]{32}", uid)
        or uid.upper() in {"0" * 32, "F" * 32}
    ):
        raise ValueError("invalid Device UID")
    if type(result.get("persistent", False)) is not bool or (
        result.get("persistent") and not uid
    ):
        raise ValueError("invalid persistence evidence")
    if uid is not None:
        result["uid"] = uid.upper()
    for key in ("generation", "boot_id"):
        value = result.get(key)
        if value is not None:
            result[key] = _counter(value, key)
    if result.get("revision") is not None:
        result["revision"] = tuple(result["revision"])
    items = []
    for feature in result.get("features", []):
        if not isinstance(feature, dict):
            raise ValueError("invalid feature entry")
        item = dict(feature)
        if "supported" not in item:
            raise ValueError("invalid feature supported")
        for key in ("supported", "available", "enabled"):
            value = item.get(key)
            if value is not None and type(value) is not bool:
                raise ValueError(f"invalid feature {key}")
        reason = item.get("reason")
        if reason is not None and (type(reason) is not int or not 0 <= reason <= 255):
            raise ValueError("invalid feature reason")
        if item.get("parameters") is not None:
            item["parameters"] = bytes(item["parameters"])
        items.append(FeatureInfo(**item))
    result["features"] = tuple(items)
    result["unavailable"] = tuple(tuple(item) for item in result.get("unavailable", []))
    effective_rates = result.get("effective_rates")
    if effective_rates is not None:
        result["effective_rates"] = _rates(effective_rates)
    raw_assessments = result.get("assessments")
    if raw_assessments is not None:
        if not isinstance(raw_assessments, dict):
            raise ValueError("invalid assessments")
        result["assessments"] = _assessments(raw_assessments)
    return cls(**result)


_SUPPORT_STATES = ("supported", "unsupported", "unknown")
_ASSESSMENT_KEYS = (
    "bulk_config",
    "usb_impedance_scan",
    "usb_impedance_continuous",
    "native_impedance_scan",
    "native_impedance_continuous",
    "live_loff",
    "trigger_events",
    "imu",
    "sd_recording",
    "device_recording",
    "stream_subscription",
)


def _eligibility(data: object) -> EligibilityInfo:
    if not isinstance(data, dict):
        raise ValueError("invalid eligibility entry")
    board = data.get("board")
    path = data.get("path")
    codec = data.get("codec")
    available = data.get("available")
    ready = data.get("ready")
    if (
        board not in _SUPPORT_STATES
        or path not in _SUPPORT_STATES
        or type(codec) is not bool
        or (available is not None and type(available) is not bool)
        or type(ready) is not bool
    ):
        raise ValueError("invalid eligibility fields")
    return EligibilityInfo(
        board=board, path=path, codec=codec, available=available, ready=ready
    )


def _assessments(data: dict) -> CapabilityAssessments:
    if set(data.keys()) != set(_ASSESSMENT_KEYS):
        raise ValueError("invalid assessment keys")
    return CapabilityAssessments(
        **{key: _eligibility(data[key]) for key in _ASSESSMENT_KEYS}
    )


def inspect_usb(
    port: str,
    *,
    device_type: Literal["esp32", "eeg8", "stm32", "eeg32"],
    controlled_start: bool,
    ad1_whitelisted: bool = False,
    features: Iterable[int] = (2, 0x12, 0x13, 0x20, 0x30, 0x34, 0x40),
    timeout: float = 3.0,
) -> UsbInspection:
    """Inspect a known, exclusively owned data port just after controlled startup.

    No command may be pending. For H563 only set ad1_whitelisted if the path
    safely discards unrecognized AD/1 commands. Otherwise use a legacy handshake.
    """
    if controlled_start is not True or not isinstance(port, str) or not port.strip():
        raise ValueError("confirm the selected port and controlled startup")
    family = {"eeg8": "esp32", "eeg32": "stm32"}.get(device_type, device_type)
    if family not in ("esp32", "stm32") or type(ad1_whitelisted) is not bool:
        raise ValueError("invalid USB device family or whitelist confirmation")
    if ad1_whitelisted:
        if family != "stm32":
            raise ValueError("AD/1 whitelist only applies to H563")
        family = "stm32-ad1"
    raw = _native.inspect_usb_json(
        port, family, True, _features(features), _timeout(timeout)
    )
    info = _target(json.loads(raw), UsbInspection)
    if info.port != port or info.target != 0:
        raise ValueError("USB observation does not match the selected board port")
    return info


def _peer(value: str) -> str:
    if (
        not isinstance(value, str)
        or not re.fullmatch(r"[0-9a-fA-F]{16}", value)
        or value.upper() in ("0" * 16, "F" * 16)
    ):
        raise ValueError("expected a 16-hex E73 radio UID")
    return value.upper()


def inspect_radio(
    key: str,
    *,
    transport: Literal["esb", "ble"],
    peer: str | None = None,
    features: Iterable[int] = (2, 0x12, 0x13, 0x22, 0x23, 0x24, 0x30, 0x41, 0x42),
    timeout: float = 15.0,
) -> RadioInspection:
    """Open the selected H563 radio path, inspect it, and release the temporary lease.

    Use a raw BLE key or a receiver port and its selected 16-hex E73 peer.
    A missing board or incomplete path does not give permission to start or write.
    """
    if transport not in ("esb", "ble") or not isinstance(key, str) or not key.strip():
        raise ValueError("expected a selected BLE key or ESB receiver port")
    if transport == "esb" and peer is None:
        raise ValueError("ESB inspection requires the selected E73 peer")
    expected = None if peer is None else _peer(peer)
    raw = _native.inspect_radio_json(
        transport, key, expected, _features(features), _timeout(timeout)
    )
    result = json.loads(raw)
    observed = _peer(result["peer"])
    if (
        result["key"] != key
        or result["transport"] != transport
        or (expected is not None and observed != expected)
    ):
        raise ValueError("radio observation does not match the selected endpoint")
    generation = _counter(result["generation"], "generation")
    complete = result["complete"]
    if type(complete) is not bool:
        raise ValueError("invalid path completeness")
    targets = tuple(_target(row, TargetInspection) for row in result["targets"])
    ids = set()
    for hop in targets:
        if (
            type(hop.target) is not int
            or not 0 <= hop.target <= 7
            or hop.target in ids
            or hop.port != key
            or hop.generation != generation
            or hop.legacy_only
            or hop.complete is not complete
        ):
            raise ValueError("mixed or duplicate target observation")
        ids.add(hop.target)
        if complete and (
            not hop.persistent
            or not hop.boot_id
            or type(hop.path_id) is not int
            or not 0 < hop.path_id < 2**32
            or hop.link != (3 if transport == "esb" else 2)
        ):
            raise ValueError("incomplete target on a verified radio path")
    required = {0, 2, 3} if transport == "esb" else {0, 2}
    if complete and not required.issubset(ids):
        raise ValueError("missing required radio target")
    return RadioInspection(transport, key, observed, generation, complete, targets)
