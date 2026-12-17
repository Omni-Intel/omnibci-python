import math
from dataclasses import replace

import numpy as np
import omnibci as o
import pytest
from omnibci import impedance

from ..helpers.signals import RATE, carrier, split_batches, wire


def board_for(rig, fake):
    return o.Board(fake, device_type=rig.DEVICE_TYPE)


@pytest.mark.parametrize("seconds", [1, 1.002, 2.5, 4, 8, 60])
def test_window_duration_rounds_up_and_restores(rig, seconds, monkeypatch):
    slots = math.ceil(RATE * seconds)
    positions = np.arange(slots + 17)
    fake = rig.FakeDevice(
        state="ready",
        batches=[wire(rig.all_channels(carrier(positions=positions)))],
    )
    board = board_for(rig, fake)
    observed = {}
    estimate = impedance.estimate_impedance_kohm

    def inspect(uv, counts, sequence, valid, **kwargs):
        observed["sequence"] = sequence.copy()
        return estimate(uv, counts, sequence, valid, **kwargs)

    monkeypatch.setattr(impedance, "estimate_impedance_kohm", inspect)
    result = board.measure_impedance(window_seconds=seconds, mask=1)
    assert len(observed["sequence"]) == slots
    assert observed["sequence"][0] == 17
    assert observed["sequence"][-1] == slots + 16
    assert result.values_kohm[0] == pytest.approx(22.5, abs=1e-3)
    assert board.get_config() == replace(rig.DEFAULT_CONFIG, verified=True)
    assert fake.state == "ready"


@pytest.mark.parametrize(
    "kwargs,expected_batches",
    [({}, 4), ({"window_seconds": 2}, 2), ({"window_seconds": 8}, 8)],
)
def test_window_controls_collection_not_timeout(rig, kwargs, expected_batches):
    fake = rig.FakeDevice(
        state="ready",
        batches=split_batches(
            rig.all_channels(carrier(positions=np.arange(10 * RATE)))
        ),
    )
    board_for(rig, fake).measure_impedance(timeout=15, **kwargs)
    stops = [i for i, call in enumerate(fake.calls) if call[0] == "stop"]
    assert (
        sum(call[0] == "read" for call in fake.calls[stops[0] : stops[1]])
        == expected_batches
    )


@pytest.mark.parametrize(
    "value",
    [
        True,
        False,
        None,
        "4",
        0,
        -1,
        0.99,
        60.01,
        float("nan"),
        float("inf"),
        -float("inf"),
    ],
)
def test_invalid_window_does_not_touch_hardware(rig, value):
    fake = rig.FakeDevice(state="ready")
    with pytest.raises(ValueError, match="window_seconds"):
        board_for(rig, fake).measure_impedance(window_seconds=value)
    assert fake.calls == []


def test_custom_window_failure_restores_configuration(rig):
    fake = rig.FakeDevice(
        state="ready",
        batches=split_batches(rig.all_channels(carrier())),
    )
    board = board_for(rig, fake)
    with pytest.raises(o.DeviceTimeoutError):
        board.measure_impedance(window_seconds=8, timeout=10)
    assert board.get_config() == replace(rig.DEFAULT_CONFIG, verified=True)
    assert fake.state == "ready"


def test_gap_outside_last_four_seconds_is_not_fitted(rig):
    early = wire(
        rig.all_channels(carrier(total_kohm=1000, positions=np.arange(250))),
        indices=np.arange(250),
        sequence=np.arange(250),
    )
    positions = np.arange(1100, 2100)
    latest = wire(
        rig.all_channels(carrier(positions=positions)),
        indices=positions,
        sequence=positions,
    )
    fake = rig.FakeDevice(state="ready", batches=[early, latest])
    result = o.Board(fake, rig.DEVICE_TYPE).measure_impedance(mask=1)
    assert result.values_kohm[0] == pytest.approx(22.5, abs=1e-3)


def test_two_second_delivery_gap_resets_measurement_window(rig):
    batches = split_batches(rig.all_channels(carrier(positions=np.arange(1250))))
    batches[0] = wire(
        rig.all_channels(carrier(total_kohm=500, positions=np.arange(250)))
    )
    batches[0]["received_age_s"] = 3.0
    result = board_for(
        rig, rig.FakeDevice(state="ready", batches=batches)
    ).measure_impedance(mask=1)
    assert result.values_kohm[0] == pytest.approx(22.5, abs=1e-3)


def test_stale_complete_batch_is_not_returned_as_current_impedance(rig):
    stale = wire(rig.all_channels(carrier(total_kohm=500)))
    stale["received_age_s"] = 3.0
    fresh = wire(
        rig.all_channels(carrier()),
        sequence=np.arange(1000, 2000),
        indices=np.arange(1000, 2000),
    )
    result = o.Board(
        rig.FakeDevice(state="ready", batches=[stale, fresh]), rig.DEVICE_TYPE
    ).measure_impedance(mask=1)
    assert result.values_kohm[0] == pytest.approx(22.5, abs=1e-3)


def test_delivery_gap_resets_accumulated_window(rig):
    early = wire(
        rig.all_channels(carrier(total_kohm=500, positions=np.arange(500))),
        indices=np.arange(500),
        sequence=np.arange(500),
    )
    latest_positions = np.arange(500, 1500)
    latest = wire(
        rig.all_channels(carrier(positions=latest_positions)),
        indices=latest_positions,
        sequence=latest_positions,
    )
    # A host timestamp jump makes this delivery more than two seconds later.
    latest["received_age_s"] = -2.5
    result = o.Board(
        rig.FakeDevice(state="ready", batches=[early, latest]), rig.DEVICE_TYPE
    ).measure_impedance(mask=1)
    assert result.values_kohm[0] == pytest.approx(22.5, abs=1e-3)


def test_mid_window_stale_batch_discards_partial_window(rig):
    first = wire(
        rig.all_channels(carrier(total_kohm=500, positions=np.arange(500))),
        indices=np.arange(500),
        sequence=np.arange(500),
    )
    stale = wire(
        rig.all_channels(carrier(total_kohm=500, positions=np.arange(500, 1000))),
        indices=np.arange(500, 1000),
        sequence=np.arange(500, 1000),
    )
    stale["received_age_s"] = 3.0
    fresh_positions = np.arange(1000, 2000)
    fresh = wire(
        rig.all_channels(carrier(positions=fresh_positions)),
        indices=fresh_positions,
        sequence=fresh_positions,
    )
    result = o.Board(
        rig.FakeDevice(state="ready", batches=[first, stale, fresh]), rig.DEVICE_TYPE
    ).measure_impedance(mask=1)
    assert result.values_kohm[0] == pytest.approx(22.5, abs=1e-3)


def test_fresh_batches_separated_by_delivery_outage_reset_window(rig, monkeypatch):
    import time

    clock = [100.0]
    batches = split_batches(rig.all_channels(carrier(positions=np.arange(1250))))
    batches[0] = wire(
        rig.all_channels(carrier(total_kohm=500, positions=np.arange(250)))
    )
    fake = rig.FakeDevice(state="ready", batches=batches)
    read = fake.read
    reads = [0]

    def delayed_read(timeout):
        reads[0] += 1
        if reads[0] == 2:
            clock[0] += 2.1
        return read(timeout)

    fake.read = delayed_read
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    result = o.Board(fake, rig.DEVICE_TYPE).measure_impedance(mask=1)
    assert result.values_kohm[0] == pytest.approx(22.5, abs=1e-3)
