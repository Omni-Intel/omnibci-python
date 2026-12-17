import numpy as np
import pytest
from omnibci import impedance

from ..helpers.signals import RATE, WINDOW, carrier


def test_fit_recovers_compensated_impedance_and_ignores_dc_offset(rig):
    values = carrier(dc=135.0)
    result, clipped = rig.fit_window(values)
    assert clipped == 0
    assert result[0] == pytest.approx(22.5, abs=1e-3)
    assert all(value == pytest.approx(22.5, abs=1e-3) for value in result)


def test_fit_uses_sequence_phase_across_gaps_and_wrap(rig):
    positions = np.arange(1500)
    positions = positions[positions % 13 != 0]
    sequence = ((positions + 0xFFFFF000) % 2**32).astype(np.uint32)
    values = rig.all_channels(carrier(positions=positions))
    result, _ = rig.fit_window(values, sequence=sequence)
    assert result[0] == pytest.approx(22.5, abs=1e-3)


def test_fit_requires_one_second_of_finite_valid_samples(rig):
    values = rig.all_channels(carrier())
    valid = np.zeros(WINDOW, bool)
    valid[: RATE - 1] = True
    result, _ = rig.fit_window(values, valid=valid)
    assert result[0] is None
    valid[RATE - 1] = True
    result, _ = rig.fit_window(values, valid=valid)
    assert result[0] == pytest.approx(22.5, abs=1e-3)
    values[0, 0] = np.nan
    result, _ = rig.fit_window(values, valid=valid)
    assert result[0] is None


def test_constant_window_is_rejected_while_weak_carrier_clamps_to_zero(rig):
    result, _ = rig.fit_window(np.full(WINDOW, 42.0))
    assert all(value is None for value in result)
    result, _ = rig.fit_window(carrier(total_kohm=2.0))
    assert result[0] == 0.0


def test_full_scale_codes_reject_only_selected_valid_channels(rig):
    values = rig.all_channels(carrier())
    counts = np.zeros((WINDOW, rig.CHANNELS), np.int32)
    near_max, near_min = (9, 10) if rig.CHANNELS > 10 else (1, 2)
    counts[10, 3] = impedance.FULL_SCALE_MAX
    counts[20, 5] = impedance.FULL_SCALE_MIN
    counts[30, 7] = impedance.FULL_SCALE_MAX
    counts[40, near_max] = impedance.FULL_SCALE_MAX - 1
    counts[41, near_min] = impedance.FULL_SCALE_MIN + 1
    valid = np.ones(WINDOW, bool)
    valid[30] = False
    result, clipped = rig.fit_window(values, counts=counts, valid=valid)
    assert clipped == (1 << 3) | (1 << 5)
    assert result[3] is None
    assert result[5] is None
    assert result[7] == pytest.approx(22.5, abs=1e-3)
    assert result[near_max] is not None
    assert result[near_min] is not None


def test_mask_limits_values_and_clipped_mask(rig):
    values = rig.all_channels(carrier())
    counts = np.zeros((WINDOW, rig.CHANNELS), np.int32)
    counts[0, 0] = impedance.FULL_SCALE_MAX
    counts[0, 1] = impedance.FULL_SCALE_MAX
    result, clipped = rig.fit_window(values, counts=counts, mask=0b101)
    assert clipped == 0b001
    assert result[0] is None
    assert result[2] == pytest.approx(22.5, abs=1e-3)
    assert all(value is None for index, value in enumerate(result) if index != 2)


def test_invalid_fit_arguments_are_rejected(rig):
    values = rig.all_channels(carrier())
    for kwargs in (
        dict(mask=-1),
        dict(mask=1 << rig.CHANNELS),
        dict(mask=True),
        dict(series_kohm=-1),
        dict(series_kohm=float("nan")),
        dict(series_kohm=1001),
    ):
        with pytest.raises(ValueError):
            rig.fit_window(values, **kwargs)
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


def test_rank_deficient_carrier_window_is_not_an_impedance(rig):
    # Every retained sample has the same carrier phase: amplitude cannot be identified.
    positions = np.arange(1000, dtype=np.uint32) * 8
    values = np.arange(1000, dtype=np.float32)
    result, _ = rig.fit_window(values, sequence=positions)
    assert result[0] is None


def test_real_u32_wrap_keeps_carrier_amplitude(rig):
    positions = np.arange(1000, dtype=np.uint64)
    sequence = ((positions + 2**32 - 300) % 2**32).astype(np.uint32)
    result, _ = rig.fit_window(carrier(positions=positions), sequence=sequence)
    assert result[0] == pytest.approx(22.5, abs=1e-3)
