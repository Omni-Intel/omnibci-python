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
    FrontendConfig,
    Stm32Config,
    _device_type,
    _timeout,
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
    Esp32Capabilities,
    Esp32ImpedanceCapability,
    Esp32SessionStatus,
    FeatureInfo,
    ImpedanceResult,
    ImpedanceScanResult,
    RadioInspection,
    Snapshot,
    Stm32Capabilities,
    TargetInspection,
    TriggerEvent,
    TriggerTiming,
    UsbInspection,
)
from .montage import (
    ChannelInfo,
    MontageSpec,
    MontageSummary,
    ResolvedMontage,
    _selection_to_json,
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
    "Esp32Capabilities",
    "Esp32ImpedanceCapability",
    "Esp32SessionStatus",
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
    "FrontendConfig",
    "ImpedanceResult",
    "ImpedanceScanResult",
    "PartialReadError",
    "SampleBatch",
    "Snapshot",
    "Stm32Capabilities",
    "Stm32Config",
    "TriggerEvent",
    "TriggerTiming",
    "decode_band_imu_packets",
    "decode_band_imu_status",
    "decode_frames",
    "decode_triggers",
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
        device: str | DeviceInfo | DongleInfo | DongleBoardInfo,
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
        else:
            kind = requested or DeviceType.EEG8
        endpoint = (
            device.endpoint
            if isinstance(device, (DeviceInfo, DongleInfo, DongleBoardInfo))
            else device
        )
        if not isinstance(endpoint, str):
            raise TypeError(
                "device must be an endpoint string, DeviceInfo, DongleInfo, or DongleBoardInfo"
            )
        timeout = _timeout(timeout)
        native = _native.NativeDevice.connect(endpoint, timeout, kind)
        return cls(native, kind)

    list_dongles = staticmethod(inspection.list_dongles)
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
            value["config"] = (
                (
                    Stm32Config
                    if self._device_type == DeviceType.EEG32
                    else FrontendConfig
                )._from_wire(value["config"])
                if value["config"]
                else None
            )
            return Snapshot(**value)

    @property
    def info(self) -> DeviceMetadata | None:
        return self.snapshot.metadata

    @property
    def capabilities(self) -> Esp32Capabilities | Stm32Capabilities | None:
        with self._lock:
            self._ensure_open()
            value = json.loads(self._device.capabilities_json())
            if value is None:
                return None
            if self._device_type == DeviceType.EEG32:
                return Stm32Capabilities._from_wire(value)
            return Esp32Capabilities._from_wire(value)

    @property
    def session_status(self) -> Esp32SessionStatus | None:
        with self._lock:
            self._ensure_open()
            value = json.loads(self._device.status_json())
            if value is None:
                return None
            return Esp32SessionStatus._from_wire(value)

    def enable_triggers(self, enabled: bool = True) -> None:
        if not isinstance(enabled, bool):
            raise TypeError("enabled must be a bool")
        with self._lock:
            self._ensure_open()
            self._device.enable_triggers(enabled)

    def available_montages(self) -> tuple[MontageSummary, ...]:
        """Return compatible montages for this board, starting with Raw."""
        with self._lock:
            self._ensure_open()
            raw = json.loads(self._device.available_montages_json())
            return tuple(MontageSummary._from_wire(item) for item in raw)

    def set_montage(self, selection: str | MontageSpec) -> ResolvedMontage:
        """Select the active montage ('raw', 'auto', id, or MontageSpec)."""
        payload = _selection_to_json(selection)
        with self._lock:
            self._ensure_open()
            raw = json.loads(self._device.set_montage_json(payload))
            return ResolvedMontage._from_wire(raw)

    @property
    def montage(self) -> ResolvedMontage:
        """Active resolved montage for this board."""
        with self._lock:
            self._ensure_open()
            return ResolvedMontage._from_wire(json.loads(self._device.montage_json()))

    @property
    def channels(self) -> tuple[ChannelInfo, ...]:
        """Resolved channel metadata in physical sample-column order."""
        return self.montage.channels

    @property
    def channel_names(self) -> tuple[str, ...]:
        """Effective channel names in physical sample-column order."""
        return self.montage.channel_names

    @property
    def physical_channel_names(self) -> tuple[str, ...]:
        """Physical channel names (CH1..CHn) in sample-column order."""
        return self.montage.physical_channel_names

    def channel_index(self, name: str) -> int:
        """Look up the 0-based sample column index by electrode or physical name."""
        if not isinstance(name, str):
            raise TypeError("name must be str")
        with self._lock:
            self._ensure_open()
            return self._device.channel_index(name)

    def channel_index_by_physical(self, physical_channel: int) -> int:
        """Look up the 0-based sample column index by 1-based physical channel number."""
        if isinstance(physical_channel, bool) or not isinstance(physical_channel, int):
            raise TypeError("physical_channel must be int")
        with self._lock:
            self._ensure_open()
            return self._device.channel_index_by_physical(physical_channel)

    def indices_by_kind(self, kind: str) -> tuple[int, ...]:
        """Return all 0-based sample column indices matching ``kind``."""
        if not isinstance(kind, str):
            raise TypeError("kind must be str")
        with self._lock:
            self._ensure_open()
            return tuple(self._device.indices_by_kind(kind))

    def get_config(self) -> FrontendConfig | Stm32Config:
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
        self, config: FrontendConfig | Stm32Config, *, timeout: float = 12.0
    ) -> None:
        expected = (
            Stm32Config if self._device_type == DeviceType.EEG32 else FrontendConfig
        )
        if not isinstance(config, expected):
            raise TypeError(f"config must be {expected.__name__}")
        with self._lock:
            self._ensure_open()
            self._device.configure(json.dumps(config._wire()), _timeout(timeout))

    def start(self, *, timeout: float = 5.0) -> None:
        with self._lock:
            self._ensure_open()
            self._device.start(_timeout(timeout))
            self._clear_pending()

    def read_triggers(self) -> tuple[TriggerEvent, ...]:
        """Drain currently available hardware trigger events independently of EEG reads.

        Nonblocking. Call regularly; a 16384-event queue reports overflow.
        Stop preserves queued events; a successful new start clears them.
        """
        with self._lock:
            self._ensure_open()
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
