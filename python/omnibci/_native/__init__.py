"""Dispatch native operations lazily, without importing a driver at startup."""

from __future__ import annotations

import sys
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
    "list_dongles_json",
    "discover_dongles_json",
    "inspect_usb_json",
    "inspect_radio_json",
    "set_usb_rate_pilot_json",
    "read_radio_rate_json",
    "set_radio_rate_pilot_json",
    "capture_usb_stream_pilot_json",
    "capture_radio_stream_pilot_json",
    "inspect_odmx_tcp_json",
    "rk3506_record_cycle_json",
    "decode_band_imu_status_json",
    "decode_band_imu_packets_json",
    "inspect_odmx_maintenance_json",
    "export_odmx_log_json",
    "list_odmx_records_json",
    "export_odmx_record_json",
    "check_odmp_manifest_file_json",
    "evaluate_odmp_boot_report_json",
    "decode_frames",
    "decode_triggers_json",
    "scan_emg_dongle_json",
    "decode_emg_battery_json",
    "check_emg_battery_capability",
    "decode_emg_imu_status_json",
    "decode_emg_imu_sample_json",
    "decode_emg_magnetic_json",
    "validate_dual_emg_rig_json",
    "swap_dual_emg_rig_json",
]

# Build contract for the core; every loaded extension must agree.
__version__ = "0.4.0"
SDK_VERSION = "0.5.7"
SDK_REVISION = "63b1ea427d43f61bd9e97e7df05079f4e702a045"
_MODULES = {
    "eeg8": "_omnibci_eeg8",
    "eeg32": "_omnibci_eeg32",
    "emg8": "_omnibci_emg8",
    "trigger": "_omnibci_trigger",
}
_SHARED_BACKENDS = ("eeg8", "eeg32", "emg8")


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


def _load_shared() -> ModuleType:
    """Load an acquisition backend for cross-product protocol and maintenance helpers."""
    for name in _SHARED_BACKENDS:
        if _MODULES[name] in sys.modules:
            return _load(name)
    for name in _SHARED_BACKENDS:
        if has_backend(name):
            return _load(name)
    raise BackendNotInstalledError(
        f"An acquisition backend is not installed. Run: python -m pip install "
        f'"omnibci[eeg8]=={__version__}", "omnibci[eeg32]=={__version__}", or "omnibci[emg8]=={__version__}"'
    )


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


def list_dongles_json() -> str:
    return _load("eeg32").list_dongles_json()


def discover_dongles_json(timeout: float) -> str:
    return _load("eeg32").discover_dongles_json(timeout)


def inspect_usb_json(
    port: str, family: str, controlled_start: bool, features: list[int], timeout: float
) -> str:
    if family == "esp32":
        backend = "eeg8"
    elif family in ("stm32", "stm32-ad1"):
        backend = "eeg32"
    else:
        raise ValueError("confirm the USB family, port and controlled startup")
    return _load(backend).inspect_usb_json(
        port, family, controlled_start, features, timeout
    )


def inspect_radio_json(
    transport: str,
    key: str,
    peer: str | None,
    features: list[int],
    timeout: float,
) -> str:
    return _load("eeg32").inspect_radio_json(transport, key, peer, features, timeout)


def set_usb_rate_pilot_json(
    port: str,
    expected_uid: str,
    expected_sps: int,
    new_sps: int,
    controlled_start: bool,
    qualified_pilot: bool,
) -> str:
    return _load("eeg32").set_usb_rate_pilot_json(
        port, expected_uid, expected_sps, new_sps, controlled_start, qualified_pilot
    )


def read_radio_rate_json(
    transport: str,
    key: str,
    peer: str | None,
    timeout: float,
) -> str:
    return _load("eeg32").read_radio_rate_json(transport, key, peer, timeout)


def set_radio_rate_pilot_json(
    transport: str,
    key: str,
    expected_uid: str,
    expected_sps: int,
    new_sps: int,
    peer: str | None,
    qualified_pilot: bool,
    timeout: float,
) -> str:
    return _load("eeg32").set_radio_rate_pilot_json(
        transport,
        key,
        expected_uid,
        expected_sps,
        new_sps,
        peer,
        qualified_pilot,
        timeout,
    )


def capture_usb_stream_pilot_json(
    port: str,
    expected_uid: str,
    duration_s: float,
    controlled_start: bool,
    qualified_pilot: bool,
) -> str:
    return _load("eeg32").capture_usb_stream_pilot_json(
        port, expected_uid, duration_s, controlled_start, qualified_pilot
    )


def capture_radio_stream_pilot_json(
    transport: str,
    key: str,
    expected_uid: str,
    duration_s: float,
    peer: str | None,
    qualified_pilot: bool,
    timeout: float,
) -> str:
    return _load("eeg32").capture_radio_stream_pilot_json(
        transport, key, expected_uid, duration_s, peer, qualified_pilot, timeout
    )


def inspect_odmx_tcp_json(
    host: str,
    port: int,
    features: list[int],
    include_health: bool,
    timeout: float,
) -> str:
    return _load_shared().inspect_odmx_tcp_json(
        host, port, features, include_health, timeout
    )


def rk3506_record_cycle_json(
    host: str,
    port: int,
    expected_uid: str,
    marker_code: int | None,
    preview_blocks: int,
    timeout: float,
) -> str:
    return _load_shared().rk3506_record_cycle_json(
        host, port, expected_uid, marker_code, preview_blocks, timeout
    )


def decode_band_imu_status_json(command: int, raw: bytes) -> str:
    return _load_shared().decode_band_imu_status_json(command, raw)


def decode_band_imu_packets_json(
    generation: int,
    accel_range_g: int,
    gyro_range_dps: int,
    packets: list[bytes],
) -> str:
    return _load_shared().decode_band_imu_packets_json(
        generation, accel_range_g, gyro_range_dps, packets
    )


def inspect_odmx_maintenance_json(
    host: str,
    port: int,
    target: int,
    timeout: float,
) -> str:
    return _load_shared().inspect_odmx_maintenance_json(host, port, target, timeout)


def export_odmx_log_json(
    host: str,
    port: int,
    expected_uid: str,
    job_id_hex: str | None,
    max_bytes: int,
    local_authorized: bool,
    timeout: float,
) -> str:
    return _load_shared().export_odmx_log_json(
        host, port, expected_uid, job_id_hex, max_bytes, local_authorized, timeout
    )


def list_odmx_records_json(
    host: str,
    port: int,
    expected_uid: str,
    job_id_hex: str | None,
    local_authorized: bool,
    confidential_channel: bool,
    timeout: float,
) -> str:
    return _load_shared().list_odmx_records_json(
        host,
        port,
        expected_uid,
        job_id_hex,
        local_authorized,
        confidential_channel,
        timeout,
    )


def export_odmx_record_json(
    host: str,
    port: int,
    expected_uid: str,
    record_id_hex: str,
    job_id_hex: str | None,
    local_authorized: bool,
    confidential_channel: bool,
    timeout: float,
) -> tuple[str, bytes]:
    return _load_shared().export_odmx_record_json(
        host,
        port,
        expected_uid,
        record_id_hex,
        job_id_hex,
        local_authorized,
        confidential_channel,
        timeout,
    )


def check_odmp_manifest_file_json(
    manifest_192: bytes,
    image_bytes: bytes,
) -> str:
    return _load_shared().check_odmp_manifest_file_json(manifest_192, image_bytes)


def evaluate_odmp_boot_report_json(
    manifest_192: bytes,
    target: int,
    original_uid: str,
    previous_boot: int,
    job_id_hex: str,
    expected_slot: int,
    through_bridge: bool,
    info_40: bytes,
    boot_report_96: bytes,
    original_board_uid: str | None,
    current_board_uid: str | None,
) -> str:
    return _load_shared().evaluate_odmp_boot_report_json(
        manifest_192,
        target,
        original_uid,
        previous_boot,
        job_id_hex,
        expected_slot,
        through_bridge,
        info_40,
        boot_report_96,
        original_board_uid,
        current_board_uid,
    )


def decode_frames(data: bytes, gains, device_type: str = "eeg8") -> dict:
    name = _device_type(device_type)
    return _load(name).decode_frames(data, gains, name)


def decode_triggers_json(data: bytes) -> str:
    return _load("eeg32").decode_triggers_json(data)


def scan_emg_dongle_json(port: str, timeout: float) -> str:
    return _load("emg8").scan_emg_dongle_json(port, timeout)


def decode_emg_battery_json(reply: bytes) -> str:
    return _load("emg8").decode_emg_battery_json(reply)


def check_emg_battery_capability(firmware: str, protocol: str, dongle: bool) -> None:
    _load("emg8").check_emg_battery_capability(firmware, protocol, dongle)


def decode_emg_imu_status_json(command: int, reply: bytes) -> str:
    return _load("emg8").decode_emg_imu_status_json(command, reply)


def decode_emg_imu_sample_json(packet: bytes) -> str:
    return _load("emg8").decode_emg_imu_sample_json(packet)


def decode_emg_magnetic_json(reply: bytes) -> str:
    return _load("emg8").decode_emg_magnetic_json(reply)


def validate_dual_emg_rig_json(json_str: str) -> None:
    _load("emg8").validate_dual_emg_rig_json(json_str)


def swap_dual_emg_rig_json(json_str: str) -> str:
    return _load("emg8").swap_dual_emg_rig_json(json_str)


class NativeTriggerController:
    @staticmethod
    def connect(port: str, timeout: float):
        return _load("trigger").NativeTriggerController.connect(port, timeout)

    @staticmethod
    def available_ports() -> list[str]:
        return _load("trigger").NativeTriggerController.available_ports()
