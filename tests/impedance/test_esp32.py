import json
from dataclasses import replace

import numpy as np
import omnibci as o
import pytest

from ..helpers.devices import configure_calls, control_calls
from ..helpers.esp32 import DEFAULT_CONFIG, FakeDevice, all_channels, lead_off_calls
from ..helpers.signals import carrier, split_batches, wire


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
    # No BIAS restore command until LOFF disable is confirmed.
    assert [config["bias_mask"] for config in configure_calls(fake)] == [0]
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


def test_restore_retains_custom_configuration_but_disables_loff():
    config = o.FrontendConfig(
        reference="srb2",
        mode="no_bias",
        enabled_mask=0x35,
        bias_mask=0x11,
        srb2_mask=0x04,
        gains=tuple(([1, 2, 4, 6, 8, 12, 24] * 2)[:8]),
    )
    fake = FakeDevice(
        state="ready", config=config, batches=split_batches(all_channels(carrier()))
    )
    board = o.Board(fake)
    result = board.measure_impedance(mask=0x25)

    assert lead_off_calls(fake) == [0x25, 0]
    assert configure_calls(fake)[0] == dict(
        config._wire(), bias_mask=0, gains=list(config.gains)
    )
    assert configure_calls(fake)[-1] == dict(config._wire(), gains=list(config.gains))
    assert result.mask == 0x25
    assert result.series_kohm == pytest.approx(4.40)
    assert board.get_config() == replace(config, verified=True)


def test_restore_readback_mismatch_is_reported():
    fake = FakeDevice(state="ready", batches=split_batches(all_channels(carrier())))

    def mismatching_restore(config, timeout):
        parsed = json.loads(config)
        fake.calls.append(("configure", parsed))
        if parsed["bias_mask"] == 0:
            fake.config = dict(parsed, verified=True)

    fake.configure = mismatching_restore
    board = o.Board(fake)
    with pytest.raises(o.TransportError, match="readback") as error:
        board.measure_impedance()
    note = " ".join(error.value.__notes__)
    assert "LOFF" in note
    assert "original configuration" in note
    assert board._closed
