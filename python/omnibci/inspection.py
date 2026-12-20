"""Passive receiver inventory and explicit, read-only USB inspection."""

from __future__ import annotations

import json
import re
from typing import Iterable, Literal

from . import _native
from .config import _timeout
from .models import DongleCandidate, FeatureInfo, UsbInspection


def list_dongles() -> list[DongleCandidate]:
    """List USB receiver candidates without opening ports or scanning for boards."""
    return [DongleCandidate(**row) for row in json.loads(_native.list_dongles_json())]


def _parse(data: str) -> UsbInspection:
    result = json.loads(data)
    uid = result.get("uid")
    if uid is not None and (
        not isinstance(uid, str)
        or not re.fullmatch(r"[0-9A-Fa-f]{32}", uid)
        or uid.upper() in {"0" * 32, "F" * 32}
    ):
        raise ValueError("invalid Device UID")
    for key in ("generation", "boot_id"):
        value = result.get(key)
        if value is not None:
            if (
                not isinstance(value, str)
                or not re.fullmatch(r"[1-9][0-9]{0,19}", value)
                or int(value) >= 2**64
            ):
                raise ValueError(f"invalid {key}")
            result[key] = int(value)
    if result.get("revision") is not None:
        result["revision"] = tuple(result["revision"])
    items = []
    for feature in result.get("features", []):
        if feature.get("parameters") is not None:
            feature["parameters"] = bytes(feature["parameters"])
        items.append(FeatureInfo(**feature))
    result["features"] = tuple(items)
    result["unavailable"] = tuple(tuple(item) for item in result.get("unavailable", []))
    return UsbInspection(**result)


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
    ids: list[int] = []
    for value in features:
        if type(value) is not int or not 0 <= value < 65535 or len(ids) >= 128:
            raise ValueError("expected at most 128 valid Feature IDs")
        ids.append(value)
    return _parse(
        _native.inspect_usb_json(
            port, family, True, list(dict.fromkeys(ids)), _timeout(timeout)
        )
    )
