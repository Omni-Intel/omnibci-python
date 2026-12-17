import numpy as np
import omnibci as o
import pytest

from ..helpers.devices import configure_calls, control_calls
from ..helpers.signals import carrier, split_batches
from ..helpers.stm32 import DEFAULT_CONFIG, FakeDevice, all_channels


def test_measure_impedance_stops_measures_restores_and_discards_tail():
    values = all_channels(carrier(positions=np.arange(1250)))
    fake = FakeDevice(state="streaming", batches=split_batches(values))
    board = o.Board(fake, "stm32")

    result = board.measure_impedance(timeout=2.0)

    assert isinstance(result, o.ImpedanceResult)
    assert result.mask == 0xFFFFFFFF
    assert result.series_kohm == pytest.approx(9.98)
    assert result.clipped_mask == 0
    assert result.values_kohm[0] == pytest.approx(22.5, abs=1e-3)
    calls = control_calls(fake)
    assert calls[0] == "stop"
    assert calls.count("stop") == 2
    assert calls.count("start") == 1
    configured = configure_calls(fake)
    assert configured[0]["loff_mask"] == 0xFFFFFFFF
    assert configured[0]["bias_mask"] == 0
    assert configured[0]["enabled_mask"] == 0xFFFFFFFF
    assert configured[1]["loff_mask"] == 0
    assert configured[1]["bias_mask"] == 0xFFFFFFFF
    last_configure = max(
        index for index, (name, _) in enumerate(fake.calls) if name == "configure"
    )
    assert "start" not in [name for name, _ in fake.calls[last_configure + 1 :]]
    last_stop = max(
        index for index, (name, _) in enumerate(fake.calls) if name == "stop"
    )
    assert "read" in [name for name, _ in fake.calls[last_stop + 1 :]]
    assert board.get_config().loff_mask == 0
    assert fake.state == "ready"
    assert not board._pending
    with pytest.raises(o.DeviceTimeoutError):
        board.read(timeout=0.01)


def test_measure_impedance_defaults_to_enabled_channels():
    values = all_channels(carrier())
    config = o.Stm32Config(
        mode="both_bias",
        enabled_mask=0b101,
        bias_mask=0b101,
        gains=(24,) * 32,
    )
    fake = FakeDevice(state="ready", config=config, batches=split_batches(values))
    board = o.Board(fake, "stm32")

    result = board.measure_impedance(mask=0xFF, timeout=2.0)

    assert result.mask == 0b101
    assert result.values_kohm[0] is not None
    assert result.values_kohm[1] is None
    assert result.values_kohm[2] is not None
    assert configure_calls(fake)[0]["loff_mask"] == 0b101


def test_measure_impedance_rejects_bad_arguments_and_modes():
    board = o.Board(FakeDevice(state="ready"), "stm32")
    for kwargs in (
        dict(mask=False),
        dict(mask=-1),
        dict(mask=2**32),
        dict(mask=0),
        dict(series_kohm=True),
        dict(series_kohm=-1),
        dict(series_kohm=float("inf")),
        dict(series_kohm=1001),
        dict(timeout=0),
    ):
        with pytest.raises(ValueError):
            board.measure_impedance(**kwargs)
    mismatched = o.Board(FakeDevice(state="ready"), "esp32")
    mismatched.get_config = lambda: DEFAULT_CONFIG
    with pytest.raises(o.InvalidStateError):
        mismatched.measure_impedance()
    shorted = o.Stm32Config(
        mode="shorted", enabled_mask=1, bias_mask=0, gains=(24,) * 32
    )
    with pytest.raises(o.ConfigurationError):
        o.Board(FakeDevice(state="ready", config=shorted), "stm32").measure_impedance()


def test_configure_and_restore_failure_reports_unconfirmed_loff():
    fake = FakeDevice(
        state="ready",
        configure_failures=[
            o.ConfigurationError("measurement rejected"),
            o.ConfigurationError("restore rejected"),
        ],
    )
    board = o.Board(fake, "stm32")
    with pytest.raises(o.ConfigurationError, match="measurement rejected") as error:
        board.measure_impedance(timeout=1.0)
    note = " ".join(error.value.__notes__)
    assert "LOFF" in note
    assert "may remain enabled" in note
    assert board._closed


def test_restore_failure_reports_unconfirmed_loff_and_primary_error():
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
    board = o.Board(fake, "stm32")
    with pytest.raises(o.ConfigurationError, match="restore rejected") as error:
        board.measure_impedance(timeout=1.0)
    note = " ".join(error.value.__notes__)
    assert "LOFF" in note
    assert "may remain enabled" in note
    assert fake.state == "ready"
    assert fake.config["loff_mask"] == 0xFFFFFFFF
    last_configure = max(
        index for index, (name, _) in enumerate(fake.calls) if name == "configure"
    )
    assert "start" not in [name for name, _ in fake.calls[last_configure + 1 :]]
    assert board._closed


def test_restore_retains_custom_configuration_but_turns_off_loff():
    config = o.Stm32Config(
        mode="no_bias",
        enabled_mask=0x35,
        bias_mask=0x11,
        loff_mask=0x04,
        gains=tuple(([1, 2, 4, 6, 8, 12, 24] * 5)[:32]),
    )
    fake = FakeDevice(
        state="ready", config=config, batches=split_batches(all_channels(carrier()))
    )
    board = o.Board(fake, "stm32")
    result = board.measure_impedance(mask=0x25)
    expected = dict(config._wire(), loff_mask=0, gains=list(config.gains))
    assert configure_calls(fake)[-1] == expected
    assert result.mask == 0x25


def test_restore_readback_mismatch_is_reported():
    fake = FakeDevice(state="ready", batches=split_batches(all_channels(carrier())))
    configure = fake.configure

    def mismatching_restore(config, timeout):
        import json

        if json.loads(config)["loff_mask"] == 0:
            fake.calls.append(("configure", json.loads(config)))
        else:
            configure(config, timeout)

    fake.configure = mismatching_restore
    board = o.Board(fake, "stm32")
    with pytest.raises(o.TransportError, match="readback") as error:
        board.measure_impedance()
    assert "LOFF" in " ".join(error.value.__notes__)
