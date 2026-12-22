"""Direct OmniBCI acquisition backed by the Rust SDK."""

from . import _native
from .api import (
    Board,
    ComponentFirmware,
    DeviceInfo,
    DeviceMetadata,
    DongleBoardInfo,
    DongleCandidate,
    DongleInfo,
    FeatureInfo,
    FrontendConfig,
    ImpedanceResult,
    ImpedanceScanResult,
    PartialReadError,
    RadioInspection,
    SampleBatch,
    Snapshot,
    Stm32Config,
    TargetInspection,
    TriggerEvent,
    TriggerTiming,
    UsbInspection,
    UsbRateReport,
    decode_frames,
    decode_triggers,
)
from .trigger import TriggerController

OmniBCIError = _native.OmniBCIError
DeviceTimeoutError = _native.DeviceTimeoutError
InvalidStateError = _native.InvalidStateError
ConfigurationError = _native.ConfigurationError
DisconnectedError = _native.DisconnectedError
BufferOverflowError = _native.BufferOverflowError
TransportError = _native.TransportError
__version__ = "0.3.6"
SDK_VERSION = _native.SDK_VERSION
SDK_REVISION = _native.SDK_REVISION
__all__ = [
    "Board",
    "TriggerEvent",
    "TriggerTiming",
    "decode_triggers",
    "TriggerController",
    "ComponentFirmware",
    "DeviceInfo",
    "DeviceMetadata",
    "DongleBoardInfo",
    "DongleCandidate",
    "FeatureInfo",
    "RadioInspection",
    "TargetInspection",
    "UsbInspection",
    "UsbRateReport",
    "DongleInfo",
    "FrontendConfig",
    "ImpedanceResult",
    "ImpedanceScanResult",
    "Stm32Config",
    "SampleBatch",
    "Snapshot",
    "PartialReadError",
    "decode_frames",
    "OmniBCIError",
    "DeviceTimeoutError",
    "InvalidStateError",
    "ConfigurationError",
    "DisconnectedError",
    "BufferOverflowError",
    "TransportError",
    "SDK_VERSION",
    "SDK_REVISION",
]
