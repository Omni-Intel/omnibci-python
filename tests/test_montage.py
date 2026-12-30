"""Tests for electrode montage offline helpers, SampleBatch, and Board integration."""

from __future__ import annotations

import json
import time

import numpy as np
import omnibci as o
import pytest

from .helpers.devices import FakeDevice
from .helpers.frames import esp32_frame, wire

EASYCAP_ID = "easycap-32ch-a71-20261125"


class MontageFakeDevice(FakeDevice):
    """FakeDevice extended with native montage JSON bridge methods."""

    def __init__(self, topology: o.DeviceTopology, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._topology = topology
        self._streaming = False
        self._montage_json = o._native.resolve_montage_json(
            json.dumps("raw"),
            json.dumps(topology._wire()),
        )

    def available_montages_json(self) -> str:
        raw_summary = {
            "id": "raw",
            "name": f"Raw (CH1–CH{self._topology.channel_count})",
            "channel_count": self._topology.channel_count,
            "origin": "raw",
            "has_positions": False,
        }
        items = [raw_summary]
        for summary in o.list_montages():
            if summary.channel_count == self._topology.channel_count:
                items.append(
                    {
                        "id": summary.id,
                        "name": summary.name,
                        "channel_count": summary.channel_count,
                        "origin": summary.origin,
                        "revision": summary.revision,
                        "description": summary.description,
                        "has_positions": summary.has_positions,
                    }
                )
        return json.dumps(items)

    def montage_json(self) -> str:
        return self._montage_json

    def set_montage_json(self, selection_json: str) -> str:
        if self._streaming:
            raise o.InvalidStateError("montage cannot be changed while busy: streaming")
        self._montage_json = o._native.resolve_montage_json(
            selection_json,
            json.dumps(self._topology._wire()),
        )
        return self._montage_json

    def channel_index(self, name: str) -> int:
        return o._native.montage_channel_index(self._montage_json, name)

    def channel_index_by_physical(self, physical_channel: int) -> int:
        resolved = o.ResolvedMontage._from_wire(json.loads(self._montage_json))
        return resolved.channel_index_by_physical(physical_channel)

    def indices_by_kind(self, kind: str) -> list[int]:
        resolved = o.ResolvedMontage._from_wire(json.loads(self._montage_json))
        return list(resolved.indices_by_kind(kind))

    def start(self, timeout: float) -> None:
        super().start(timeout)
        self._streaming = True

    def stop(self, timeout: float) -> None:
        super().stop(timeout)
        self._streaming = False

    def read(self, timeout: float) -> dict:
        batch = super().read(timeout)
        batch["montage_json"] = self._montage_json
        return batch


def _wire_32ch(seq: int = 0) -> dict:
    return {
        "eeg_uv": np.zeros((1, 32), dtype="<f4").tobytes(),
        "raw_counts": np.zeros((1, 32), dtype="<i4").tobytes(),
        "sequence": np.array([seq], dtype="<u4").tobytes(),
        "valid": np.array([True], dtype="?").tobytes(),
        "sample_indices": np.array([seq], dtype="<u8").tobytes(),
        "status": np.zeros((1, 12), dtype="u1").tobytes(),
        "mode": np.array([0], dtype="u1").tobytes(),
        "channel_count": 32,
        "status_width": 12,
        "generation": 1,
        "sample_rate_hz": 250,
        "received_age_s": 0.0,
    }


def test_t01_offline_builtin_catalog_and_resolution():
    summaries = o.list_montages()
    assert any(s.id == EASYCAP_ID for s in summaries)

    spec = o.get_montage(EASYCAP_ID)
    assert spec.id == EASYCAP_ID
    assert spec.channel_count == 32
    assert len(spec.channels) == 32

    resolved = spec.resolve(o.DeviceTopology.stm32())
    assert resolved.id == EASYCAP_ID
    assert resolved.channel_names[0] == "FP2"
    assert resolved.physical_channel_names[0] == "CH1"
    assert resolved.channel_index("FP2") == 0
    assert resolved.channel_index("fp2") == 0
    assert resolved.channel_index("CH1") == 0
    assert resolved.channel_index_by_physical(1) == 0
    assert resolved.channel_index("IO") == 17
    assert resolved.indices_by_kind("EOG") == (17,)
    assert len(resolved.indices_by_kind("EEG")) == 31

    with pytest.raises(o.ConfigurationError):
        o.get_montage("nonexistent-montage-id")


def test_t02_custom_toml_parse_and_validation_errors():
    valid_toml = """
[montage]
schema = "omni_montage_v1"
id = "custom-8ch-demo"
name = "Custom 8ch Demo"

[compatibility]
channel_count = 8
targets = ["esp32"]

[[layout.channels]]
ch = 1
electrode = "Fp1"
kind = "EEG"

[[layout.channels]]
ch = 2
electrode = "Fp2"
kind = "EEG"

[[layout.channels]]
ch = 3
electrode = "C3"
kind = "EEG"

[[layout.channels]]
ch = 4
electrode = "C4"
kind = "EEG"

[[layout.channels]]
ch = 5
electrode = "P3"
kind = "EEG"

[[layout.channels]]
ch = 6
electrode = "P4"
kind = "EEG"

[[layout.channels]]
ch = 7
electrode = "O1"
kind = "EEG"

[[layout.channels]]
ch = 8
electrode = "EOG1"
kind = "EOG"
"""
    spec = o.MontageSpec.from_toml(valid_toml)
    resolved = spec.resolve(o.DeviceTopology.esp32())
    assert resolved.channel_names[0] == "Fp1"
    assert resolved.channel_index("EOG1") == 7
    assert resolved.indices_by_kind("EOG") == (7,)

    with pytest.raises(o.ConfigurationError):
        o.MontageSpec.from_toml("not valid toml [[[")

    # Incompatible topology (8ch montage on 32ch topology)
    with pytest.raises(o.ConfigurationError):
        spec.resolve(o.DeviceTopology.stm32())


def test_t03_channel_lookup_errors_and_hierarchy():
    assert issubclass(o.ChannelLookupError, o.ConfigurationError)
    assert issubclass(o.ChannelNotFoundError, o.ChannelLookupError)
    assert issubclass(o.AmbiguousChannelError, o.ChannelLookupError)

    spec = o.get_montage(EASYCAP_ID)
    resolved = spec.resolve(o.DeviceTopology.stm32())

    with pytest.raises(o.ChannelNotFoundError):
        resolved.channel_index("NO_SUCH_ELECTRODE")
    with pytest.raises(o.ChannelNotFoundError):
        resolved.channel_index_by_physical(99)
    with pytest.raises(o.ChannelNotFoundError):
        o._native.montage_channel_index(
            o._native.resolve_montage_json(
                json.dumps(EASYCAP_ID),
                json.dumps(o.DeviceTopology.stm32()._wire()),
            ),
            "NO_SUCH_ELECTRODE",
        )


def test_t04_t05_t06_section6_board_integration_and_batch_immutability():
    dev = MontageFakeDevice(
        o.DeviceTopology.stm32(),
        _wire_32ch(0),
        _wire_32ch(1),
    )
    board = o.Board(dev, device_type="eeg32")

    # Default is Raw
    assert board.montage.id == "raw"
    assert board.channel_names[0] == "CH1"
    assert board.physical_channel_names[0] == "CH1"

    # Available montages include Raw + EasyCap 32ch
    avail = board.available_montages()
    assert avail[0].id == "raw"
    assert any(m.id == EASYCAP_ID for m in avail)

    # Section 6 example
    resolved = board.set_montage(EASYCAP_ID)
    assert resolved.id == EASYCAP_ID
    assert board.channel_names[0] == "FP2"
    assert board.physical_channel_names[0] == "CH1"
    assert board.channel_index("FP2") == board.channel_index("CH1") == 0
    assert board.channel_index_by_physical(1) == 0
    assert board.indices_by_kind("EOG") == (17,)

    board.start()
    # Busy during streaming -> InvalidStateError
    with pytest.raises(o.InvalidStateError):
        board.set_montage("raw")

    batch = board.read(2)
    assert batch.eeg_uv.shape == (2, 32)
    assert batch.montage is not None
    assert batch.montage.id == EASYCAP_ID
    assert batch.montage.channel_index("IO") == 17

    # Slice preserves montage
    sliced = batch._slice(0, 1)
    assert sliced.montage == batch.montage

    board.stop()
    # Can switch back to raw after stop
    raw_resolved = board.set_montage("raw")
    assert raw_resolved.id == "raw"
    assert board.channel_names[0] == "CH1"


def test_t09_decode_frames_defaults_to_raw_montage():
    batch = o.decode_frames(esp32_frame(1))
    assert batch.eeg_uv.shape == (1, 8)
    assert batch.montage is not None
    assert batch.montage.id == "raw"
    assert batch.montage.channel_names == tuple(f"CH{i}" for i in range(1, 9))
    assert batch.montage.physical_channel_names == tuple(f"CH{i}" for i in range(1, 9))

    # _from_wire without montage_json keeps montage=None
    legacy_wire = dict(wire([0]))
    legacy_wire.pop("montage_json", None)
    legacy_batch = o.SampleBatch._from_wire(legacy_wire)
    assert legacy_batch.montage is None
    assert legacy_batch._slice(0, 1).montage is None
    assert isinstance(legacy_batch.received_at, float)
    assert legacy_batch.received_at <= time.monotonic() + 1.0


def test_builtin_identity_requires_unmodified_content():
    from dataclasses import replace

    spec = o.get_montage(EASYCAP_ID)
    with pytest.raises(TypeError):
        spec.channels[0]["electrode"] = "WRONG"
    with pytest.raises(TypeError):
        spec.channels[0]["wiring"]["pin"] = 99
    changed = replace(
        spec, channels=({**spec.channels[0], "electrode": "NEW"}, *spec.channels[1:])
    )
    topology = o.DeviceTopology.stm32()
    with pytest.raises(o.ConfigurationError):
        changed.resolve(topology)
    assert replace(changed, id="custom-cap").resolve(topology).channel_names[0] == "NEW"
    assert spec.resolve(topology).origin == "built_in"


@pytest.mark.parametrize("count", [0, 257, 10**9])
def test_invalid_count_rejected_before_allocating_columns(count):
    with pytest.raises(o.ConfigurationError, match="channel_count"):
        o.get_montage(EASYCAP_ID).resolve(o.DeviceTopology("stm32", count))


@pytest.mark.parametrize("field", ["id", "montage_id", "spec", "toml"])
def test_selection_wrapper_rejects_other_fields(field):
    with pytest.raises(o.ConfigurationError, match="exactly one"):
        o._native.resolve_montage_json(
            json.dumps({field: EASYCAP_ID, "channels": []}),
            json.dumps(o.DeviceTopology.stm32()._wire()),
        )


def test_snapshot_lookup_uses_ascii_case_like_native():
    from dataclasses import replace

    spec = o.get_montage(EASYCAP_ID)
    channels = list(spec.channels)
    channels[0] = {**channels[0], "electrode": "ss"}
    channels[1] = {**channels[1], "electrode": "\u00df"}
    cap = replace(spec, id="ascii-cap", channels=tuple(channels))
    topology = o.DeviceTopology.stm32()
    snapshot = cap.resolve(topology)
    wire = o._native.resolve_montage_json(
        json.dumps(cap._wire()), json.dumps(topology._wire())
    )
    for name, col in [(" SS ", 0), ("\u00df", 1)]:
        assert (
            snapshot.channel_index(name)
            == o._native.montage_channel_index(wire, name)
            == col
        )


@pytest.mark.parametrize(
    "target, expected", [("emg", "EMG"), ("lsl", "UNKNOWN"), ("esp32", "EEG")]
)
def test_generic_topology_default_and_explicit_kinds(target, expected):
    for kinds in [(), ("EOG",) * 8]:
        topology = o.DeviceTopology(target, 8, base_kinds=kinds)
        wire = o._native.resolve_montage_json('"raw"', json.dumps(topology._wire()))
        assert [c["kind"] for c in json.loads(wire)["channels"]] == list(
            kinds or (expected,) * 8
        )


def test_selection_errors_identify_key_and_reject_mixed_fields():
    topo = json.dumps(o.DeviceTopology.stm32()._wire())
    with pytest.raises(o.ConfigurationError, match="montage_id"):
        o._native.resolve_montage_json('{"montage_id":123}', topo)
    with pytest.raises(o.ConfigurationError, match="exactly one"):
        o._native.resolve_montage_json('{"id":"raw","toml":"ignored"}', topo)
    snapshot = o.get_montage(EASYCAP_ID).resolve(o.DeviceTopology.stm32())
    with pytest.raises(ValueError):
        snapshot.indices_by_kind("b\u0131polar")
