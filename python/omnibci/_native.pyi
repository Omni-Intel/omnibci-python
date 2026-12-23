from typing import Any

SDK_VERSION: str
SDK_REVISION: str

class OmniBCIError(Exception): ...
class DeviceTimeoutError(OmniBCIError): ...
class InvalidStateError(OmniBCIError): ...
class ConfigurationError(OmniBCIError): ...
class DisconnectedError(OmniBCIError): ...
class BufferOverflowError(OmniBCIError): ...
class TransportError(OmniBCIError): ...

class NativeDevice:
    @staticmethod
    def connect(
        endpoint: str, timeout: float, device_type: str = "esp32"
    ) -> NativeDevice: ...
    def start(self, timeout: float) -> None: ...
    def stop(self, timeout: float) -> None: ...
    def close(self, timeout: float) -> None: ...
    def configure(self, config_json: str, timeout: float) -> None: ...
    def set_lead_off(self, mask: int, timeout: float) -> None: ...
    def scan_impedance_esp32(
        self, mask: int, series_kohm: float, timeout: float
    ) -> tuple[list[float | None], int, int] | None: ...
    def snapshot_json(self) -> str: ...
    def read(self, timeout: float) -> dict[str, Any]: ...
    def read_triggers_json(self) -> str: ...

def serial_ports() -> list[str]: ...
def discover_ble_json(timeout: float, device_type: str = "esp32") -> str: ...
def inspect_usb_json(
    port: str, family: str, controlled_start: bool, features: list[int], timeout: float
) -> str: ...
def set_usb_rate_pilot_json(
    port: str,
    expected_uid: str,
    expected_sps: int,
    new_sps: int,
    controlled_start: bool,
    qualified_pilot: bool,
) -> str: ...
def read_radio_rate_json(
    transport: str,
    key: str,
    peer: str | None,
    timeout: float,
) -> str: ...
def set_radio_rate_pilot_json(
    transport: str,
    key: str,
    expected_uid: str,
    expected_sps: int,
    new_sps: int,
    peer: str | None,
    qualified_pilot: bool,
    timeout: float,
) -> str: ...
def capture_usb_stream_pilot_json(
    port: str,
    expected_uid: str,
    duration_s: float,
    controlled_start: bool,
    qualified_pilot: bool,
) -> str: ...
def capture_radio_stream_pilot_json(
    transport: str,
    key: str,
    expected_uid: str,
    duration_s: float,
    peer: str | None,
    qualified_pilot: bool,
    timeout: float,
) -> str: ...
def inspect_odmx_tcp_json(
    host: str,
    port: int,
    features: list[int],
    include_health: bool,
    timeout: float,
) -> str: ...
def rk3506_record_cycle_json(
    host: str,
    port: int,
    expected_uid: str,
    marker_code: int | None,
    preview_blocks: int,
    timeout: float,
) -> str: ...
def decode_band_imu_status_json(command: int, raw: bytes) -> str: ...
def decode_band_imu_packets_json(
    generation: int,
    accel_range_g: int,
    gyro_range_dps: int,
    packets: list[bytes],
) -> str: ...
def inspect_odmx_maintenance_json(
    host: str,
    port: int,
    target: int,
    timeout: float,
) -> str: ...
def export_odmx_log_json(
    host: str,
    port: int,
    expected_uid: str,
    job_id_hex: str | None,
    max_bytes: int,
    local_authorized: bool,
    timeout: float,
) -> str: ...
def list_odmx_records_json(
    host: str,
    port: int,
    expected_uid: str,
    job_id_hex: str | None,
    local_authorized: bool,
    confidential_channel: bool,
    timeout: float,
) -> str: ...
def export_odmx_record_json(
    host: str,
    port: int,
    expected_uid: str,
    record_id_hex: str,
    job_id_hex: str | None,
    local_authorized: bool,
    confidential_channel: bool,
    timeout: float,
) -> tuple[str, bytes]: ...
def check_odmp_manifest_file_json(
    manifest_192: bytes,
    image_bytes: bytes,
) -> str: ...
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
) -> str: ...
def list_dongles_json() -> str: ...
def inspect_radio_json(
    transport: str,
    key: str,
    peer: str | None,
    features: list[int],
    timeout: float,
) -> str: ...
def discover_dongles_json(timeout: float) -> str: ...
def decode_frames(
    data: bytes, gains: tuple[int, ...], device_type: str = "esp32"
) -> dict[str, Any]: ...

class NativeTriggerController:
    @staticmethod
    def connect(port: str, timeout: float) -> NativeTriggerController: ...
    @staticmethod
    def available_ports() -> list[str]: ...
    def send(self, code: int) -> None: ...
    def close(self) -> None: ...
    def is_open(self) -> bool: ...

def decode_triggers_json(data: bytes) -> str: ...
