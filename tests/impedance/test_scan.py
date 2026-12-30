from dataclasses import replace

import numpy as np
import omnibci as o
import pytest
from omnibci import impedance

from ..helpers.devices import control_calls
from ..helpers.esp32 import DEFAULT_CONFIG, FakeDevice, all_channels, lead_off_calls
from ..helpers.signals import RATE, carrier, wire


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
        return ([12.5, 9.0, 300.0, None, None, 6.0, None, 2.0], 0x08, 0x10, 0x00)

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
