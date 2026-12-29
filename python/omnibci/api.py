"""Public Board operations and backwards-compatible API imports."""

from __future__ import annotations

import json
import threading
import time
from collections import deque
from typing import Callable, Iterator

from . import (
    _native,
    discovery,
    emg,
    impedance,
    inspection,
    maintenance,
    rate_pilot,
    stream_pilot,
    tasks,
)
from ._impedance import esp32, stm32
from .config import (
    DeviceType,
    DeviceTypeLike,
    EmgConfig,
    FrontendConfig,
    Stm32Config,
    _device_type,
    _timeout,
)
from .emg import (
    DualEmgRigConfig,
    EmgBatteryStatus,
    EmgBatteryView,
    EmgDongleBoardInfo,
    EmgImuSample,
    EmgImuStatus,
    EmgImuView,
    EmgMagneticSample,
    EmgSlotBinding,
    LimbSide,
    LimbSite,
    check_emg_battery_capability,
    decode_emg_battery,
    decode_emg_imu_sample,
    decode_emg_imu_status,
    decode_emg_magnetic,
    scan_emg_dongle,
)
from .maintenance import (
    MaintenanceExportedRecord,
    MaintenanceHealth,
    MaintenanceInfo,
    MaintenanceInspection,
    MaintenanceLogReport,
    MaintenanceProfile,
    MaintenanceRecordEntry,
    ManifestCheckResult,
    check_odmp_manifest_file,
    evaluate_odmp_boot_report,
    export_odmx_log,
    export_odmx_record,
    inspect_odmx_maintenance,
    list_odmx_records,
)
from .models import (
    CapabilityAssessments,
    ComponentFirmware,
    DeviceInfo,
    DeviceMetadata,
    DongleBoardInfo,
    DongleCandidate,
    DongleInfo,
    EligibilityInfo,
    FeatureInfo,
    ImpedanceResult,
    ImpedanceScanResult,
    RadioInspection,
    Snapshot,
    TargetInspection,
    TriggerEvent,
    TriggerTiming,
    UsbInspection,
)
from .rate_pilot import UsbRateReport
from .samples import (
    PartialReadError,
    SampleBatch,
    _combine,
    _trigger_events,
    decode_frames,
    decode_triggers,
)
from .stream_pilot import (
    RadioRateReading,
    RadioRateReport,
    RadioStreamPilotReport,
    StreamCounterReport,
    UsbStreamPilotReport,
)
from .tasks import (
    BandImuSample,
    BandImuStatus,
    HealthInfo,
    RecorderCycleReport,
    RecorderMarkerInfo,
    RecorderPreviewReport,
    RecorderStopReport,
    TcpInspection,
    decode_band_imu_packets,
    decode_band_imu_status,
)

__all__ = [
    "BandImuSample",
    "BandImuStatus",
    "Board",
    "CapabilityAssessments",
    "ComponentFirmware",
    "DeviceInfo",
    "DeviceType",
    "DeviceMetadata",
    "DongleBoardInfo",
    "DongleCandidate",
    "EligibilityInfo",
    "FeatureInfo",
    "HealthInfo",
    "MaintenanceExportedRecord",
    "MaintenanceHealth",
    "MaintenanceInfo",
    "MaintenanceInspection",
    "MaintenanceLogReport",
    "MaintenanceProfile",
    "MaintenanceRecordEntry",
    "ManifestCheckResult",
    "check_odmp_manifest_file",
    "evaluate_odmp_boot_report",
    "export_odmx_log",
    "export_odmx_record",
    "inspect_odmx_maintenance",
    "list_odmx_records",
    "RadioInspection",
    "RadioRateReading",
    "RadioRateReport",
    "RadioStreamPilotReport",
    "RecorderCycleReport",
    "RecorderMarkerInfo",
    "RecorderPreviewReport",
    "RecorderStopReport",
    "StreamCounterReport",
    "TargetInspection",
    "TcpInspection",
    "UsbInspection",
    "UsbRateReport",
    "UsbStreamPilotReport",
    "DongleInfo",
    "DualEmgRigConfig",
    "EmgBatteryStatus",
    "EmgBatteryView",
    "EmgConfig",
    "EmgDongleBoardInfo",
    "EmgImuSample",
    "EmgImuStatus",
    "EmgImuView",
    "EmgMagneticSample",
    "EmgSlotBinding",
    "FrontendConfig",
    "ImpedanceResult",
    "ImpedanceScanResult",
    "LimbSide",
    "LimbSite",
    "PartialReadError",
    "SampleBatch",
    "Snapshot",
    "Stm32Config",
    "TriggerEvent",
    "TriggerTiming",
    "check_emg_battery_capability",
    "decode_band_imu_packets",
    "decode_band_imu_status",
    "decode_emg_battery",
    "decode_emg_imu_sample",
    "decode_emg_imu_status",
    "decode_emg_magnetic",
    "decode_frames",
    "decode_triggers",
    "scan_emg_dongle",
]


class Board:
    """One device owner. Use connect() and a with block for explicit cleanup.

    Calls on one Board are serialized. Native hardware waits release the GIL.
    No Python callback runs in the device's ACK or receive thread.
    """

    def __init__(self, native_device, device_type: DeviceTypeLike = DeviceType.EEG8):
        self._device = native_device
        self._device_type = _device_type(device_type)
        self._pending: deque[SampleBatch] = deque()
        self._lock = threading.RLock()
        self._closed = False

    @classmethod
    def connect(
        cls,
        device: (
            str
            | DeviceInfo
            | DongleInfo
            | DongleBoardInfo
            | EmgDongleBoardInfo
            | EmgSlotBinding
        ),
        *,
        timeout: float = 15.0,
        device_type: DeviceTypeLike | None = None,
    ) -> Board:
        requested = _device_type(device_type) if device_type is not None else None
        if isinstance(device, DeviceInfo):
            kind = _device_type(device.device_type)
            if requested is not None and requested != kind:
                raise ValueError("device_type conflicts with discovered device")
        elif isinstance(device, (DongleInfo, DongleBoardInfo)):
            if requested is not None and requested != DeviceType.EEG32:
                raise ValueError("device_type conflicts with discovered ESB dongle")
            kind = DeviceType.EEG32
        elif isinstance(device, (EmgDongleBoardInfo, EmgSlotBinding)):
            if requested is not None and requested != DeviceType.EMG8:
                raise ValueError("device_type conflicts with EMG Dongle target")
            kind = DeviceType.EMG8
        else:
            kind = requested or DeviceType.EEG8
        endpoint = (
            device.endpoint
            if isinstance(
                device,
                (
                    DeviceInfo,
                    DongleInfo,
                    DongleBoardInfo,
                    EmgDongleBoardInfo,
                    EmgSlotBinding,
                ),
            )
            else device
        )
        if not isinstance(endpoint, str):
            raise TypeError(
                "device must be an endpoint string, DeviceInfo, DongleInfo, DongleBoardInfo, EmgDongleBoardInfo, or EmgSlotBinding"
            )
        timeout = _timeout(timeout)
        native = _native.NativeDevice.connect(endpoint, timeout, kind)
        return cls(native, kind)

    list_dongles = staticmethod(inspection.list_dongles)
    scan_emg_dongle = staticmethod(emg.scan_emg_dongle)
    inspect_usb = staticmethod(inspection.inspect_usb)
    set_usb_rate_pilot = staticmethod(rate_pilot.set_usb_rate_pilot)
    inspect_radio = staticmethod(inspection.inspect_radio)
    read_radio_rate = staticmethod(stream_pilot.read_radio_rate)
    set_radio_rate_pilot = staticmethod(stream_pilot.set_radio_rate_pilot)
    capture_usb_stream_pilot = staticmethod(stream_pilot.capture_usb_stream_pilot)
    capture_radio_stream_pilot = staticmethod(stream_pilot.capture_radio_stream_pilot)
    inspect_odmx_tcp = staticmethod(tasks.inspect_odmx_tcp)
    rk3506_record_cycle = staticmethod(tasks.rk3506_record_cycle)
    inspect_odmx_maintenance = staticmethod(maintenance.inspect_odmx_maintenance)
    export_odmx_log = staticmethod(maintenance.export_odmx_log)
    list_odmx_records = staticmethod(maintenance.list_odmx_records)
    export_odmx_record = staticmethod(maintenance.export_odmx_record)
    discover_dongles = staticmethod(discovery.discover_dongles)
    discover = staticmethod(discovery.discover)

    @property
    def snapshot(self) -> Snapshot:
        with self._lock:
            value = json.loads(self._device.snapshot_json())
            value["metadata"] = (
                DeviceMetadata._from_wire(value["metadata"], self._device_type)
                if value["metadata"]
                else None
            )
            config_cls = (
                Stm32Config
                if self._device_type == DeviceType.EEG32
                else (
                    EmgConfig
                    if self._device_type == DeviceType.EMG8
                    else FrontendConfig
                )
            )
            value["config"] = (
                config_cls._from_wire(value["config"]) if value["config"] else None
            )
            return Snapshot(**value)

    @property
    def info(self) -> DeviceMetadata | None:
        return self.snapshot.metadata

    def get_config(self) -> FrontendConfig | Stm32Config | EmgConfig:
        """Return the SDK's last confirmed hardware configuration."""
        config = self.snapshot.config
        if config is None:
            raise _native.InvalidStateError("configuration has not been confirmed")
        return config

    def _clear_pending(self) -> None:
        self._pending.clear()

    def _isolate(self, primary: BaseException) -> None:
        """Retire a failed session even if the native close also fails."""
        try:
            self.close()
        except BaseException as error:
            primary.add_note(f"close failed: {error}")
        finally:
            self._closed = True
            self._clear_pending()

    def _ensure_open(self) -> None:
        if self._closed:
            raise _native.DisconnectedError("board is closed")

    def configure(
        self,
        config: FrontendConfig | Stm32Config | EmgConfig,
        *,
        timeout: float = 3.0,
    ) -> None:
        expected = (
            Stm32Config
            if self._device_type == DeviceType.EEG32
            else (EmgConfig if self._device_type == DeviceType.EMG8 else FrontendConfig)
        )
        if not isinstance(config, expected):
            raise TypeError(f"config must be {expected.__name__}")
        with self._lock:
            self._ensure_open()
            self._device.configure(json.dumps(config._wire()), _timeout(timeout))

    @property
    def emg_battery(self) -> EmgBatteryView:
        """Latest managed CH585F battery telemetry view (polled every 10 seconds)."""
        with self._lock:
            self._ensure_open()
            if self._device_type != DeviceType.EMG8:
                raise _native.ConfigurationError("EMG battery telemetry requires EMG-8")
            return EmgBatteryView._from_wire(
                json.loads(self._device.emg_battery_json())
            )

    @property
    def emg_imu(self) -> EmgImuView:
        """Latest confirmed CH585F V3 IMU status and six-axis preview window."""
        with self._lock:
            self._ensure_open()
            if self._device_type != DeviceType.EMG8:
                raise _native.ConfigurationError("EMG IMU telemetry requires EMG-8")
            return EmgImuView._from_wire(json.loads(self._device.emg_imu_json()))

    def refresh_emg_imu(self, *, timeout: float = 5.0) -> EmgImuView:
        """Query the CH585F board's actual IMU state and wait until stable."""
        with self._lock:
            self._ensure_open()
            if self._device_type != DeviceType.EMG8:
                raise _native.ConfigurationError("EMG IMU control requires EMG-8")
            return EmgImuView._from_wire(
                json.loads(self._device.refresh_emg_imu_json(_timeout(timeout)))
            )

    def set_emg_imu(self, enabled: bool, *, timeout: float = 5.0) -> EmgImuView:
        """Enable or disable CH585F V3 six-axis IMU measurement and confirm state."""
        if type(enabled) is not bool:
            raise TypeError("enabled must be a bool")
        with self._lock:
            self._ensure_open()
            if self._device_type != DeviceType.EMG8:
                raise _native.ConfigurationError("EMG IMU control requires EMG-8")
            return EmgImuView._from_wire(
                json.loads(self._device.set_emg_imu_json(enabled, _timeout(timeout)))
            )

    def read_emg_magnetic(self, *, timeout: float = 3.0) -> EmgMagneticSample:
        """Read one idle MMC5603 three-axis magnetic sample while EMG is stopped."""
        with self._lock:
            self._ensure_open()
            if self._device_type != DeviceType.EMG8:
                raise _native.ConfigurationError("EMG magnetic reading requires EMG-8")
            return EmgMagneticSample._from_wire(
                json.loads(self._device.read_emg_magnetic_json(_timeout(timeout)))
            )

    def start(self, *, timeout: float = 5.0) -> None:
        with self._lock:
            self._ensure_open()
            self._device.start(_timeout(timeout))
            self._clear_pending()

    def read_triggers(self) -> tuple[TriggerEvent, ...]:
        """Drain currently available STM32 events independently of EEG reads.

        Nonblocking. Call regularly; a 16384-event queue reports overflow.
        Stop preserves queued events; a successful new start clears them.
        """
        with self._lock:
            self._ensure_open()
            if self._device_type != DeviceType.EEG32:
                raise _native.ConfigurationError(
                    "hardware trigger polling requires EEG-32"
                )
            return _trigger_events(json.loads(self._device.read_triggers_json()))

    def stop(self, *, timeout: float = 5.0) -> None:
        with self._lock:
            self._ensure_open()
            self._device.stop(_timeout(timeout))

    def read(self, samples: int | None = None, *, timeout: float = 2.0) -> SampleBatch:
        """Read received samples (not padded time positions). None returns one available batch.

        Fixed-size reads retain surplus samples for the next call. On timeout,
        PartialReadError.partial contains consumed samples and may be None.
        Sequence gaps remain visible in sample_indices; no zero filling is applied.
        """
        timeout = _timeout(timeout)
        if samples is not None and (
            type(samples) is not int or not 1 <= samples <= 1_000_000
        ):
            raise ValueError("samples must be None or an integer in [1, 1000000]")
        with self._lock:
            self._ensure_open()
            deadline = time.monotonic() + timeout
            parts: list[SampleBatch] = []
            count = 0
            while True:
                if self._pending:
                    batch = self._pending.popleft()
                else:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise PartialReadError(_combine(parts))
                    try:
                        batch = SampleBatch._from_wire(self._device.read(remaining))
                    except _native.DeviceTimeoutError as error:
                        raise PartialReadError(_combine(parts)) from error
                    except _native.OmniBCIError as error:
                        error.partial = _combine(parts)
                        raise
                if samples is None:
                    return batch
                take = min(samples - count, len(batch))
                parts.append(batch._slice(0, take))
                if take < len(batch):
                    self._pending.appendleft(batch._slice(take))
                count += take
                if count == samples:
                    combined = _combine(parts)
                    assert combined is not None
                    return combined

    def measure_impedance(
        self,
        *,
        mask: int | None = None,
        series_kohm: float | None = None,
        window_seconds: float = 4.0,
        timeout: float = 15.0,
    ) -> ImpedanceResult:
        """Measure 8-channel ESP32 or 32-channel STM32 impedance.

        Stop acquisition, suppress BIAS feedback, enable lead-off, collect the
        requested window, then disable lead-off and restore configuration.
        Acquisition stays stopped. The window defaults to 4 seconds and accepts
        1 to 60 seconds, rounded up to whole samples; timeout is independent.
        ESP32 SRB2 defaults to 4.40 kOhm series compensation; otherwise 9.98.
        The returned tuple has one entry per physical channel. On ESP32 this
        is the explicit host A9 path. Use scan_impedance_esp32() to select a
        firmware-owned scan automatically when available.
        """
        if self._device_type == DeviceType.EMG8:
            raise _native.ConfigurationError(
                "impedance measurement requires EEG-8 or EEG-32"
            )
        backend = stm32 if self._device_type == DeviceType.EEG32 else esp32
        return backend.measure(
            self,
            mask=mask,
            series_kohm=series_kohm,
            window_seconds=window_seconds,
            timeout=timeout,
        )

    def scan_impedance_esp32(
        self,
        *,
        mask: int | None = None,
        series_kohm: float | None = None,
        window_seconds: float = impedance.ESP32_SCAN_WINDOW_SECONDS,
        settle_samples: int = impedance.ESP32_SCAN_SETTLE_SAMPLES,
        open_threshold_kohm: float = impedance.ESP32_SCAN_OPEN_KOHM,
        timeout: float = 15.0,
        on_channel: Callable[[int, float | None, bool, bool], None] | None = None,
    ) -> ImpedanceScanResult:
        """Scan selected ESP32 channels and leave the board stopped.

        Verified 8CH V0.26.3 and compatible firmware use the board scanner
        with SRB1. EEG-8-V2 also supports SRB2. Older or unverified boards
        use one host A9 window per channel. Only the host path uses
        ``settle_samples`` and ``window_seconds``. The timeout applies to a
        firmware round (plus up to six seconds for EXIT) or each A9 window.

        ``on_channel(channel_1based, value_kohm_or_none, is_open, is_clipped)``
        runs in ascending order after firmware restoration or after each
        host window. A failed firmware scan never starts an A9 measurement.
        """
        if self._device_type == DeviceType.EMG8:
            raise _native.ConfigurationError("ESP32 impedance scan requires EEG-8")
        return esp32.scan(
            self,
            mask=mask,
            series_kohm=series_kohm,
            window_seconds=window_seconds,
            settle_samples=settle_samples,
            open_threshold_kohm=open_threshold_kohm,
            timeout=timeout,
            on_channel=on_channel,
        )

    def iter_batches(
        self, samples: int | None = None, *, timeout: float = 2.0
    ) -> Iterator[SampleBatch]:
        while True:
            yield self.read(samples, timeout=timeout)

    def close(self, *, timeout: float = 6.0) -> None:
        with self._lock:
            if self._closed:
                return
            self._device.close(_timeout(timeout))
            self._closed = True
            self._clear_pending()

    def __enter__(self) -> Board:
        self._ensure_open()
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        try:
            self.close()
        except Exception as close_error:
            if exc is None:
                raise
            note = f"OmniBCI cleanup also failed: {close_error}"
            exc.add_note(note)
        return False
