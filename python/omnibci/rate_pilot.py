"""Explicit H563 USB sample-rate pilot. No automatic retries."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, fields
from typing import Any, Literal

from . import _native

RatePilotState = Literal["not_sent", "rejected", "unknown", "verified"]


@dataclass(frozen=True)
class UsbRateReport:
    """一次 H563 USB Data CDC 采样率试点写入结果。

    仅适用于受控启动、独占且已核实双向试点固件的 USB Data CDC。
    当 ``state == "unknown"`` 或返回校验出错时不要盲目重发或自动重试，应先
    独立核对设备状态与 ``pending_txid``。``closed`` 为 ``False`` 时 ``state``
    仍可能为 ``"verified"``，``close_error`` 独立保留关闭阶段错误。
    """

    port: str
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


def _uid(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9a-fA-F]{32}", value):
        raise ValueError("expected a 32-digit hexadecimal UID")
    if value.upper() in ("0" * 32, "F" * 32):
        raise ValueError("unprovisioned UID")
    return value.upper()


def _unique_fields(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("duplicate native report field")
    return data


def _parse_report(
    raw: str, port: str, uid: str, expected: int, requested: int
) -> UsbRateReport:
    if not isinstance(raw, str):
        raise ValueError("expected a native JSON rate report")
    data = json.loads(raw, object_pairs_hook=_unique_fields)
    if not isinstance(data, dict) or data.keys() != {
        f.name for f in fields(UsbRateReport)
    }:
        raise ValueError("invalid native rate report fields")
    data["uid"] = _uid(data["uid"])
    if data["port"] != port or data["uid"] != uid or data["requested_sps"] != requested:
        raise ValueError("native reply does not match the requested device and rate")
    if type(data["requested_sps"]) is not int:
        raise ValueError("invalid requested_sps")
    for key in ("baseline_sps", "applied_sps", "baseline_revision", "applied_revision"):
        value = data[key]
        limit = 1 << (16 if key.endswith("_sps") else 32)
        if value is not None and (type(value) is not int or not 0 < value < limit):
            raise ValueError(f"invalid {key}")
    for key in ("error", "close_error"):
        value = data[key]
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise ValueError(f"invalid {key}")
    tx = data["pending_txid"]
    if tx is not None:
        if (
            not isinstance(tx, str)
            or not re.fullmatch("[1-9][0-9]{0,19}", tx)
            or int(tx) >= 1 << 64
        ):
            raise ValueError("invalid pending_txid")
        data["pending_txid"] = int(tx)

    r = UsbRateReport(**data)
    if r.state not in ("unknown", "not_sent", "rejected", "verified"):
        raise ValueError("invalid SET outcome")
    if (r.baseline_sps is None) != (r.baseline_revision is None):
        raise ValueError("partial baseline")
    if r.closed is not None and type(r.closed) is not bool:
        raise ValueError("invalid CLOSE outcome")
    if (r.closed is False) != (r.close_error is not None):
        raise ValueError("inconsistent CLOSE outcome")
    pending = r.state == "unknown"
    if pending != (r.pending_txid is not None) or pending != (r.closed is None):
        raise ValueError("inconsistent pending transaction")
    if r.state == "verified":
        if (
            r.error is not None
            or r.baseline_sps != expected
            or r.baseline_revision is None
            or r.applied_sps != requested
            or r.applied_revision != r.baseline_revision + 1
        ):
            raise ValueError("unverified rate transition")
    elif r.error is None or r.applied_sps is not None or r.applied_revision is not None:
        raise ValueError("inconsistent unsuccessful rate transition")
    return r


def set_usb_rate_pilot(
    port: str,
    *,
    expected_uid: str,
    expected_sps: int,
    new_sps: int,
    controlled_start: bool = False,
    qualified_pilot: bool = False,
) -> UsbRateReport:
    """在已核实的 H563 USB 试点固件上独占 Data CDC，最多发送一次设置。

    两项声明必须显式为 True。只枚举本地 USB 端口以定位指定设备。
    出错或状态未知时请保留原事务信息，避免重发。关闭结果单独报告。
    """
    if controlled_start is not True or qualified_pilot is not True:
        raise ValueError("confirm controlled_start and qualified_pilot")
    if not isinstance(port, str) or not port or port != port.strip() or "\x00" in port:
        raise ValueError("invalid port")
    uid = _uid(expected_uid)
    for rate in (expected_sps, new_sps):
        if type(rate) is not int or rate not in (250, 500, 1000):
            raise ValueError("rates must be 250, 500 or 1000 SPS")
    if expected_sps == new_sps:
        raise ValueError("new_sps must differ from expected_sps")
    setter = getattr(_native, "set_usb_rate_pilot_json", None)
    if not callable(setter):
        raise _native.InvalidStateError("native extension lacks the H563 rate pilot")
    raw = setter(port, uid, expected_sps, new_sps, True, True)
    return _parse_report(raw, port, uid, expected_sps, new_sps)
