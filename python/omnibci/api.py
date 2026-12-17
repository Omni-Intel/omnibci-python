"""Public Board operations and backwards-compatible API imports."""

from __future__ import annotations

import json
import math
import threading
import time
from collections import deque
from dataclasses import replace
from typing import Callable, Iterator, Literal

from . import _native, discovery, impedance
from .config import (
    _IMPEDANCE_MODES,
    FrontendConfig,
    Stm32Config,
    _device_type,
    _timeout,
)
from .models import (
    ComponentFirmware,
    DeviceInfo,
    DeviceMetadata,
    DongleBoardInfo,
    DongleInfo,
    ImpedanceResult,
    ImpedanceScanResult,
    Snapshot,
    TriggerEvent,
    TriggerTiming,
)
from .samples import (
    _ARRAY_FIELDS,
    PartialReadError,
    SampleBatch,
    _combine,
    _trigger_events,
    decode_frames,
    decode_triggers,
)

__all__ = [
    "Board",
    "ComponentFirmware",
    "DeviceInfo",
    "DeviceMetadata",
    "DongleBoardInfo",
    "DongleInfo",
    "FrontendConfig",
    "ImpedanceResult",
    "ImpedanceScanResult",
    "PartialReadError",
    "SampleBatch",
    "Snapshot",
    "Stm32Config",
    "TriggerEvent",
    "TriggerTiming",
    "decode_frames",
    "decode_triggers",
]

# The GUI clears its impedance ring after this delivery outage.
_IMPEDANCE_DATA_TIMEOUT_S = 2.0
_LEAD_OFF_TIMEOUT_S = 3.0


class Board:
    """One device owner. Use connect() and a with block for explicit cleanup.

    Calls on one Board are serialized. Native hardware waits release the GIL.
    No Python callback runs in the device's ACK or receive thread.
    """

    def __init__(self, native_device, device_type="esp32"):
        self._device = native_device
        self._device_type = device_type
        self._pending: deque[SampleBatch] = deque()
        self._lock = threading.RLock()
        self._closed = False

    @classmethod
    def connect(
        cls,
        device: str | DeviceInfo | DongleInfo | DongleBoardInfo,
        *,
        timeout: float = 15.0,
        device_type: Literal["esp32", "stm32"] | None = None,
    ) -> Board:
        if isinstance(device, DeviceInfo):
            if device_type is not None and device_type != device.device_type:
                raise ValueError("device_type conflicts with discovered device")
            device_type = _device_type(device.device_type)
        elif isinstance(device, (DongleInfo, DongleBoardInfo)):
            if device_type is not None and device_type != "stm32":
                raise ValueError("device_type conflicts with discovered ESB dongle")
            device_type = "stm32"
        else:
            device_type = _device_type("esp32" if device_type is None else device_type)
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
        native = (
            _native.NativeDevice.connect(endpoint, timeout)
            if device_type == "esp32"
            else _native.NativeDevice.connect(endpoint, timeout, device_type)
        )
        return cls(native, device_type)

    discover_dongles = staticmethod(discovery.discover_dongles)
    discover = staticmethod(discovery.discover)

    @property
    def snapshot(self) -> Snapshot:
        with self._lock:
            value = json.loads(self._device.snapshot_json())
            value["metadata"] = (
                DeviceMetadata._from_wire(value["metadata"])
                if value["metadata"]
                else None
            )
            value["config"] = (
                (
                    Stm32Config if self._device_type == "stm32" else FrontendConfig
                )._from_wire(value["config"])
                if value["config"]
                else None
            )
            return Snapshot(**value)

    @property
    def info(self) -> DeviceMetadata | None:
        return self.snapshot.metadata

    def get_config(self) -> FrontendConfig | Stm32Config:
        """Return the SDK's last confirmed hardware configuration."""
        config = self.snapshot.config
        if config is None:
            raise _native.InvalidStateError("configuration has not been confirmed")
        return config

    def _ensure_open(self) -> None:
        if self._closed:
            raise _native.DisconnectedError("board is closed")

    def configure(
        self, config: FrontendConfig | Stm32Config, *, timeout: float = 3.0
    ) -> None:
        expected = Stm32Config if self._device_type == "stm32" else FrontendConfig
        if not isinstance(config, expected):
            raise TypeError(f"config must be {expected.__name__}")
        with self._lock:
            self._ensure_open()
            self._device.configure(json.dumps(config._wire()), _timeout(timeout))

    def start(self, *, timeout: float = 5.0) -> None:
        with self._lock:
            self._ensure_open()
            self._device.start(_timeout(timeout))
            self._pending.clear()

    def read_triggers(self) -> tuple[TriggerEvent, ...]:
        """Drain currently available STM32 events independently of EEG reads.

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
        measure = (
            self._measure_impedance_stm32
            if self._device_type == "stm32"
            else self._measure_impedance_esp32
        )
        return measure(
            mask=mask,
            series_kohm=series_kohm,
            window_seconds=window_seconds,
            timeout=timeout,
        )

    def _measure_impedance_esp32(
        self,
        *,
        mask: int | None = None,
        series_kohm: float | None = None,
        window_seconds: float = 4.0,
        timeout: float = 15.0,
    ) -> ImpedanceResult:
        """Measure ESP32 electrode impedance, then leave acquisition stopped.

        The whole transaction holds the Board lock: confirm the current
        configuration, stop streaming, disable BIAS feedback and enable 31.25 Hz
        lead-off on the selected enabled channels, read the requested sample window,
        stop, disable lead-off, and restore the original configuration. The
        board stays ready; call start() to resume EEG.

        ``window_seconds`` selects 1 to 60 seconds of sample positions
        (default 4), rounded up to a whole sample. It is not a settling delay.
        ``timeout`` is a separate collection deadline; allow enough time for
        the window and delivery overhead. Control timeouts remain separate.

        ``mask`` is an 8-bit channel mask, intersected with the enabled
        channels; it defaults to every enabled channel. ``series_kohm``
        defaults to 9.98 kOhm for SRB1 and 4.40 kOhm for SRB2. ``timeout``
        bounds collection of the window. If cleanup cannot confirm LOFF off
        or the restored configuration, the exception carries a note and the
        Board is closed.
        """
        if (
            isinstance(window_seconds, bool)
            or not isinstance(window_seconds, (int, float))
            or not math.isfinite(window_seconds)
            or not 1.0 <= window_seconds <= 60.0
        ):
            raise ValueError("window_seconds must be finite and within [1, 60] seconds")
        window_seconds = float(window_seconds)
        timeout = _timeout(timeout)
        with self._lock:
            original, mask, series_kohm = self._esp32_impedance_config(
                mask, series_kohm
            )
            self._stop_for_esp32_impedance(original)
            return self._measure_esp32_a9(
                original, mask, series_kohm, window_seconds, timeout
            )

    def _esp32_impedance_config(
        self, mask: int | None, series_kohm: float | None
    ) -> tuple[FrontendConfig, int, float]:
        if mask is not None and (type(mask) is not int or not 0 <= mask <= 0xFF):
            raise ValueError("mask must be an integer in [0, 255]")
        if series_kohm is not None and (
            isinstance(series_kohm, bool)
            or not isinstance(series_kohm, (int, float))
            or not math.isfinite(series_kohm)
            or not 0.0 <= series_kohm <= 1000.0
        ):
            raise ValueError("series_kohm must be finite and within [0, 1000]")

        self._ensure_open()
        if self._device_type != "esp32":
            raise _native.ConfigurationError(
                "ESP32 impedance scan requires an ESP32 board"
            )
        original = self.get_config()
        if not isinstance(original, FrontendConfig) or not original.verified:
            raise _native.InvalidStateError(
                "frontend configuration has not been confirmed"
            )
        if original.mode not in _IMPEDANCE_MODES:
            raise _native.ConfigurationError(
                "impedance requires both_bias, eeg or no_bias mode"
            )
        effective_mask = (
            original.enabled_mask if mask is None else mask
        ) & original.enabled_mask
        if effective_mask == 0:
            raise ValueError("mask must select at least one enabled channel")
        if series_kohm is None:
            series_kohm = (
                impedance.LEAD_OFF_SERIES_SRB2_KOHM
                if original.reference == "srb2"
                else impedance.LEAD_OFF_SERIES_SRB1_KOHM
            )
        else:
            series_kohm = float(series_kohm)
        return original, effective_mask, series_kohm

    def _stop_for_esp32_impedance(self, original: FrontendConfig) -> None:
        try:
            self._stop_before_impedance()
            self._pending.clear()
        except BaseException as primary:
            self._cleanup_impedance_esp32(original, primary, False)
            raise

    def _measure_esp32_a9(
        self,
        original: FrontendConfig,
        mask: int,
        series_kohm: float,
        window_seconds: float,
        timeout: float,
        *,
        settle_samples: int = 0,
    ) -> ImpedanceResult:
        """Run one host-controlled window after a confirmed stop."""
        measurement = replace(original, bias_mask=0)
        try:
            self.configure(measurement)
            if self.get_config() != measurement:
                raise _native.ConfigurationError(
                    "impedance measurement configuration readback does not match"
                )
            self._set_lead_off(mask)
            self.start()
            window = self._collect_impedance_window(
                timeout, window_seconds, settle_samples=settle_samples
            )
            self._stop_impedance_acquisition()
            self._discard_impedance_tail()
            self._set_lead_off(0)
            self.configure(original)
            if self.get_config() != original:
                raise _native.TransportError(
                    "restored frontend configuration readback does not match"
                )
        except BaseException as primary:
            self._cleanup_impedance_esp32(original, primary, True)
            raise
        values, clipped_mask = impedance.estimate_impedance_kohm(
            window.eeg_uv,
            window.raw_counts,
            window.sequence,
            window.valid,
            mask=mask,
            series_kohm=series_kohm,
            sample_rate_hz=window.sample_rate_hz,
        )
        return ImpedanceResult(
            mask=mask,
            series_kohm=series_kohm,
            values_kohm=values,
            clipped_mask=clipped_mask,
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
        if (
            isinstance(window_seconds, bool)
            or not isinstance(window_seconds, (int, float))
            or not math.isfinite(window_seconds)
            or not 1.0 <= window_seconds <= 60.0
        ):
            raise ValueError("window_seconds must be finite and within [1, 60] seconds")
        window_seconds = float(window_seconds)
        if type(settle_samples) is not int or settle_samples < 0:
            raise ValueError("settle_samples must be a non-negative integer")
        if (
            isinstance(open_threshold_kohm, bool)
            or not isinstance(open_threshold_kohm, (int, float))
            or not math.isfinite(open_threshold_kohm)
            or open_threshold_kohm <= 0.0
        ):
            raise ValueError("open_threshold_kohm must be finite and positive")
        open_threshold_kohm = float(open_threshold_kohm)
        timeout = _timeout(timeout)
        with self._lock:
            original, effective_mask, resolved_series = self._esp32_impedance_config(
                mask, series_kohm
            )
            self._stop_for_esp32_impedance(original)
            try:
                firmware = self._device.scan_impedance_esp32(
                    effective_mask, resolved_series, timeout
                )
            except BaseException as primary:
                # The SDK owns EXIT. Never issue A9 or rewrite BIAS on this path.
                try:
                    ready = self.snapshot.state == "ready"
                except BaseException as error:
                    primary.add_note(f"firmware scan state unavailable: {error}")
                    ready = False
                if not ready:
                    primary.add_note(
                        "firmware scan did not confirm a ready state; session closed"
                    )
                    try:
                        self.close()
                    except BaseException as error:
                        primary.add_note(f"close failed: {error}")
                    finally:
                        self._closed = True
                raise

            values: list[float | None] = [None] * 8
            raw_values: list[float | None] = [None] * 8
            open_mask = 0
            clipped_mask = 0

            channels = (ch for ch in range(8) if effective_mask & (1 << ch))
            for index, channel in enumerate(channels):
                bit = 1 << channel
                if firmware is None:
                    # The first stop also covered the read-only capability check.
                    if index:
                        self._stop_for_esp32_impedance(original)
                    result = self._measure_esp32_a9(
                        original,
                        bit,
                        resolved_series,
                        window_seconds,
                        timeout,
                        settle_samples=settle_samples,
                    )
                    raw_val = result.values_kohm[channel]
                    is_clipped = bool(result.clipped_mask & bit)
                    firmware_open = False
                else:
                    estimates, opened, clipped = firmware
                    raw_val = estimates[channel]
                    is_clipped = bool(clipped & bit)
                    firmware_open = bool(opened & bit)
                is_open = (
                    firmware_open
                    or is_clipped
                    or raw_val is None
                    or raw_val >= open_threshold_kohm
                )
                connected_val = None if is_open else raw_val
                raw_values[channel] = raw_val
                values[channel] = connected_val
                if is_clipped:
                    clipped_mask |= bit
                if is_open:
                    open_mask |= bit
                if on_channel is not None:
                    on_channel(channel + 1, connected_val, is_open, is_clipped)

            return ImpedanceScanResult(
                mask=effective_mask,
                series_kohm=resolved_series,
                values_kohm=tuple(values),
                raw_values_kohm=tuple(raw_values),
                open_mask=open_mask,
                clipped_mask=clipped_mask,
                open_threshold_kohm=open_threshold_kohm,
            )

    def _measure_impedance_stm32(
        self,
        *,
        mask: int | None = None,
        series_kohm: float | None = None,
        window_seconds: float = 4.0,
        timeout: float = 15.0,
    ) -> ImpedanceResult:
        """Measure STM32 electrode impedance, then leave acquisition stopped.

        The whole transaction holds the Board lock: confirm the current
        configuration, stop streaming, enable 31.25 Hz lead-off on the selected
        enabled channels with BIAS feedback off, read the requested sample window,
        stop, and restore the original configuration with LOFF disabled. The
        board stays ready; call start() to resume EEG.

        ``window_seconds`` selects 1 to 60 seconds of sample positions
        (default 4), rounded up to a whole sample. It is not a settling delay.
        ``timeout`` is a separate collection deadline; allow enough time for
        the window and delivery overhead. Control timeouts remain separate.

        ``mask`` is a 32-bit channel mask, intersected with the enabled
        channels; it defaults to every enabled channel. ``series_kohm``
        defaults to 9.98 kOhm. ``timeout`` bounds collection of the window.
        """
        if (
            isinstance(window_seconds, bool)
            or not isinstance(window_seconds, (int, float))
            or not math.isfinite(window_seconds)
            or not 1.0 <= window_seconds <= 60.0
        ):
            raise ValueError("window_seconds must be finite and within [1, 60] seconds")
        window_seconds = float(window_seconds)
        timeout = _timeout(timeout)
        if series_kohm is None:
            series_kohm = impedance.DEFAULT_SERIES_KOHM
        elif (
            isinstance(series_kohm, bool)
            or not isinstance(series_kohm, (int, float))
            or not 0.0 <= series_kohm <= 1000.0
        ):
            raise ValueError("series_kohm must be finite and within [0, 1000]")
        else:
            series_kohm = float(series_kohm)
        if mask is not None and (type(mask) is not int or not 0 <= mask <= 0xFFFFFFFF):
            raise ValueError("mask must be an integer in [0, 4294967295]")

        with self._lock:
            self._ensure_open()
            if self._device_type != "stm32":
                raise _native.ConfigurationError(
                    "impedance measurement requires an STM32 board"
                )
            original = self.get_config()
            if not isinstance(original, Stm32Config) or not original.verified:
                raise _native.InvalidStateError(
                    "STM32 configuration has not been confirmed"
                )
            if original.mode not in _IMPEDANCE_MODES:
                raise _native.ConfigurationError(
                    "impedance requires both_bias, eeg or no_bias mode"
                )
            effective_mask = (
                original.enabled_mask if mask is None else mask
            ) & original.enabled_mask
            if effective_mask == 0:
                raise ValueError("mask must select at least one enabled channel")
            measurement = replace(original, loff_mask=effective_mask, bias_mask=0)
            restore = replace(original, loff_mask=0)

            excitation_started = False
            try:
                self._stop_before_impedance()
                self._pending.clear()
                excitation_started = True
                self.configure(measurement)
                if self.get_config() != measurement:
                    raise _native.ConfigurationError(
                        "impedance measurement configuration readback does not match"
                    )
                self.start()
                window = self._collect_impedance_window(timeout, window_seconds)
                self._stop_impedance_acquisition()
            except BaseException as primary:
                self._cleanup_impedance(restore, primary, excitation_started)
                raise
            try:
                self._discard_impedance_tail()
                self.configure(restore)
                if self.get_config() != restore:
                    raise _native.TransportError(
                        "restored STM32 configuration readback does not match"
                    )
            except BaseException as primary:
                self._cleanup_impedance(restore, primary, True)
                raise
            values, clipped_mask = impedance.estimate_impedance_kohm(
                window.eeg_uv,
                window.raw_counts,
                window.sequence,
                window.valid,
                mask=effective_mask,
                series_kohm=series_kohm,
                sample_rate_hz=window.sample_rate_hz,
            )
            return ImpedanceResult(
                mask=effective_mask,
                series_kohm=series_kohm,
                values_kohm=values,
                clipped_mask=clipped_mask,
            )

    def _stop_before_impedance(self) -> None:
        state = self.snapshot.state
        if state not in ("ready", "streaming"):
            raise _native.InvalidStateError(
                "impedance measurement requires a ready or streaming board, "
                f"got {state}"
            )
        # The GUI confirms a stop before enabling LOFF even when idle.
        self._stop_impedance_acquisition()

    def _stop_impedance_acquisition(self) -> None:
        self.stop()
        state = self.snapshot.state
        if state != "ready":
            raise _native.InvalidStateError(
                f"STM32 stop was not confirmed (state {state})"
            )

    def _collect_impedance_window(
        self,
        timeout: float,
        window_seconds: float = 4.0,
        *,
        settle_samples: int = 0,
    ) -> SampleBatch:
        deadline = time.monotonic() + timeout
        parts: list[SampleBatch] = []
        slots = 0
        total_slots = 0
        first_index = 0
        while True:
            if parts:
                last_index = int(parts[-1].sample_indices[-1])
                if last_index - first_index + 1 >= total_slots:
                    break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise _native.DeviceTimeoutError(
                    "impedance window did not complete before timeout"
                )
            batch = self.read(None, timeout=remaining)
            if len(batch) == 0:
                continue
            if time.monotonic() - batch.received_at >= 2.0:
                parts.clear()
                continue
            if (
                parts
                and batch.received_at - parts[-1].received_at
                >= _IMPEDANCE_DATA_TIMEOUT_S
            ):
                parts.clear()
            if not parts:
                if batch.sample_rate_hz <= 0:
                    raise _native.TransportError(
                        "STM32 impedance window has an invalid sample rate"
                    )
                requested_slots = math.ceil(batch.sample_rate_hz * window_seconds)
                if settle_samples > 0:
                    total_slots = max(
                        requested_slots,
                        batch.sample_rate_hz * impedance.MIN_VALID_SAMPLES_PER_SECOND
                        + settle_samples,
                    )
                    slots = total_slots - settle_samples
                else:
                    total_slots = requested_slots
                    slots = requested_slots
                first_index = int(batch.sample_indices[0])
            parts.append(batch)
        combined = _combine(parts)
        assert combined is not None
        # Keep the requested duration in sample positions, preserving gaps.
        start = int(combined.sample_indices[-1]) - (slots - 1)
        keep = combined.sample_indices >= start
        return SampleBatch(
            *(getattr(combined, name)[keep] for name in _ARRAY_FIELDS),
            combined.generation,
            combined.sample_rate_hz,
            combined.received_at,
            combined.source_timestamp_us[keep],
            combined.source_timestamp_valid[keep],
        )

    def _discard_impedance_tail(self) -> None:
        """Drop queued measurement samples so a later read cannot return them."""
        self._pending.clear()
        try:
            # The native queue holds at most 128 batches after confirmed STOP.
            for _ in range(129):
                self.read(None, timeout=0.001)
        except _native.DeviceTimeoutError:
            return
        raise _native.TransportError("impedance sample queue did not drain after stop")

    def _cleanup_impedance(
        self,
        restore: Stm32Config,
        primary: BaseException,
        excitation_started: bool,
    ) -> None:
        problems: list[str] = []
        restore_confirmed = False
        state = None
        try:
            state = self.snapshot.state
        except BaseException as error:
            problems.append(f"state check failed: {error}")
        if state in ("streaming", "starting", "stopping"):
            try:
                self._stop_impedance_acquisition()
                state = self.snapshot.state
            except BaseException as error:
                problems.append(f"stop failed: {error}")
        if excitation_started and state == "ready":
            try:
                self._discard_impedance_tail()
            except BaseException as error:
                problems.append(f"stale sample drain failed: {error}")
            try:
                self.configure(restore)
                if self.get_config() != restore:
                    problems.append("restored configuration readback does not match")
                else:
                    restore_confirmed = True
            except BaseException as error:
                problems.append(f"restore failed: {error}")
        elif excitation_started:
            if state == "faulted":
                # The SDK delivers queued samples before its fault. Discard
                # them, then accept the fault as the primary error.
                try:
                    self._discard_impedance_tail()
                except BaseException:
                    pass
            problems.append(
                f"device did not reach a confirmed ready state (state {state})"
            )
        self._pending.clear()
        if problems and excitation_started and not restore_confirmed:
            # Match GUI recovery: isolate uncertain hardware and ask the native
            # owner for best-effort LOFF shutdown, without claiming restoration.
            try:
                self.close()
            except BaseException as error:
                problems.append(f"close failed: {error}")
            finally:
                self._closed = True
        if problems:
            detail = "; ".join(problems)
            if excitation_started and not restore_confirmed:
                note = (
                    "impedance cleanup did not confirm LOFF disabled; "
                    f"electrode excitation may remain enabled: {detail}"
                )
            else:
                note = f"impedance cleanup did not complete: {detail}"
            primary.add_note(note)

    def _set_lead_off(self, mask: int) -> None:
        # The native call waits for a fresh 0xA9 readback matching the mask and
        # the confirmed reference, mode and enabled channels.
        self._device.set_lead_off(mask, _LEAD_OFF_TIMEOUT_S)

    def _cleanup_impedance_esp32(
        self,
        original: FrontendConfig,
        primary: BaseException,
        excitation_started: bool,
    ) -> None:
        problems: list[str] = []
        restore_confirmed = False
        loff_disabled = not excitation_started
        state = None
        try:
            state = self.snapshot.state
        except BaseException as error:
            problems.append(f"state check failed: {error}")
        if state in ("streaming", "starting", "stopping"):
            try:
                self._stop_impedance_acquisition()
                state = self.snapshot.state
            except BaseException as error:
                problems.append(f"stop failed: {error}")
        if excitation_started and state == "ready":
            try:
                self._discard_impedance_tail()
            except BaseException as error:
                problems.append(f"stale sample drain failed: {error}")
            try:
                self._set_lead_off(0)
                loff_disabled = True
            except BaseException as error:
                problems.append(f"LOFF disable failed: {error}")
            try:
                self.configure(original)
                if self.get_config() != original:
                    problems.append("restored configuration readback does not match")
                else:
                    restore_confirmed = True
            except BaseException as error:
                problems.append(f"restore failed: {error}")
        elif excitation_started:
            if state == "faulted":
                # The SDK delivers queued samples before its fault. Discard
                # them, then accept the fault as the primary error.
                try:
                    self._discard_impedance_tail()
                except BaseException:
                    pass
            problems.append(
                f"device did not reach a confirmed ready state (state {state})"
            )
        self._pending.clear()
        if (
            problems
            and excitation_started
            and (not restore_confirmed or not loff_disabled)
        ):
            # Match GUI recovery: isolate uncertain hardware and ask the native
            # owner for best-effort LOFF shutdown, without claiming restoration.
            try:
                self.close()
            except BaseException as error:
                problems.append(f"close failed: {error}")
            finally:
                self._closed = True
        if problems:
            detail = "; ".join(problems)
            if excitation_started and not loff_disabled:
                note = (
                    "impedance cleanup did not confirm LOFF disabled; "
                    f"electrode excitation may remain enabled: {detail}"
                )
            elif excitation_started and not restore_confirmed:
                note = (
                    "impedance cleanup disabled LOFF but did not confirm the "
                    f"original configuration; the session was closed: {detail}"
                )
            else:
                note = f"impedance cleanup did not complete: {detail}"
            primary.add_note(note)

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
            self._pending.clear()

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
