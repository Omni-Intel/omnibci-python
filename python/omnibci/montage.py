"""Electrode montage models, offline catalog helpers, and channel resolution."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from . import _native
from .errors import AmbiguousChannelError, ChannelNotFoundError

_ASCII_LOWER = str.maketrans("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "abcdefghijklmnopqrstuvwxyz")

_VALID_SIGNAL_KINDS = frozenset(
    {"EEG", "EOG", "EMG", "ECG", "AUX", "BIPOLAR", "NC", "UNKNOWN"}
)


@dataclass(frozen=True)
class ScalpPos:
    """Normalized 2D scalp coordinate in [-1.0, 1.0]."""

    x: float
    y: float

    @classmethod
    def _from_wire(cls, value: dict[str, Any]) -> ScalpPos:
        return cls(x=float(value["x"]), y=float(value["y"]))

    def _wire(self) -> dict[str, float]:
        return {"x": self.x, "y": self.y}


@dataclass(frozen=True)
class WiringInfo:
    """Optional board / connector / pin trace metadata."""

    designator: str | None = None
    plug: str | None = None
    pin: int | None = None
    ain: str | None = None

    @classmethod
    def _from_wire(cls, value: dict[str, Any]) -> WiringInfo:
        return cls(
            designator=value.get("designator"),
            plug=value.get("plug"),
            pin=value.get("pin"),
            ain=value.get("ain"),
        )

    def _wire(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.designator is not None:
            out["designator"] = self.designator
        if self.plug is not None:
            out["plug"] = self.plug
        if self.pin is not None:
            out["pin"] = self.pin
        if self.ain is not None:
            out["ain"] = self.ain
        return out


@dataclass(frozen=True)
class MarkerSpec:
    """Non-sampled reference / bias / ground cap electrode marker."""

    role: str
    electrode: str
    pos: ScalpPos | None = None
    note: str | None = None

    @classmethod
    def _from_wire(cls, value: dict[str, Any]) -> MarkerSpec:
        return cls(
            role=value["role"],
            electrode=value["electrode"],
            pos=ScalpPos._from_wire(value["pos"]) if value.get("pos") else None,
            note=value.get("note"),
        )

    def _wire(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "role": self.role,
            "electrode": self.electrode,
        }
        if self.pos is not None:
            out["pos"] = self.pos._wire()
        if self.note is not None:
            out["note"] = self.note
        return out


@dataclass(frozen=True)
class ChannelInfo:
    """Resolved per-sample-column channel metadata."""

    index: int
    physical_channel: int
    physical_name: str
    name: str
    electrode: str | None
    mapped: bool
    kind: str
    position: ScalpPos | None
    ref_electrode: str | None
    wiring: WiringInfo | None
    bdf_label: str

    @classmethod
    def _from_wire(cls, value: dict[str, Any]) -> ChannelInfo:
        return cls(
            index=value["index"],
            physical_channel=value["physical_channel"],
            physical_name=value["physical_name"],
            name=value["name"],
            electrode=value.get("electrode"),
            mapped=bool(value["mapped"]),
            kind=value["kind"],
            position=(
                ScalpPos._from_wire(value["position"])
                if value.get("position")
                else None
            ),
            ref_electrode=value.get("ref_electrode"),
            wiring=(
                WiringInfo._from_wire(value["wiring"]) if value.get("wiring") else None
            ),
            bdf_label=value["bdf_label"],
        )


@dataclass(frozen=True)
class MontageSummary:
    """Lightweight summary of a selectable montage."""

    id: str
    name: str
    channel_count: int
    origin: str
    revision: str | None = None
    description: str | None = None
    has_positions: bool = False

    @classmethod
    def _from_wire(cls, value: dict[str, Any]) -> MontageSummary:
        return cls(
            id=value["id"],
            name=value["name"],
            channel_count=value["channel_count"],
            origin=value["origin"],
            revision=value.get("revision"),
            description=value.get("description"),
            has_positions=bool(value.get("has_positions", False)),
        )


@dataclass(frozen=True)
class DeviceTopology:
    """Hardware or stream topology descriptor for offline montage resolution."""

    target: str
    channel_count: int
    physical_channels: tuple[int, ...] = ()
    base_labels: tuple[str, ...] = ()
    base_kinds: tuple[str, ...] = ()
    is_offset_slot: bool = False
    is_external_stream: bool = False

    @classmethod
    def stm32(cls) -> DeviceTopology:
        return cls(
            target="stm32",
            channel_count=32,
            physical_channels=tuple(range(1, 33)),
            base_labels=tuple(f"CH{i}" for i in range(1, 33)),
            base_kinds=("EEG",) * 32,
        )

    @classmethod
    def e73_ble_32(cls) -> DeviceTopology:
        return cls(
            target="e73_ble_32",
            channel_count=32,
            physical_channels=tuple(range(1, 33)),
            base_labels=tuple(f"CH{i}" for i in range(1, 33)),
            base_kinds=("EEG",) * 32,
        )

    @classmethod
    def esp32(cls) -> DeviceTopology:
        return cls(
            target="esp32",
            channel_count=8,
            physical_channels=tuple(range(1, 9)),
            base_labels=tuple(f"CH{i}" for i in range(1, 9)),
            base_kinds=("EEG",) * 8,
        )

    @classmethod
    def emg_8ch(cls) -> DeviceTopology:
        return cls(
            target="emg",
            channel_count=8,
            physical_channels=tuple(range(1, 9)),
            base_labels=tuple(f"CH{i}" for i in range(1, 9)),
            base_kinds=("EMG",) * 8,
        )

    def _wire(self) -> dict[str, Any]:
        return {
            "target": self.target,
            "channel_count": self.channel_count,
            "physical_channels": list(self.physical_channels),
            "base_labels": list(self.base_labels),
            "base_kinds": list(self.base_kinds),
            "is_offset_slot": self.is_offset_slot,
            "is_external_stream": self.is_external_stream,
        }


@dataclass(frozen=True)
class MontageSpec:
    """Validated montage specification (`omni_montage_v1`)."""

    schema: str
    id: str
    name: str
    channel_count: int
    targets: tuple[str, ...]
    mapping_policy: str
    markers: tuple[MarkerSpec, ...]
    display_order: tuple[str, ...]
    channels: tuple[Mapping[str, Any], ...]
    revision: str | None = None
    description: str | None = None

    def __post_init__(self):
        # Channel fields are scalars or flat position/wiring mappings in v1.
        frozen = tuple(
            MappingProxyType(
                {
                    key: MappingProxyType(dict(value))
                    if isinstance(value, Mapping)
                    else value
                    for key, value in channel.items()
                }
            )
            for channel in self.channels
        )
        object.__setattr__(self, "channels", frozen)

    @classmethod
    def _from_wire(cls, value: dict[str, Any]) -> MontageSpec:
        header = value["montage"]
        compat = value["compatibility"]
        layout = value["layout"]
        return cls(
            schema=header["schema"],
            id=header["id"],
            name=header["name"],
            revision=header.get("revision"),
            description=header.get("description"),
            channel_count=compat["channel_count"],
            targets=tuple(compat.get("targets", ())),
            mapping_policy=compat.get("mapping_policy", "complete"),
            markers=tuple(MarkerSpec._from_wire(m) for m in layout.get("markers", ())),
            display_order=tuple(layout.get("display_order", ())),
            channels=tuple(dict(ch) for ch in layout.get("channels", ())),
        )

    def _wire(self) -> dict[str, Any]:
        header: dict[str, Any] = {
            "schema": self.schema,
            "id": self.id,
            "name": self.name,
        }
        if self.revision is not None:
            header["revision"] = self.revision
        if self.description is not None:
            header["description"] = self.description
        return {
            "montage": header,
            "compatibility": {
                "channel_count": self.channel_count,
                "targets": list(self.targets),
                "mapping_policy": self.mapping_policy,
            },
            "layout": {
                "markers": [m._wire() for m in self.markers],
                "display_order": list(self.display_order),
                "channels": [
                    {k: dict(v) if isinstance(v, Mapping) else v for k, v in ch.items()}
                    for ch in self.channels
                ],
            },
        }

    @classmethod
    def from_toml(cls, text: str) -> MontageSpec:
        """Parse and validate a TOML montage specification via the SDK."""
        if not isinstance(text, str):
            raise TypeError("text must be str")
        return cls._from_wire(json.loads(_native.parse_montage_toml_json(text)))

    def resolve(self, topology: DeviceTopology) -> ResolvedMontage:
        """Resolve this montage specification against ``topology``."""
        if not isinstance(topology, DeviceTopology):
            raise TypeError("topology must be DeviceTopology")
        raw = _native.resolve_montage_json(
            json.dumps({"spec": self._wire()}),
            json.dumps(topology._wire()),
        )
        return ResolvedMontage._from_wire(json.loads(raw))


@dataclass(frozen=True)
class ResolvedMontage:
    """Immutable resolved montage snapshot attached to sessions and sample batches."""

    id: str
    name: str
    origin: str
    selection_origin: str
    channels: tuple[ChannelInfo, ...]
    markers: tuple[MarkerSpec, ...]
    display_order: tuple[int, ...]
    revision: str | None = None
    description: str | None = None

    @property
    def channel_names(self) -> tuple[str, ...]:
        return tuple(ch.name for ch in self.channels)

    @property
    def physical_channel_names(self) -> tuple[str, ...]:
        return tuple(ch.physical_name for ch in self.channels)

    def channel_index(self, name: str) -> int:
        """Look up the 0-based sample column index by electrode or physical name."""
        if not isinstance(name, str):
            raise TypeError("name must be str")
        query = name.strip()
        if not query:
            raise ChannelNotFoundError(f"channel {query!r} not found")
        q_lower = query.translate(_ASCII_LOWER)
        matches: list[int] = []
        for ch in self.channels:
            if (
                ch.physical_name.translate(_ASCII_LOWER) == q_lower
                or ch.name.translate(_ASCII_LOWER) == q_lower
                or (
                    ch.electrode is not None
                    and ch.electrode.translate(_ASCII_LOWER) == q_lower
                )
            ):
                matches.append(ch.index)
        if not matches:
            raise ChannelNotFoundError(f"channel {query!r} not found")
        if len(matches) > 1:
            raise AmbiguousChannelError(
                f"channel query {query!r} ambiguously matches columns {matches!r}"
            )
        return matches[0]

    def channel_index_by_physical(self, physical_channel: int) -> int:
        """Look up the 0-based sample column index by 1-based physical channel number."""
        if isinstance(physical_channel, bool) or not isinstance(physical_channel, int):
            raise TypeError("physical_channel must be int")
        for ch in self.channels:
            if ch.physical_channel == physical_channel:
                return ch.index
        raise ChannelNotFoundError(f"physical channel CH{physical_channel} not found")

    def indices_by_kind(self, kind: str) -> tuple[int, ...]:
        """Return all 0-based sample column indices matching ``kind``."""
        if not isinstance(kind, str):
            raise TypeError("kind must be str")
        normalized = kind.strip().upper() if kind.isascii() else ""
        if normalized not in _VALID_SIGNAL_KINDS:
            raise ValueError(f"unknown signal kind {kind!r}")
        return tuple(ch.index for ch in self.channels if ch.kind.upper() == normalized)

    @classmethod
    def _from_wire(cls, value: dict[str, Any]) -> ResolvedMontage:
        return cls(
            id=value["id"],
            name=value["name"],
            origin=value["origin"],
            selection_origin=value["selection_origin"],
            revision=value.get("revision"),
            description=value.get("description"),
            markers=tuple(MarkerSpec._from_wire(m) for m in value.get("markers", ())),
            channels=tuple(
                ChannelInfo._from_wire(ch) for ch in value.get("channels", ())
            ),
            display_order=tuple(value.get("display_order", ())),
        )

    @classmethod
    def _raw(cls, channel_count: int) -> ResolvedMontage:
        channels = tuple(
            ChannelInfo(
                index=idx,
                physical_channel=idx + 1,
                physical_name=f"CH{idx + 1}",
                name=f"CH{idx + 1}",
                electrode=None,
                mapped=False,
                kind="EEG",
                position=None,
                ref_electrode=None,
                wiring=None,
                bdf_label=f"CH{idx + 1}",
            )
            for idx in range(channel_count)
        )
        return cls(
            id="raw",
            name=f"Raw (CH1–CH{channel_count})",
            origin="raw",
            selection_origin="default_raw",
            channels=channels,
            markers=(),
            display_order=tuple(range(channel_count)),
        )


def list_montages() -> tuple[MontageSummary, ...]:
    """Return summaries of all built-in montages."""
    raw = json.loads(_native.list_montages_json())
    return tuple(MontageSummary._from_wire(item) for item in raw)


def get_montage(montage_id: str) -> MontageSpec:
    """Look up a built-in montage specification by ID."""
    if not isinstance(montage_id, str):
        raise TypeError("montage_id must be str")
    return MontageSpec._from_wire(json.loads(_native.get_montage_json(montage_id)))


def _selection_to_json(selection: str | MontageSpec) -> str:
    if isinstance(selection, MontageSpec):
        return json.dumps({"spec": selection._wire()})
    if isinstance(selection, str):
        return json.dumps(selection)
    raise TypeError(
        "selection must be a montage id string ('raw', 'auto', id) or MontageSpec"
    )
