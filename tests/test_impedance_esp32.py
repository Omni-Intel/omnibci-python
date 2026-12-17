import json
from collections import deque
from dataclasses import replace

import numpy as np
import omnibci as o
import pytest
from omnibci import impedance

RATE = 250
WINDOW = RATE * 4
TOTAL_KOHM = 22.5 + impedance.DEFAULT_SERIES_KOHM
DEFAULT_CONFIG = o.FrontendConfig(
    mode="eeg",
    enabled_mask=0xFF,
    bias_mask=0xFF,
    gains=(24,) * 8,
)


def carrier(total_kohm=TOTAL_KOHM, positions=None, *, dc=100.0):
    positions = np.arange(WINDOW) if positions is None else np.asarray(positions)
    phase = 2.0 * np.pi * impedance.LEAD_OFF_FREQUENCY_HZ * positions / RATE
    return (dc + total_kohm * 24.0 / np.pi * np.sin(phase)).astype(np.float32)


def all_channels(values):
    return np.repeat(np.asarray(values, np.float32)[:, None], 8, axis=1)


def fit_window(
    values,
    *,
    counts=None,
    sequence=None,
    valid=None,
    mask=0xFF,
    series_kohm=impedance.DEFAULT_SERIES_KOHM,
):
    values = np.asarray(values, np.float32)
    if values.ndim == 1:
        values = all_channels(values)
    n = len(values)
    return impedance.estimate_impedance_kohm(
        values,
        np.zeros((n, 8), np.int32) if counts is None else counts,
        np.arange(n, dtype=np.uint32) if sequence is None else sequence,
        np.ones(n, bool) if valid is None else valid,
        mask=mask,
        series_kohm=series_kohm,
        sample_rate_hz=RATE,
    )


def wire(values, *, counts=None, sequence=None, valid=None, indices=None):
    values = np.asarray(values, np.float32)
    n, channels = values.shape
    assert channels == 8
    counts = np.zeros((n, 8), np.int32) if counts is None else counts
    sequence = np.arange(n, dtype=np.uint32) if sequence is None else sequence
    valid = np.ones(n, bool) if valid is None else valid
    indices = np.arange(n, dtype=np.uint64) if indices is None else indices
    return dict(
        eeg_uv=np.ascontiguousarray(values, "<f4").tobytes(),
        raw_counts=np.ascontiguousarray(counts, "<i4").tobytes(),
        sequence=np.ascontiguousarray(sequence, "<u4").tobytes(),
        valid=np.ascontiguousarray(valid, bool).tobytes(),
        sample_indices=np.ascontiguousarray(indices, "<u8").tobytes(),
        status=np.zeros((n, 3), np.uint8).tobytes(),
        mode=np.ones(n, np.uint8).tobytes(),
        generation=1,
        sample_rate_hz=RATE,
        received_age_s=0.0,
    )


def split_batches(values, size=RATE):
    return [
        wire(
            values[start : start + size],
            sequence=np.arange(start, min(start + size, len(values))),
            indices=np.arange(start, min(start + size, len(values))),
        )
        for start in range(0, len(values), size)
    ]


class FakeDevice:
    def __init__(
        self,
        *,
        state="streaming",
        config=DEFAULT_CONFIG,
        batches=(),
        start_failures=(),
        stop_failures=(),
        configure_failures=(),
        lead_off_failures=(),
        read_error=None,
    ):
        self.state = state
        self.config = None if config is None else dict(config._wire(), verified=True)
        self.batches = deque(batches)
        self.start_failures = deque(start_failures)
        self.stop_failures = deque(stop_failures)
        self.configure_failures = deque(configure_failures)
        self.lead_off_failures = deque(lead_off_failures)
        self.read_error = read_error
        self.lead_off = 0
        self.generation = 0
        self.calls = []

    @staticmethod
    def _failure(failures):
        return failures.popleft() if failures else None

    def configure(self, config, timeout):
        parsed = json.loads(config)
        self.calls.append(("configure", parsed))
        failure = self._failure(self.configure_failures)
        if failure is not None:
            raise failure
        if self.lead_off:
            raise o.ConfigurationError("cannot configure with LOFF active")
        self.config = dict(parsed, verified=True)

    def set_lead_off(self, mask, timeout):
        self.calls.append(("set_lead_off", mask))
        failure = self._failure(self.lead_off_failures)
        if failure is not None:
            raise failure
        if self.state != "ready":
            raise o.InvalidStateError("lead-off requires a ready board")
        if not mask:
            # SDK set_lead_off(0) clears the isolated impedance queue on success.
            self.batches.clear()
        self.lead_off = mask

    def scan_impedance_esp32(self, mask, series_kohm, timeout):
        self.calls.append(("board_scan", (mask, series_kohm, timeout)))
        return None  # Unverified firmware selects the existing host A9 sequence.

    def start(self, timeout):
        self.calls.append(("start", None))
        failure = self._failure(self.start_failures)
        if failure is not None:
            raise failure
        self.state = "streaming"
        self.generation += 1

    def stop(self, timeout):
        self.calls.append(("stop", None))
        failure = self._failure(self.stop_failures)
        if failure is not None:
            self.state = "faulted"
            raise failure
        self.state = "ready"

    def read(self, timeout):
        self.calls.append(("read", timeout))
        if self.read_error is not None:
            raise self.read_error
        if self.batches:
            return self.batches.popleft()
        raise o.DeviceTimeoutError("no samples")

    def close(self, timeout):
        self.calls.append(("close", None))

    def snapshot_json(self):
        return json.dumps(
            dict(
                state=self.state,
                metadata=dict(firmware="1", hardware="ESP32", protocol="1"),
                config=self.config,
                generation=self.generation,
                samples=0,
                missing_samples=0,
                crc_errors=0,
                ble={},
                error=None,
            )
        )


def control_calls(fake):
    return [name for name, _ in fake.calls]


def configure_calls(fake):
    return [value for name, value in fake.calls if name == "configure"]


def lead_off_calls(fake):
    return [value for name, value in fake.calls if name == "set_lead_off"]


def test_fit_recovers_compensated_impedance_and_ignores_dc_offset():
    values = carrier(dc=135.0)
    result, clipped = fit_window(values)
    assert clipped == 0
    assert result[0] == pytest.approx(22.5, abs=1e-3)
    assert all(value == pytest.approx(22.5, abs=1e-3) for value in result)


def test_fit_uses_sequence_phase_across_gaps_and_wrap():
    positions = np.arange(1500)
    positions = positions[positions % 13 != 0]
    sequence = ((positions + 0xFFFFF000) % 2**32).astype(np.uint32)
    values = all_channels(carrier(positions=positions))
    result, _ = fit_window(values, sequence=sequence)
    assert result[0] == pytest.approx(22.5, abs=1e-3)


def test_fit_requires_one_second_of_finite_valid_samples():
    values = all_channels(carrier())
    valid = np.zeros(WINDOW, bool)
    valid[: RATE - 1] = True
    result, _ = fit_window(values, valid=valid)
    assert result[0] is None
    valid[RATE - 1] = True
    result, _ = fit_window(values, valid=valid)
    assert result[0] == pytest.approx(22.5, abs=1e-3)
    values[0, 0] = np.nan
    result, _ = fit_window(values, valid=valid)
    assert result[0] is None


def test_constant_window_is_rejected_while_weak_carrier_clamps_to_zero():
    result, _ = fit_window(np.full(WINDOW, 42.0))
    assert all(value is None for value in result)
    result, _ = fit_window(carrier(total_kohm=2.0))
    assert result[0] == 0.0


def test_full_scale_codes_reject_only_selected_valid_channels():
    values = all_channels(carrier())
    counts = np.zeros((WINDOW, 8), np.int32)
    counts[10, 3] = impedance.FULL_SCALE_MAX
    counts[20, 5] = impedance.FULL_SCALE_MIN
    counts[30, 7] = impedance.FULL_SCALE_MAX
    counts[40, 1] = impedance.FULL_SCALE_MAX - 1
    counts[41, 2] = impedance.FULL_SCALE_MIN + 1
    valid = np.ones(WINDOW, bool)
    valid[30] = False
    result, clipped = fit_window(values, counts=counts, valid=valid)
    assert clipped == (1 << 3) | (1 << 5)
    assert result[3] is None
    assert result[5] is None
    assert result[7] == pytest.approx(22.5, abs=1e-3)
    assert result[1] is not None
    assert result[2] is not None


def test_mask_limits_values_and_clipped_mask():
    values = all_channels(carrier())
    counts = np.zeros((WINDOW, 8), np.int32)
    counts[0, 0] = impedance.FULL_SCALE_MAX
    counts[0, 1] = impedance.FULL_SCALE_MAX
    result, clipped = fit_window(values, counts=counts, mask=0b101)
    assert clipped == 0b001
    assert result[0] is None
    assert result[2] == pytest.approx(22.5, abs=1e-3)
    assert all(value is None for index, value in enumerate(result) if index != 2)


def test_invalid_fit_arguments_are_rejected():
    values = all_channels(carrier())
    for kwargs in (
        dict(mask=-1),
        dict(mask=256),
        dict(mask=True),
        dict(series_kohm=-1),
        dict(series_kohm=float("nan")),
        dict(series_kohm=1001),
    ):
        with pytest.raises(ValueError):
            fit_window(values, **kwargs)
    with pytest.raises(ValueError):
        impedance.estimate_impedance_kohm(
            values,
            np.zeros_like(values, np.int32),
            np.arange(WINDOW, dtype=np.uint32),
            np.ones(WINDOW, bool),
            mask=1,
            sample_rate_hz=0,
        )
    with pytest.raises(ValueError, match="8- or 32-channel"):
        impedance.estimate_impedance_kohm(
            np.zeros((WINDOW, 16), np.float32),
            np.zeros((WINDOW, 16), np.int32),
            np.arange(WINDOW, dtype=np.uint32),
            np.ones(WINDOW, bool),
            mask=1,
            sample_rate_hz=RATE,
        )


def test_measure_impedance_stops_measures_restores_and_discards_tail():
    values = all_channels(carrier(positions=np.arange(1250)))
    fake = FakeDevice(state="streaming", batches=split_batches(values))
    board = o.Board(fake)

    result = board.measure_impedance(timeout=2.0)

    assert isinstance(result, o.ImpedanceResult)
    assert result.mask == 0xFF
    assert result.series_kohm == pytest.approx(9.98)
    assert result.clipped_mask == 0
    assert len(result.values_kohm) == 8
    assert result.values_kohm[0] == pytest.approx(22.5, abs=1e-3)
    calls = control_calls(fake)
    assert calls[0] == "stop"
    assert calls.count("stop") == 2
    assert calls.count("start") == 1
    assert "board_scan" not in calls
    configured = configure_calls(fake)
    assert configured[0]["bias_mask"] == 0
    assert configured[0]["enabled_mask"] == 0xFF
    assert configured[0]["gains"] == [24] * 8
    assert configured[1]["bias_mask"] == 0xFF
    assert lead_off_calls(fake) == [0xFF, 0]
    last_configure = max(
        index for index, (name, _) in enumerate(fake.calls) if name == "configure"
    )
    assert fake.calls.index(("set_lead_off", 0)) < last_configure
    assert "start" not in [name for name, _ in fake.calls[last_configure + 1 :]]
    last_stop = max(
        index for index, (name, _) in enumerate(fake.calls) if name == "stop"
    )
    assert "read" not in [name for name, _ in fake.calls[last_stop + 1 :]]
    original = replace(DEFAULT_CONFIG, verified=True)
    assert board.get_config() == original
    assert fake.lead_off == 0
    assert fake.state == "ready"
    assert not board._pending
    with pytest.raises(o.DeviceTimeoutError):
        board.read(timeout=0.01)


def test_measure_impedance_defaults_to_enabled_channels():
    values = all_channels(carrier())
    config = o.FrontendConfig(
        mode="both_bias",
        enabled_mask=0b101,
        bias_mask=0b101,
        gains=(24,) * 8,
    )
    fake = FakeDevice(state="ready", config=config, batches=split_batches(values))
    board = o.Board(fake)

    result = board.measure_impedance(mask=0xFF, timeout=2.0)

    assert result.mask == 0b101
    assert result.values_kohm[0] is not None
    assert result.values_kohm[1] is None
    assert result.values_kohm[2] is not None
    assert configure_calls(fake)[0]["bias_mask"] == 0
    assert lead_off_calls(fake) == [0b101, 0]

    with pytest.raises(ValueError, match="at least one enabled channel"):
        o.Board(FakeDevice(state="ready", config=config)).measure_impedance(mask=0b010)


@pytest.mark.parametrize(
    ("reference", "series_kohm"),
    [("srb1", 9.98), ("srb2", 4.40)],
)
def test_measure_impedance_default_series_tracks_reference(reference, series_kohm):
    config = replace(DEFAULT_CONFIG, reference=reference)
    fake = FakeDevice(
        state="ready",
        config=config,
        batches=split_batches(all_channels(carrier(total_kohm=22.5 + series_kohm))),
    )
    board = o.Board(fake)

    result = board.measure_impedance(mask=1)

    assert result.series_kohm == pytest.approx(series_kohm)
    assert result.mask == 1
    assert result.values_kohm[0] == pytest.approx(22.5, abs=1e-3)
    assert lead_off_calls(fake) == [1, 0]
    assert configure_calls(fake)[-1]["reference"] == int(reference == "srb2")


def test_measure_impedance_explicit_series_overrides_reference():
    config = replace(DEFAULT_CONFIG, reference="srb2")
    fake = FakeDevice(
        state="ready",
        config=config,
        batches=split_batches(all_channels(carrier(total_kohm=25.5))),
    )
    result = o.Board(fake).measure_impedance(mask=1, series_kohm=3.0)
    assert result.series_kohm == 3.0
    assert result.values_kohm[0] == pytest.approx(22.5, abs=1e-3)


def test_measure_impedance_rejects_bad_arguments_and_modes():
    board = o.Board(FakeDevice(state="ready"))
    for kwargs in (
        dict(mask=False),
        dict(mask=-1),
        dict(mask=256),
        dict(mask=0),
        dict(series_kohm=True),
        dict(series_kohm=-1),
        dict(series_kohm=float("inf")),
        dict(series_kohm=1001),
        dict(timeout=0),
    ):
        with pytest.raises(ValueError):
            board.measure_impedance(**kwargs)
    shorted = o.FrontendConfig(
        mode="shorted", enabled_mask=1, bias_mask=0, gains=(24,) * 8
    )
    with pytest.raises(o.ConfigurationError):
        o.Board(FakeDevice(state="ready", config=shorted)).measure_impedance()
    with pytest.raises(o.InvalidStateError):
        o.Board(FakeDevice(state="ready", config=None)).measure_impedance()


def test_measure_impedance_rejects_unconfirmed_configuration():
    fake = FakeDevice(state="ready")
    snapshot = json.loads(fake.snapshot_json())
    snapshot["config"]["verified"] = False
    fake.snapshot_json = lambda: json.dumps(snapshot)
    with pytest.raises(o.InvalidStateError):
        o.Board(fake).measure_impedance()


def test_configure_failure_still_restores_loff_off_without_hiding_primary():
    fake = FakeDevice(
        state="ready",
        configure_failures=[o.ConfigurationError("measurement rejected")],
    )
    board = o.Board(fake)
    with pytest.raises(o.ConfigurationError, match="measurement rejected") as error:
        board.measure_impedance(timeout=1.0)
    assert not getattr(error.value, "__notes__", [])
    assert lead_off_calls(fake) == [0]
    assert fake.lead_off == 0
    assert board.get_config() == replace(DEFAULT_CONFIG, verified=True)
    assert fake.state == "ready"


def test_configure_and_restore_failure_reports_unconfirmed_restore():
    fake = FakeDevice(
        state="ready",
        configure_failures=[
            o.ConfigurationError("measurement rejected"),
            o.ConfigurationError("restore rejected"),
        ],
    )
    board = o.Board(fake)
    with pytest.raises(o.ConfigurationError, match="measurement rejected") as error:
        board.measure_impedance(timeout=1.0)
    note = " ".join(error.value.__notes__)
    assert "LOFF" in note
    assert "original configuration" in note
    assert board._closed


def test_start_failure_restores_loff_off():
    values = all_channels(carrier())
    fake = FakeDevice(
        state="ready",
        batches=split_batches(values),
        start_failures=[o.DeviceTimeoutError("start timeout")],
    )
    board = o.Board(fake)
    with pytest.raises(o.DeviceTimeoutError, match="start timeout"):
        board.measure_impedance(timeout=1.0)
    assert lead_off_calls(fake)[-1] == 0
    assert fake.lead_off == 0
    assert board.get_config() == replace(DEFAULT_CONFIG, verified=True)
    assert "start" in control_calls(fake)


def test_lead_off_enable_failure_stops_and_restores():
    fake = FakeDevice(
        state="ready",
        lead_off_failures=[o.TransportError("enable failed")],
    )
    board = o.Board(fake)
    with pytest.raises(o.TransportError, match="enable failed"):
        board.measure_impedance(timeout=1.0)
    assert lead_off_calls(fake) == [0xFF, 0]
    assert board.get_config() == replace(DEFAULT_CONFIG, verified=True)
    assert fake.state == "ready"


def test_lead_off_disable_failure_reports_unconfirmed_loff_and_closes():
    values = all_channels(carrier())
    fake = FakeDevice(
        state="ready",
        batches=split_batches(values),
        lead_off_failures=[
            None,
            o.TransportError("disable failed"),
            o.TransportError("disable failed again"),
        ],
    )
    board = o.Board(fake)
    with pytest.raises(o.TransportError, match="disable failed") as error:
        board.measure_impedance(timeout=1.0)
    note = " ".join(error.value.__notes__)
    assert "LOFF" in note
    assert "may remain enabled" in note
    assert board._closed


def test_stop_before_measurement_failure_does_not_touch_loff():
    fake = FakeDevice(
        state="ready",
        stop_failures=[o.TransportError("stop failed")],
    )
    board = o.Board(fake)
    with pytest.raises(o.TransportError, match="stop failed") as error:
        board.measure_impedance(timeout=1.0)
    assert not lead_off_calls(fake)
    assert not configure_calls(fake)
    assert not getattr(error.value, "__notes__", [])
    assert not board._closed


def test_read_failure_stops_and_restores():
    values = all_channels(carrier())
    fake = FakeDevice(
        state="ready",
        batches=split_batches(values),
        read_error=o.DeviceTimeoutError("read timeout"),
    )
    board = o.Board(fake)
    with pytest.raises(o.DeviceTimeoutError, match="timed out"):
        board.measure_impedance(timeout=1.0)
    assert control_calls(fake).count("stop") == 2
    assert lead_off_calls(fake)[-1] == 0
    assert board.get_config() == replace(DEFAULT_CONFIG, verified=True)
    assert fake.state == "ready"


def test_measurement_stop_failure_reports_unconfirmed_loff():
    values = all_channels(carrier())
    fake = FakeDevice(
        state="ready",
        batches=split_batches(values),
        stop_failures=[None, o.TransportError("stop failed")],
    )
    board = o.Board(fake)
    with pytest.raises(o.TransportError, match="stop failed") as error:
        board.measure_impedance(timeout=1.0)
    note = " ".join(error.value.__notes__)
    assert "LOFF" in note
    assert "may remain enabled" in note
    assert fake.state == "faulted"
    assert board._closed


def test_restore_failure_reports_primary_error_and_closes_session():
    values = all_channels(carrier())
    fake = FakeDevice(
        state="ready",
        batches=split_batches(values),
        configure_failures=[
            None,
            o.ConfigurationError("restore rejected"),
            o.ConfigurationError("restore rejected again"),
        ],
    )
    board = o.Board(fake)
    with pytest.raises(o.ConfigurationError, match="restore rejected") as error:
        board.measure_impedance(timeout=1.0)
    note = " ".join(error.value.__notes__)
    assert "LOFF" in note
    assert "original configuration" in note
    assert fake.state == "ready"
    assert fake.lead_off == 0
    assert fake.config["bias_mask"] == 0
    last_configure = max(
        index for index, (name, _) in enumerate(fake.calls) if name == "configure"
    )
    assert "start" not in [name for name, _ in fake.calls[last_configure + 1 :]]
    assert board._closed


def test_keyboard_interrupt_still_stops_and_restores():
    fake = FakeDevice(
        state="ready",
        read_error=KeyboardInterrupt("interrupted"),
    )
    board = o.Board(fake)
    with pytest.raises(KeyboardInterrupt, match="interrupted"):
        board.measure_impedance(timeout=1.0)
    assert control_calls(fake).count("stop") == 2
    assert lead_off_calls(fake)[-1] == 0
    assert board.get_config() == replace(DEFAULT_CONFIG, verified=True)
    assert fake.state == "ready"


def test_stop_not_confirmed_after_read_is_reported():
    values = all_channels(carrier())
    fake = FakeDevice(state="ready", batches=split_batches(values))
    stops = 0

    def stop_without_ready(timeout):
        nonlocal stops
        stops += 1
        fake.calls.append(("stop", None))
        fake.state = "streaming" if stops >= 2 else "ready"

    fake.stop = stop_without_ready
    board = o.Board(fake)
    with pytest.raises(o.InvalidStateError, match="not confirmed") as error:
        board.measure_impedance(timeout=1.0)
    note = " ".join(error.value.__notes__)
    assert "LOFF" in note
    assert "may remain enabled" in note
    assert board._closed


def test_scan_impedance_esp32_steps_single_channels_and_classifies_open():
    # Three selected channels:
    # CH1: connected 12.5 kOhm with startup transient in first 64 samples
    # CH2: open 470.0 kOhm (>= 300 kOhm threshold)
    # CH3: full-scale clipped open
    n_scan = int(RATE * impedance.ESP32_SCAN_WINDOW_SECONDS)
    positions = np.arange(n_scan)

    ch1_values = all_channels(carrier(12.5 + impedance.DEFAULT_SERIES_KOHM, positions))
    ch1_values[: impedance.ESP32_SCAN_SETTLE_SAMPLES, 0] = 50_000.0
    ch1_batch = wire(ch1_values, sequence=positions, indices=positions)

    ch2_values = all_channels(carrier(470.0 + impedance.DEFAULT_SERIES_KOHM, positions))
    ch2_batch = wire(ch2_values, sequence=positions, indices=positions)

    ch3_values = all_channels(carrier(20.0 + impedance.DEFAULT_SERIES_KOHM, positions))
    ch3_counts = np.zeros((n_scan, 8), np.int32)
    ch3_counts[impedance.ESP32_SCAN_SETTLE_SAMPLES + 5, 2] = impedance.FULL_SCALE_MAX
    ch3_batch = wire(
        ch3_values, counts=ch3_counts, sequence=positions, indices=positions
    )

    batches_by_mask = {0x01: ch1_batch, 0x02: ch2_batch, 0x04: ch3_batch}
    fake = FakeDevice(state="ready")
    orig_start = fake.start

    def start_with_channel_batch(timeout):
        orig_start(timeout)
        if fake.lead_off in batches_by_mask:
            fake.batches.append(batches_by_mask[fake.lead_off])

    fake.start = start_with_channel_batch
    board = o.Board(fake)
    observed = []

    result = board.scan_impedance_esp32(
        mask=0b0000_0111,
        on_channel=lambda ch, val, is_open, is_clipped: observed.append(
            (ch, val, is_open, is_clipped)
        ),
    )

    assert isinstance(result, o.ImpedanceScanResult)
    assert result.mask == 0b0000_0111
    assert result.series_kohm == pytest.approx(impedance.DEFAULT_SERIES_KOHM)
    assert result.values_kohm[0] == pytest.approx(12.5, abs=1e-2)
    assert result.values_kohm[1] is None
    assert result.values_kohm[2] is None
    assert result.raw_values_kohm[1] == pytest.approx(470.0, abs=1e-1)
    assert result.raw_values_kohm[2] is None
    assert result.open_mask == 0b0000_0110
    assert result.clipped_mask == 0b0000_0100
    assert all(result.values_kohm[ch] is None for ch in range(3, 8))

    # Every 0xA9 write must be a single-channel mask followed by 0x00 while stopped.
    assert control_calls(fake).count("board_scan") == 1
    assert control_calls(fake).count("stop") == 6
    assert lead_off_calls(fake) == [0x01, 0x00, 0x02, 0x00, 0x04, 0x00]
    assert len(observed) == 3
    assert observed[0][0] == 1 and observed[0][2] is False and observed[0][3] is False
    assert observed[1] == (2, None, True, False)
    assert observed[2] == (3, None, True, True)
    assert board.get_config() == replace(DEFAULT_CONFIG, verified=True)
    assert fake.state == "ready"


def test_scan_impedance_esp32_rejects_stm32_and_invalid_options():
    fake = FakeDevice(state="ready")
    stm32_board = o.Board(fake, device_type="stm32")
    with pytest.raises(o.ConfigurationError, match="ESP32"):
        stm32_board.scan_impedance_esp32()

    esp32_board = o.Board(fake)
    with pytest.raises(ValueError, match="settle_samples"):
        esp32_board.scan_impedance_esp32(settle_samples=-1)
    with pytest.raises(ValueError, match="open_threshold_kohm"):
        esp32_board.scan_impedance_esp32(open_threshold_kohm=0.0)


def test_scan_impedance_esp32_cleans_up_on_mid_scan_failure():
    n_scan = int(RATE * impedance.ESP32_SCAN_WINDOW_SECONDS)
    positions = np.arange(n_scan)
    ch1_values = all_channels(carrier(10.0 + impedance.DEFAULT_SERIES_KOHM, positions))
    ch1_batch = wire(ch1_values, sequence=positions, indices=positions)

    # CH1 succeeds, CH2 fails during read (no second batch -> DeviceTimeoutError).
    fake = FakeDevice(state="ready", batches=[ch1_batch])
    board = o.Board(fake)
    with pytest.raises(o.DeviceTimeoutError):
        board.scan_impedance_esp32(mask=0b0000_0011, timeout=0.05)

    assert lead_off_calls(fake) == [0x01, 0x00, 0x02, 0x00]
    assert board.get_config() == replace(DEFAULT_CONFIG, verified=True)
    assert fake.state == "ready"


def test_firmware_scan_respects_enabled_subset_threshold_and_callbacks():
    config = replace(
        DEFAULT_CONFIG, enabled_mask=0x7F, bias_mask=0x35, mode="both_bias"
    )
    fake = FakeDevice(state="streaming", config=config)
    board = o.Board(fake)
    observed = []

    def firmware(mask, series_kohm, timeout):
        assert fake.state == "ready"
        fake.calls.append(("board_scan", (mask, series_kohm, timeout)))
        return ([12.5, 9.0, 300.0, None, None, 6.0, None, 2.0], 0x08, 0x10)

    fake.scan_impedance_esp32 = firmware
    result = board.scan_impedance_esp32(
        mask=0xDD,
        series_kohm=1.25,
        timeout=7.5,
        window_seconds=1,
        on_channel=lambda *args: observed.append(args),
    )
    assert fake.calls == [("stop", None), ("board_scan", (0x5D, 1.25, 7.5))]
    assert board.get_config() == replace(config, verified=True)
    assert result.mask == 0x5D
    assert result.values_kohm == (12.5,) + (None,) * 7
    assert result.raw_values_kohm == (12.5, None, 300.0, None, None, None, None, None)
    assert result.open_mask == 0x5C
    assert result.clipped_mask == 0x10
    assert observed == [
        (1, 12.5, False, False),
        (3, None, True, False),
        (4, None, True, False),
        (5, None, True, True),
        (7, None, True, False),
    ]


@pytest.mark.parametrize(
    ("reference", "expected_series"), [("srb1", 9.98), ("srb2", 4.40)]
)
def test_firmware_scan_uses_confirmed_reference_and_enabled_channels(
    reference, expected_series
):
    config = replace(
        DEFAULT_CONFIG, reference=reference, enabled_mask=0x81, bias_mask=0x81
    )
    fake = FakeDevice(state="ready", config=config)

    def firmware(mask, series_kohm, timeout):
        assert (mask, series_kohm, timeout) == (0x81, expected_series, 15.0)
        return ([4.0] * 8, 0x80, 0)

    fake.scan_impedance_esp32 = firmware
    result = o.Board(fake).scan_impedance_esp32()
    assert result.mask == 0x81
    assert result.series_kohm == expected_series
    assert result.values_kohm == (4.0,) + (None,) * 7
    assert result.open_mask == 0x80
    assert result.raw_values_kohm[-1] == 4.0
    assert control_calls(fake) == ["stop"]


@pytest.mark.parametrize(
    "error_type", [o.ConfigurationError, o.DeviceTimeoutError, o.TransportError]
)
def test_firmware_scan_error_never_invokes_host_excitation(error_type):
    fake = FakeDevice()
    board = o.Board(fake)

    def reject(*args):
        raise error_type("scan failed")

    fake.scan_impedance_esp32 = reject
    with pytest.raises(error_type, match="scan failed"):
        board.scan_impedance_esp32(mask=1)
    assert control_calls(fake) == ["stop"]
    assert board.snapshot.state == "ready"


def test_firmware_restore_failure_closes_board_preserving_primary_error():
    fake = FakeDevice()
    board = o.Board(fake)

    def fault(*args):
        fake.state = "faulted"
        raise o.TransportError("restore unconfirmed")

    def close(timeout):
        fake.calls.append(("close", None))
        raise o.DisconnectedError("link lost")

    fake.scan_impedance_esp32 = fault
    fake.close = close
    with pytest.raises(o.TransportError, match="restore unconfirmed") as caught:
        board.scan_impedance_esp32(mask=5)
    assert any("link lost" in note for note in caught.value.__notes__)
    assert control_calls(fake) == ["stop", "close"]
    with pytest.raises(o.DisconnectedError, match="closed"):
        board.start()


@pytest.mark.parametrize(
    "options",
    [
        {"mask": False},
        {"mask": 0},
        {"mask": 256},
        {"series_kohm": float("nan")},
        {"timeout": 0},
        {"window_seconds": 0.5},
        {"open_threshold_kohm": float("inf")},
    ],
)
def test_invalid_scan_options_do_not_stop_or_probe(options):
    fake = FakeDevice()
    with pytest.raises(ValueError):
        o.Board(fake).scan_impedance_esp32(**options)
    assert fake.calls == []


@pytest.mark.parametrize("tail_batches", [128, 129, 256, 1217])
def test_ble_impedance_tail_is_discarded_by_sdk_on_loff_disable(tail_batches):
    values = all_channels(carrier())
    batches = split_batches(values)
    fake = FakeDevice(batches=batches + [wire(values[:1])] * tail_batches)
    board = o.Board(fake)

    result = board.measure_impedance(mask=1)

    assert result.values_kohm[0] == pytest.approx(22.5, abs=1e-3)
    assert control_calls(fake).count("read") == len(batches)
    assert lead_off_calls(fake) == [1, 0]
    assert board.get_config() == replace(DEFAULT_CONFIG, verified=True)
    assert not fake.batches
    with pytest.raises(o.DeviceTimeoutError):
        board.read(timeout=0.01)


def test_esp32_failure_cleanup_does_not_read_tail_or_mask_primary_error():
    fake = FakeDevice(
        batches=[wire(all_channels(carrier()))] * 256,
        read_error=o.TransportError("measurement failed"),
    )
    board = o.Board(fake)
    with pytest.raises(o.TransportError, match="measurement failed") as error:
        board.measure_impedance(mask=1)
    assert control_calls(fake).count("read") == 1
    assert not getattr(error.value, "__notes__", [])
    assert not fake.batches
    assert lead_off_calls(fake) == [1, 0]
    assert board.get_config() == replace(DEFAULT_CONFIG, verified=True)
