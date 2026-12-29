"""Immutable descriptions of devices, snapshots, events and measurements."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

from . import impedance
from .config import (
    DeviceType,
    DeviceTypeLike,
    EmgConfig,
    FrontendConfig,
    Stm32Config,
    _device_type,
)


@dataclass(frozen=True)
class DeviceInfo:
    id: str
    name: str
    transport: Literal["serial", "ble", "esb"]
    address: str
    rssi_dbm: int | None = None
    device_type: DeviceTypeLike = DeviceType.EEG8

    def __post_init__(self) -> None:
        object.__setattr__(self, "device_type", _device_type(self.device_type))

    def __setstate__(self, state: dict) -> None:
        # Pickle bypasses __init__, and 0.3.x stored the MCU name as a string.
        self.__dict__.update(state)
        self.__post_init__()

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
        mcu = re.match(r"(ESP32-C3|STM32H563|CH585F)\b", hardware)
        model = re.search(
            r"\b(?:OmniBCI-8CH|EEG-(?:8|32)-V\d+|EMG-8CH(?:-V\d+)?)\b", hardware
        )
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
    config: FrontendConfig | Stm32Config | EmgConfig | None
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
