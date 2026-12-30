"""Immutable descriptions of devices, snapshots, events and measurements."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

from . import impedance
from .config import (
    DeviceType,
    DeviceTypeLike,
    FrontendConfig,
    Stm32Config,
    _device_type,
)

_ZERO_BLE_ADDRESS = "00:00:00:00:00:00"
_BROADCAST_BLE_ADDRESS = "ff:ff:ff:ff:ff:ff"
_NIL_UUID = "00000000-0000-0000-0000-000000000000"
_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def _is_placeholder_ble_address(address: str) -> bool:
    trimmed = address.strip()
    return (
        not trimmed
        or trimmed == _ZERO_BLE_ADDRESS
        or trimmed.lower() == _BROADCAST_BLE_ADDRESS
    )


def _ble_peripheral_uuid(key: str, address: str) -> str | None:
    if not _is_placeholder_ble_address(address) and address != key:
        return None
    if key.startswith("PeripheralId(") and key.endswith(")"):
        candidate = key[len("PeripheralId(") : -1]
    else:
        candidate = key
    if _UUID_RE.match(candidate) and candidate != _NIL_UUID:
        return candidate
    return None


@dataclass(frozen=True)
class DeviceInfo:
    id: str
    name: str
    transport: Literal["serial", "ble", "esb"]
    address: str
    rssi_dbm: int | None = None
    device_type: DeviceTypeLike = DeviceType.EEG8
    peripheral_uuid: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "device_type", _device_type(self.device_type))
        if self.transport == "ble" and self.peripheral_uuid is None:
            object.__setattr__(
                self, "peripheral_uuid", _ble_peripheral_uuid(self.id, self.address)
            )

    def __setstate__(self, state: dict) -> None:
        # Pickle bypasses __init__, and 0.3.x stored the MCU name as a string.
        self.__dict__.update(state)
        if "peripheral_uuid" not in self.__dict__:
            self.__dict__["peripheral_uuid"] = None
        self.__post_init__()

    @property
    def ble_peripheral_uuid(self) -> str | None:
        return self.peripheral_uuid if self.transport == "ble" else None

    @property
    def display_address(self) -> str | None:
        if self.transport == "ble":
            if self.peripheral_uuid:
                return f"ID {self.peripheral_uuid[:8]}"
            if not _is_placeholder_ble_address(self.address):
                return self.address
            return None
        return self.address or None

    @property
    def endpoint(self) -> str:
        return f"{self.transport}://{self.id}"


@dataclass(frozen=True)
class DongleBoardInfo:
    """One STM32/E73 board discovered through a search-mode ESB dongle."""

    id: str
    port: str
    rssi_dbm: int | None = None
    owner: Literal["idle", "ble", "esb", "draining"] | None = None

    @property
    def is_occupied(self) -> bool:
        return self.owner is not None and self.owner != "idle"

    @property
    def endpoint(self) -> str:
        return f"esb://{self.port}?board={self.id}"


@dataclass(frozen=True)
class FeatureInfo:
    """One query result. None means unknown, never an inferred negative."""

    id: int
    supported: bool | None
    schema: int | None = None
    link_mask: int | None = None
    requires_idle: bool | None = None
    parameters: bytes | None = None
    available: bool | None = None
    enabled: bool | None = None
    reason: int | None = None


@dataclass(frozen=True)
class EligibilityInfo:
    """Three-state path-aware eligibility result."""

    board: Literal["supported", "unsupported", "unknown"]
    path: Literal["supported", "unsupported", "unknown"]
    codec: bool
    available: bool | None
    ready: bool


@dataclass(frozen=True)
class CapabilityAssessments:
    """Grouped M5 path-aware capability assessments for the inspected board."""

    bulk_config: EligibilityInfo
    usb_impedance_scan: EligibilityInfo
    usb_impedance_continuous: EligibilityInfo
    native_impedance_scan: EligibilityInfo
    native_impedance_continuous: EligibilityInfo
    live_loff: EligibilityInfo
    trigger_events: EligibilityInfo
    imu: EligibilityInfo
    sd_recording: EligibilityInfo
    device_recording: EligibilityInfo
    stream_subscription: EligibilityInfo


@dataclass(frozen=True)
class TargetInspection:
    """Offline evidence for a single target. The port is the selected endpoint key."""

    port: str
    legacy_only: bool
    vendor_id: int | None = None
    product_id: int | None = None
    board_id: int | None = None
    revision: tuple[int, int, int] | None = None
    board_source: int | None = None
    revision_source: int | None = None
    record_invalid: bool | None = None
    uid: str | None = None
    persistent: bool = False
    generation: int | None = None
    link: int | None = None
    boot_id: int | None = None
    path_id: int | None = None
    features: tuple[FeatureInfo, ...] = ()
    unavailable: tuple[tuple[int, int, int], ...] = ()
    target: int = 0
    complete: bool = False
    effective_rates: tuple[int, ...] | None = None
    assessments: CapabilityAssessments | None = None

    @property
    def board_uid(self) -> str | None:
        """A bridge or receiver identity cannot identify the acquisition board."""
        return self.uid if self.target == 0 and self.persistent else None

    def supports(self, feature_id: int) -> bool | None:
        """Return True, False or None for an unknown or unqueried feature."""
        return next(
            (item.supported for item in self.features if item.id == feature_id), None
        )


@dataclass(frozen=True)
class UsbInspection(TargetInspection):
    """Observation for one USB verification. Does not grant control."""


@dataclass(frozen=True)
class RadioInspection:
    """A released BLE or ESB path. Completeness does not authorize control."""

    transport: Literal["ble", "esb"]
    key: str
    peer: str
    generation: int
    complete: bool
    targets: tuple[TargetInspection, ...]

    @property
    def board(self) -> TargetInspection | None:
        return next((hop for hop in self.targets if hop.target == 0), None)

    @property
    def board_uid(self) -> str | None:
        board = self.board
        return board.board_uid if board else None

    def supports(self, feature_id: int) -> bool | None:
        """Query the acquisition board only. Missing evidence stays unknown."""
        board = self.board
        return board.supports(feature_id) if board else None


@dataclass(frozen=True)
class DongleCandidate:
    """Passive USB descriptor. Mode, firmware and paired boards are unverified."""

    port: str
    name: str
    vid: int
    pid: int


@dataclass(frozen=True)
class DongleInfo:
    """One ESB USB dongle probed via ``discovery::Dongle::open_with_version``."""

    port: str
    mode: Literal["search", "bound", "legacy"]
    firmware_version: str | None = None
    boards: tuple[DongleBoardInfo, ...] = ()

    @property
    def endpoint(self) -> str:
        return f"esb://{self.port}"


@dataclass(frozen=True)
class ComponentFirmware:
    """Independently reported firmware provenance for one device component.

    ``state`` is one of ``available``, ``unsupported``, ``timeout`` or
    ``read_failed``. Version, revision and dirty are absent when the component
    cannot report trustworthy provenance.
    """

    version: str | None = None
    revision: str | None = None
    dirty: bool | None = None
    state: str = ""
    protocol: str = ""

    @classmethod
    def _from_wire(cls, value: dict) -> ComponentFirmware:
        return cls(
            version=value.get("version"),
            revision=value.get("revision"),
            dirty=value.get("dirty"),
            state=value.get("state", ""),
            protocol=value.get("protocol", ""),
        )


@dataclass(frozen=True)
class DeviceMetadata:
    firmware: str
    hardware: str
    protocol: str
    stm32: ComponentFirmware | None = None
    e73: ComponentFirmware | None = None
    device_type: DeviceType | None = field(default=None, compare=False)
    model: str | None = None
    mcu: str | None = None

    @property
    def firmware_version(self) -> str | None:
        """Prefer the acquisition MCU version over composite transport text."""
        return (self.stm32.version if self.stm32 else None) or self.firmware or None

    @classmethod
    def _from_wire(cls, value: dict, device_type: DeviceType) -> DeviceMetadata:
        # SDK 0.5.6 can omit the USB board identity from a session snapshot.
        # An MCU or firmware version alone cannot distinguish board revisions.
        hardware = value["hardware"]
        mcu = re.match(r"(ESP32-C3|STM32H563)\b", hardware)
        model = re.search(r"\b(?:OmniBCI-8CH|EEG-(?:8|32)-V\d+(?:\.\d+)*)\b", hardware)
        return cls(
            device_type=device_type,
            model=value.get("model") or (model.group() if model else None),
            mcu=value.get("mcu") or (mcu.group() if mcu else None),
            firmware=value["firmware"],
            hardware=value["hardware"],
            protocol=value["protocol"],
            stm32=(
                ComponentFirmware._from_wire(value["stm32"])
                if value.get("stm32")
                else None
            ),
            e73=(
                ComponentFirmware._from_wire(value["e73"]) if value.get("e73") else None
            ),
        )


@dataclass(frozen=True)
class Snapshot:
    state: str
    metadata: DeviceMetadata | None
    config: FrontendConfig | Stm32Config | None
    generation: int
    samples: int
    missing_samples: int
    crc_errors: int
    ble: dict[str, int]
    error: str | None


@dataclass(frozen=True)
class ImpedanceResult:
    """One ESP32 or STM32 lead-off measurement.

    ``values_kohm`` has 8 or 32 entries, matching the device. Channels outside ``mask``, channels
    rejected by full-scale clipping and channels without enough finite valid
    samples stay None. ``clipped_mask`` is restricted to ``mask``.
    """

    mask: int
    series_kohm: float
    values_kohm: tuple[float | None, ...]
    clipped_mask: int


@dataclass(frozen=True)
class ImpedanceScanResult:
    """One ESP32 automatic per-channel impedance scan round.

    The SDK selects a verified firmware round or host-side, single-channel
    A9 measurements. Both paths preserve channel positions and return only
    after excitation is off and the original configuration has been restored.

    ``values_kohm`` has 8 entries: connected channels below
    ``open_threshold_kohm`` report their estimated impedance in kOhm, while
    open, clipped, invalid, or unselected channels are ``None``.
    ``raw_values_kohm`` retains the unthresholded per-channel kOhm estimates
    before open classification. ``open_mask`` marks channels classified as open
    (>= ``open_threshold_kohm``, full-scale clipped, or missing valid carrier).
    """

    mask: int
    series_kohm: float
    values_kohm: tuple[float | None, ...]
    raw_values_kohm: tuple[float | None, ...]
    open_mask: int
    clipped_mask: int
    open_threshold_kohm: float = impedance.ESP32_SCAN_OPEN_KOHM
    unmeasured_mask: int = 0


@dataclass(frozen=True)
class Esp32ImpedanceCapability:
    odcp_scan: bool
    odcp_continuous: bool
    srb1: bool
    srb2: bool
    dynamic_bias: bool
    legacy_b0: bool
    legacy_a9: bool

    @classmethod
    def _from_wire(cls, value: dict) -> Esp32ImpedanceCapability:
        return cls(
            odcp_scan=value["odcp_scan"],
            odcp_continuous=value["odcp_continuous"],
            srb1=value["srb1"],
            srb2=value["srb2"],
            dynamic_bias=value["dynamic_bias"],
            legacy_b0=value["legacy_b0"],
            legacy_a9=value["legacy_a9"],
        )


@dataclass(frozen=True)
class Esp32Capabilities:
    board: str
    board_id: int
    uid: str | None
    protocol_mode: str
    writable: bool
    channels: int
    sample_rates: tuple[int, ...]
    gains: tuple[int, ...]
    per_channel_gain: bool
    srb2_supported: bool
    input_modes: tuple[int, ...]
    bias_modes: tuple[int, ...]
    live_loff: bool
    impedance: Esp32ImpedanceCapability
    trigger_input: bool
    trigger_usb: bool
    trigger_ble: bool
    ble_codecs: tuple[int, ...]
    ble_format_eeg: str | None
    ble_format_triggers: str | None

    def ble_format(self, *, events: bool = False) -> str | None:
        return self.ble_format_triggers if events else self.ble_format_eeg

    @classmethod
    def _from_wire(cls, value: dict) -> Esp32Capabilities:
        return cls(
            board=value["board"],
            board_id=value["board_id"],
            uid=value.get("uid"),
            protocol_mode=value["protocol_mode"],
            writable=value["writable"],
            channels=value["channels"],
            sample_rates=tuple(value["sample_rates"]),
            gains=tuple(value["gains"]),
            per_channel_gain=value["per_channel_gain"],
            srb2_supported=value["srb2_supported"],
            input_modes=tuple(value["input_modes"]),
            bias_modes=tuple(value["bias_modes"]),
            live_loff=value["live_loff"],
            impedance=Esp32ImpedanceCapability._from_wire(value["impedance"]),
            trigger_input=value["trigger_input"],
            trigger_usb=value["trigger_usb"],
            trigger_ble=value["trigger_ble"],
            ble_codecs=tuple(value["ble_codecs"]),
            ble_format_eeg=value.get("ble_format_eeg"),
            ble_format_triggers=value.get("ble_format_triggers"),
        )


@dataclass(frozen=True)
class Esp32SessionStatus:
    owned: bool
    lease_seconds: int
    device_state: int
    config_revision: int
    active_epoch: int
    active_task: int

    @classmethod
    def _from_wire(cls, value: dict) -> Esp32SessionStatus:
        return cls(
            owned=value["owned"],
            lease_seconds=value["lease_seconds"],
            device_state=value["device_state"],
            config_revision=value["config_revision"],
            active_epoch=value["active_epoch"],
            active_task=value["active_task"],
        )


@dataclass(frozen=True)
class Stm32Capabilities:
    route: str
    table_revisions: tuple[tuple[int, int], ...]
    sample_rates: tuple[int, ...]
    impedance_scan: bool
    impedance_continuous: bool
    live_loff: bool
    battery_voltage: bool
    sd_status: bool
    sd_control: bool

    @classmethod
    def _from_wire(cls, value: dict) -> Stm32Capabilities:
        return cls(
            route=value["route"],
            table_revisions=tuple(
                sorted(
                    (int(target), revision)
                    for target, revision in value["table_revisions"].items()
                )
            ),
            sample_rates=tuple(value["sample_rates"]),
            impedance_scan=value["impedance_scan"],
            impedance_continuous=value["impedance_continuous"],
            live_loff=value["live_loff"],
            battery_voltage=value["battery_voltage"],
            sd_status=value["sd_status"],
            sd_control=value["sd_control"],
        )


@dataclass(frozen=True)
class TriggerTiming:
    trigger_timestamp_us: int
    anchor_timestamp_us: int


@dataclass(frozen=True)
class TriggerEvent:
    generation: int
    code: int
    sequence: int
    source_timestamp_ms: int | None
    timing: TriggerTiming | None
