"""Synthetic lead-off signals and sample batches for both board widths."""

import numpy as np
from omnibci import impedance

RATE = 250
WINDOW = RATE * 4
TOTAL_KOHM = 22.5 + impedance.DEFAULT_SERIES_KOHM


def carrier(total_kohm=TOTAL_KOHM, positions=None, *, dc=100.0):
    positions = np.arange(WINDOW) if positions is None else np.asarray(positions)
    phase = 2.0 * np.pi * impedance.LEAD_OFF_FREQUENCY_HZ * positions / RATE
    return (dc + total_kohm * 24.0 / np.pi * np.sin(phase)).astype(np.float32)


def all_channels(values, *, channels):
    return np.repeat(np.asarray(values, np.float32)[:, None], channels, axis=1)


def fit_window(
    values,
    *,
    counts=None,
    sequence=None,
    valid=None,
    channels,
    mask=None,
    series_kohm=impedance.DEFAULT_SERIES_KOHM,
):
    values = np.asarray(values, np.float32)
    if values.ndim == 1:
        values = all_channels(values, channels=channels)
    n = len(values)
    return impedance.estimate_impedance_kohm(
        values,
        np.zeros((n, channels), np.int32) if counts is None else counts,
        np.arange(n, dtype=np.uint32) if sequence is None else sequence,
        np.ones(n, bool) if valid is None else valid,
        mask=(1 << channels) - 1 if mask is None else mask,
        series_kohm=series_kohm,
        sample_rate_hz=RATE,
    )


def wire(values, *, counts=None, sequence=None, valid=None, indices=None):
    values = np.asarray(values, np.float32)
    n, channels = values.shape
    assert channels in (8, 32)
    status_width = channels // 8 * 3
    counts = np.zeros((n, channels), np.int32) if counts is None else counts
    sequence = np.arange(n, dtype=np.uint32) if sequence is None else sequence
    valid = np.ones(n, bool) if valid is None else valid
    indices = np.arange(n, dtype=np.uint64) if indices is None else indices
    return dict(
        eeg_uv=np.ascontiguousarray(values, "<f4").tobytes(),
        raw_counts=np.ascontiguousarray(counts, "<i4").tobytes(),
        sequence=np.ascontiguousarray(sequence, "<u4").tobytes(),
        valid=np.ascontiguousarray(valid, bool).tobytes(),
        sample_indices=np.ascontiguousarray(indices, "<u8").tobytes(),
        status=np.zeros((n, status_width), np.uint8).tobytes(),
        mode=np.ones(n, np.uint8).tobytes(),
        generation=1,
        sample_rate_hz=RATE,
        received_age_s=0.0,
        channel_count=channels,
        status_width=status_width,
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
