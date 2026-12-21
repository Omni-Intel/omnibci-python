"""Dispatch native operations lazily, without importing a driver at startup."""

from __future__ import annotations

from importlib import import_module
from importlib.util import find_spec
from types import ModuleType

from ..config import _device_type
from ..errors import (
    BackendNotInstalledError,
    BufferOverflowError,
    ConfigurationError,
    DeviceTimeoutError,
    DisconnectedError,
    InvalidStateError,
    OmniBCIError,
    TransportError,
)

# Keep legacy exception lookups working without importing any Rust module.
__all__ = [
    "BufferOverflowError",
    "ConfigurationError",
    "DeviceTimeoutError",
    "DisconnectedError",
    "InvalidStateError",
    "OmniBCIError",
    "TransportError",
    "NativeDevice",
    "NativeTriggerController",
    "SDK_VERSION",
    "SDK_REVISION",
    "available_backends",
    "has_backend",
    "serial_ports",
    "discover_ble_json",
    "discover_dongles_json",
    "decode_frames",
    "decode_triggers_json",
]

# Build contract for the core; every loaded extension must agree.
__version__ = "0.4.0"
SDK_VERSION = "0.5.6"
SDK_REVISION = "70719fe17e42dbe3171bb5acb82ff28a0ff34f85"
_MODULES = {
    "eeg8": "_omnibci_eeg8",
    "eeg32": "_omnibci_eeg32",
    "trigger": "_omnibci_trigger",
}


def has_backend(name: str) -> bool:
    """Check whether an extension is discoverable without loading its native code."""
    if name != "trigger":
        try:
            name = _device_type(name)
        except ValueError:
            return False
    return find_spec(_MODULES[name]) is not None


def available_backends() -> list[str]:
    """Return installed backend names in a stable order."""
    return [name for name in _MODULES if has_backend(name)]


def _load(name: str) -> ModuleType:
    module_name = _MODULES[name]
    try:
        module = import_module(module_name)
    except ModuleNotFoundError as error:
        # Preserve missing transitive dependencies and native loader failures.
        if error.name != module_name:
            raise
        raise BackendNotInstalledError(
            f'{name} backend is not installed. Run: python -m pip install "omnibci[{name}]=={__version__}"'
        ) from error
    if (
        getattr(module, "__version__", None) != __version__
        or getattr(module, "SDK_VERSION", None) != SDK_VERSION
        or getattr(module, "SDK_REVISION", None) != SDK_REVISION
    ):
        raise ImportError(
            f'Incompatible {name} backend. Run: python -m pip install --upgrade "omnibci[{name}]=={__version__}"'
        )
    return module


class NativeDevice:
    @staticmethod
    def connect(endpoint: str, timeout: float, device_type: str = "eeg8"):
        name = _device_type(device_type)
        return _load(name).NativeDevice.connect(endpoint, timeout, name)


def serial_ports(device_type: str = "eeg8") -> list[str]:
    return _load(_device_type(device_type)).serial_ports()


def discover_ble_json(timeout: float, device_type: str = "eeg8") -> str:
    name = _device_type(device_type)
    return _load(name).discover_ble_json(timeout, name)


def discover_dongles_json(timeout: float) -> str:
    return _load("eeg32").discover_dongles_json(timeout)


def decode_frames(data: bytes, gains, device_type: str = "eeg8") -> dict:
    name = _device_type(device_type)
    return _load(name).decode_frames(data, gains, name)


def decode_triggers_json(data: bytes) -> str:
    return _load("eeg32").decode_triggers_json(data)


class NativeTriggerController:
    @staticmethod
    def connect(port: str, timeout: float):
        return _load("trigger").NativeTriggerController.connect(port, timeout)

    @staticmethod
    def available_ports() -> list[str]:
        return _load("trigger").NativeTriggerController.available_ports()
