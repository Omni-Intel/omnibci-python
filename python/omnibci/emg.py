"""CH585F + ADS1298 EMG-8CH Dongle scan, battery/IMU telemetry and dual-limb rig models."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Literal

from . import _native
from .config import _timeout

_MAC_RE = re.compile(r"^[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}$")


def _normalize_mac(mac: str) -> str:
    if not isinstance(mac, str) or not _MAC_RE.fullmatch(mac.strip()):
        raise ValueError("BLE MAC must have format 'AA:BB:CC:DD:EE:FF'")
    return mac.strip().upper()


def _mac_to_wire_bytes(mac: str) -> list[int]:
    parts = _normalize_mac(mac).split(":")
    return [int(part, 16) for part in reversed(parts)]


def _wire_bytes_to_mac(wire: list[int]) -> str:
    return ":".join(f"{b:02X}" for b in reversed(wire))


@dataclass(frozen=True)
class EmgDongleBoardInfo:
    """One advertising EMG-8CH wristband observed by an EMG USB Dongle (v2.1.14+)."""

    port: str
    mac: str
    addr_type: int = 1
    rssi_dbm: int = -127

    def __post_init__(self) -> None:
        if not isinstance(self.port, str) or not self.port.strip():
            raise ValueError("port must be a non-empty serial port string")
        object.__setattr__(self, "mac", _normalize_mac(self.mac))
        if type(self.addr_type) is not int or self.addr_type not in (0, 1):
            raise ValueError("addr_type must be 0 (public) or 1 (random)")

    @property
    def short_id(self) -> str:
        return self.mac[-5:].replace(":", "")

    @property
    def endpoint(self) -> str:
        return f"serial://{self.port}?mac={self.mac}&addr_type={self.addr_type}"


@dataclass(frozen=True)
class EmgBatteryStatus:
    """Parsed 20-byte CH585F MCU ADC battery reply (command 0x15)."""

    supported: bool
    valid: bool
    fault: bool
    saturated: bool
    millivolts: int
    raw_adc: int
    sample_counter: int
    age_ms: int
    adc_pin_mv: int

    @property
    def volts(self) -> float:
        return self.millivolts / 1000.0


@dataclass(frozen=True)
class EmgBatteryView:
    """Managed EMG battery telemetry view with staleness and UI labels."""

    status: EmgBatteryStatus | None
    error: str | None
    sample_age_s: float | None
    is_stale: bool
    busy: bool
    label: str
    detail: str

    @classmethod
    def _from_wire(cls, data: dict) -> EmgBatteryView:
        status = (
            EmgBatteryStatus(**data["status"])
            if data.get("status") is not None
            else None
        )
        return cls(
            status=status,
            error=data.get("error"),
            sample_age_s=data.get("sample_age_s"),
            is_stale=bool(data["is_stale"]),
            busy=bool(data["busy"]),
            label=data["label"],
            detail=data["detail"],
        )


@dataclass(frozen=True)
class EmgImuStatus:
    """Parsed 20-byte CH585F V3 IMU status reply (commands 0x13 / 0x14)."""

    requested: bool
    state: Literal["off", "starting", "on", "stopping", "fault"]
    error: int
    configured: int
    error_count: int
    generation: int

    @property
    def six_axis_only(self) -> bool:
        return self.configured == 1


@dataclass(frozen=True)
class EmgImuSample:
    """One 16-byte six-axis IMU preview packet ('R' header)."""

    sequence: int
    tick: int
    gyro_raw: tuple[int, int, int]
    accel_raw: tuple[int, int, int]
    gyro_dps: tuple[float, float, float]
    accel_g: tuple[float, float, float]
    age_s: float | None = None

    @classmethod
    def _from_wire(cls, data: dict) -> EmgImuSample:
        return cls(
            sequence=data["sequence"],
            tick=data["tick"],
            gyro_raw=tuple(data["gyro_raw"]),
            accel_raw=tuple(data["accel_raw"]),
            gyro_dps=tuple(data["gyro_dps"]),
            accel_g=tuple(data["accel_g"]),
            age_s=data.get("age_s"),
        )


@dataclass(frozen=True)
class EmgImuView:
    """Managed CH585F V3 IMU control state and recent 5-second preview window."""

    supported: bool | None
    status: EmgImuStatus | None
    busy: bool
    error: str | None
    stream_ok: bool
    stream_error: str | None
    is_measuring: bool
    label: str
    fresh_sample: EmgImuSample | None
    samples: tuple[EmgImuSample, ...]

    @classmethod
    def _from_wire(cls, data: dict) -> EmgImuView:
        return cls(
            supported=data.get("supported"),
            status=(
                EmgImuStatus(**data["status"])
                if data.get("status") is not None
                else None
            ),
            busy=bool(data["busy"]),
            error=data.get("error"),
            stream_ok=bool(data.get("stream_ok", False)),
            stream_error=data.get("stream_error"),
            is_measuring=bool(data["is_measuring"]),
            label=data["label"],
            fresh_sample=(
                EmgImuSample._from_wire(data["fresh_sample"])
                if data.get("fresh_sample") is not None
                else None
            ),
            samples=tuple(
                EmgImuSample._from_wire(item) for item in data.get("samples", ())
            ),
        )


@dataclass(frozen=True)
class EmgMagneticSample:
    """One idle MMC5603 three-axis magnetic reading in microteslas (command 0x19)."""

    ut: tuple[float, float, float]

    @classmethod
    def _from_wire(cls, data: dict) -> EmgMagneticSample:
        ut = data["ut"]
        return cls(ut=(float(ut[0]), float(ut[1]), float(ut[2])))


class LimbSide(StrEnum):
    LEFT = "left"
    RIGHT = "right"

    @property
    def opposite(self) -> LimbSide:
        return LimbSide.RIGHT if self is LimbSide.LEFT else LimbSide.LEFT

    @property
    def channel_prefix(self) -> str:
        return "L" if self is LimbSide.LEFT else "R"


class LimbSite(StrEnum):
    LEFT_HAND = "left_hand"
    LEFT_ARM = "left_arm"
    RIGHT_HAND = "right_hand"
    RIGHT_ARM = "right_arm"

    @property
    def side(self) -> LimbSide:
        return (
            LimbSide.LEFT
            if self in (LimbSite.LEFT_HAND, LimbSite.LEFT_ARM)
            else LimbSide.RIGHT
        )

    @property
    def mirrored(self) -> LimbSite:
        return {
            LimbSite.LEFT_HAND: LimbSite.RIGHT_HAND,
            LimbSite.LEFT_ARM: LimbSite.RIGHT_ARM,
            LimbSite.RIGHT_HAND: LimbSite.LEFT_HAND,
            LimbSite.RIGHT_ARM: LimbSite.LEFT_ARM,
        }[self]

    @property
    def label_zh(self) -> str:
        return {
            LimbSite.LEFT_HAND: "左手",
            LimbSite.LEFT_ARM: "左臂",
            LimbSite.RIGHT_HAND: "右手",
            LimbSite.RIGHT_ARM: "右臂",
        }[self]

    @property
    def label_en(self) -> str:
        return {
            LimbSite.LEFT_HAND: "Left Hand",
            LimbSite.LEFT_ARM: "Left Arm",
            LimbSite.RIGHT_HAND: "Right Hand",
            LimbSite.RIGHT_ARM: "Right Arm",
        }[self]


@dataclass(frozen=True)
class EmgSlotBinding:
    """Binding of one limb slot to a dedicated EMG USB Dongle port and target MAC."""

    side: LimbSide | Literal["left", "right"]
    site: LimbSite | Literal["left_hand", "left_arm", "right_hand", "right_arm"]
    port_name: str
    target_mac: str | None = None
    addr_type: int = 1

    def __post_init__(self) -> None:
        object.__setattr__(self, "side", LimbSide(self.side))
        object.__setattr__(self, "site", LimbSite(self.site))
        if not isinstance(self.port_name, str):
            raise TypeError("port_name must be a str")
        if self.target_mac is not None:
            object.__setattr__(self, "target_mac", _normalize_mac(self.target_mac))
        if type(self.addr_type) is not int or self.addr_type not in (0, 1):
            raise ValueError("addr_type must be 0 or 1")

    @property
    def endpoint(self) -> str:
        port = self.port_name.strip()
        if self.target_mac is None:
            return f"serial://{port}"
        return f"serial://{port}?mac={self.target_mac}&addr_type={self.addr_type}"

    def _wire(self) -> dict:
        target = (
            {"addr_type": self.addr_type, "mac": _mac_to_wire_bytes(self.target_mac)}
            if self.target_mac is not None
            else None
        )
        return {
            "side": str(self.side),
            "site": str(self.site),
            "port_name": self.port_name,
            "target": target,
        }

    @classmethod
    def _from_wire(cls, data: dict) -> EmgSlotBinding:
        target = data.get("target")
        return cls(
            side=LimbSide(data["side"]),
            site=LimbSite(data["site"]),
            port_name=data["port_name"],
            target_mac=_wire_bytes_to_mac(target["mac"]) if target else None,
            addr_type=target["addr_type"] if target else 1,
        )


@dataclass(frozen=True)
class DualEmgRigConfig:
    """Dual-limb EMG Dongle rig configuration with anti-crosstalk validation."""

    left: EmgSlotBinding | None = None
    right: EmgSlotBinding | None = None

    def _wire(self) -> dict:
        return {
            "left": self.left._wire() if self.left is not None else None,
            "right": self.right._wire() if self.right is not None else None,
        }

    def validate(self) -> None:
        _native.validate_dual_emg_rig_json(json.dumps(self._wire()))

    def swap_sides(self) -> DualEmgRigConfig:
        swapped = json.loads(_native.swap_dual_emg_rig_json(json.dumps(self._wire())))
        return DualEmgRigConfig(
            left=EmgSlotBinding._from_wire(swapped["left"])
            if swapped["left"]
            else None,
            right=(
                EmgSlotBinding._from_wire(swapped["right"])
                if swapped["right"]
                else None
            ),
        )


def scan_emg_dongle(port: str, *, timeout: float = 3.0) -> list[EmgDongleBoardInfo]:
    """Scan advertising EMG-8CH boards through an idle EMG USB Dongle (v2.1.14+)."""
    if not isinstance(port, str) or not port.strip():
        raise ValueError("port must be a non-empty serial port string")
    items = json.loads(_native.scan_emg_dongle_json(port.strip(), _timeout(timeout)))
    return [
        EmgDongleBoardInfo(
            port=item["port"],
            mac=item["mac"],
            addr_type=item["addr_type"],
            rssi_dbm=item["rssi_dbm"],
        )
        for item in items
    ]


def decode_emg_battery(reply: bytes) -> EmgBatteryStatus:
    """Parse a 20-byte CH585F GET_BATTERY (0x15) reply."""
    if not isinstance(reply, bytes):
        raise TypeError("reply must be bytes")
    return EmgBatteryStatus(**json.loads(_native.decode_emg_battery_json(reply)))


def check_emg_battery_capability(
    firmware: str, protocol: str, *, dongle: bool = False
) -> None:
    """Verify board and optional Dongle USB versions for EMG battery polling."""
    if (
        not isinstance(firmware, str)
        or not isinstance(protocol, str)
        or type(dongle) is not bool
    ):
        raise TypeError("firmware and protocol must be str and dongle must be bool")
    _native.check_emg_battery_capability(firmware, protocol, dongle)


def decode_emg_imu_status(command: int, reply: bytes) -> EmgImuStatus:
    """Parse a 20-byte CH585F SET_IMU (0x13) or GET_IMU (0x14) reply."""
    if type(command) is not int or not 0 <= command <= 255:
        raise ValueError("command must be an integer byte")
    if not isinstance(reply, bytes):
        raise TypeError("reply must be bytes")
    return EmgImuStatus(
        **json.loads(_native.decode_emg_imu_status_json(command, reply))
    )


def decode_emg_imu_sample(packet: bytes) -> EmgImuSample:
    """Parse one 16-byte CH585F six-axis IMU preview notification."""
    if not isinstance(packet, bytes):
        raise TypeError("packet must be bytes")
    return EmgImuSample._from_wire(
        json.loads(_native.decode_emg_imu_sample_json(packet))
    )


def decode_emg_magnetic(reply: bytes) -> EmgMagneticSample:
    """Parse a 20-byte CH585F GET_MAG (0x19) three-axis magnetic reply."""
    if not isinstance(reply, bytes):
        raise TypeError("reply must be bytes")
    return EmgMagneticSample._from_wire(
        json.loads(_native.decode_emg_magnetic_json(reply))
    )
