"""Protocol and API regression tests for the SDK 0.6.1 sync."""

from __future__ import annotations

import json
import struct
from typing import get_type_hints

import omnibci as o
import pytest

from .helpers.devices import FakeDevice
from .helpers.esp32 import DEFAULT_CONFIG
from .helpers.esp32 import FakeDevice as FakeEsp32Device
from .helpers.frames import e73_block, stm32_event, stm32_frame


def _crc16_ccitt(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            crc = (
                ((crc << 1) ^ 0x1021) & 0xFFFF
                if (crc & 0x8000)
                else (crc << 1) & 0xFFFF
            )
    return crc


def _esp32_usb_trigger_frame(
    *,
    frame_seq: int = 1,
    sequence: int = 7,
    code: int = 0x39,
    trigger_timestamp_us: int = 50_000,
    anchor_timestamp_us: int = 49_500,
) -> bytes:
    frame = bytearray(48)
    frame[0:4] = b"\xa5\x5a\x01\x02"
    struct.pack_into("<I", frame, 4, frame_seq)
    struct.pack_into("<I", frame, 8, trigger_timestamp_us)
    frame[16] = code
    frame[17] = 1
    struct.pack_into("<I", frame, 18, sequence)
    struct.pack_into("<I", frame, 22, anchor_timestamp_us)
    struct.pack_into("<H", frame, 46, _crc16_ccitt(bytes(frame[:46])))
    return bytes(frame)


def _esp32_ble_v6_block(
    *,
    block_index: int = 0,
    samples: int = 2,
    events: tuple[bytes, ...] = (),
) -> bytes:
    # Matches sdk/src/esp32/protocol/reliable/tests.rs::v6_block.
    compact_frame_bytes = 36
    data = bytearray()
    if samples > 0:
        data.extend(bytes(compact_frame_bytes + (samples - 1) * 3))
        data[0] = 5  # first sample sequence
    for frame in events:
        assert len(frame) == 48
        data.extend(frame[4:17])
        data.extend(frame[18:26])
        data.extend(frame[46:48])
    block = bytearray()
    block.extend(b"\xb1\x4b\x06\x00")
    block.extend(struct.pack("<I", 9))  # session
    block.extend(struct.pack("<I", block_index))
    block.extend(struct.pack("<I", 5 if samples > 0 else 0))  # anchor
    block.append(samples)
    block.append(len(events))
    block.extend(struct.pack("<H", len(data)))
    block.extend(data)
    block.extend(struct.pack("<H", _crc16_ccitt(bytes(block))))
    return bytes(block)


def test_decode_eeg8_usb_48byte_trigger_frame():
    raw = _esp32_usb_trigger_frame(
        sequence=7,
        code=0x39,
        trigger_timestamp_us=100_000,
        anchor_timestamp_us=99_000,
    )
    events = o.decode_triggers(raw, device_type="eeg8", transport="serial")
    assert len(events) == 1
    ev = events[0]
    assert ev.code == 0x39
    assert ev.sequence == 7
    assert ev.source_timestamp_ms == 100
    assert ev.timing == o.TriggerTiming(
        trigger_timestamp_us=100_000, anchor_timestamp_us=99_000
    )


def test_decode_eeg8_ble_v6_block_samples_and_triggers():
    trig = _esp32_usb_trigger_frame(
        sequence=11,
        code=0x2A,
        trigger_timestamp_us=12_345,
        anchor_timestamp_us=12_000,
    )
    wire = _esp32_ble_v6_block(block_index=0, samples=2, events=(trig,))

    batch = o.decode_frames(wire, device_type="eeg8", transport="ble")
    assert batch.eeg_uv.shape == (2, 8)
    assert batch.sequence.tolist() == [5, 6]

    events = o.decode_triggers(wire, device_type="eeg8", transport="ble")
    assert len(events) == 1
    assert events[0].code == 0x2A
    assert events[0].sequence == 11
    assert events[0].source_timestamp_ms == 12
    assert events[0].timing == o.TriggerTiming(
        trigger_timestamp_us=12_345, anchor_timestamp_us=12_000
    )


@pytest.mark.parametrize("first", [0, 93, 0xFFFFFFFF])
def test_e73_ble_reorders_samples_and_events_across_wrap(first):
    records = [stm32_frame(5), stm32_frame(6), stm32_event(12), stm32_event(13)]
    a, b, c, d = [
        e73_block((first + i) & 0xFFFFFFFF, raw) for i, raw in enumerate(records)
    ]
    wire = b + d + a + c + e73_block(first, records[0], flags=1) + c
    batch = o.decode_frames(wire, device_type="eeg32", transport="ble")
    assert batch.sequence.tolist() == [5, 6]
    events = o.decode_triggers(wire, device_type="eeg32", transport="ble")
    assert [event.code for event in events] == [12, 13]
    assert events[0].timing.trigger_timestamp_us == 2**40 + 40


@pytest.mark.parametrize("raw", [stm32_frame(5), stm32_event(7)])
def test_e73_ble_rejects_bad_envelopes_and_resynchronizes(raw):
    packet = e73_block(0, raw)
    bad_crc = packet[:-1] + bytes([packet[-1] ^ 1])
    bad_inner = e73_block(0, raw[:-1] + bytes([raw[-1] ^ 1]))
    bad_header = e73_block(0, raw, sequence=99)
    wire = bad_crc + bad_inner + bad_header + e73_block(1, b"", flags=4)
    wire += e73_block(2, stm32_frame(8)) + e73_block(3, stm32_event(9)) + packet[:-1]
    batch = o.decode_frames(wire, device_type="eeg32", transport="ble")
    assert batch.sequence.tolist() == [8]
    assert [e.code for e in o.decode_triggers(wire, transport="ble")] == [9]


@pytest.mark.parametrize("decode", [o.decode_frames, o.decode_triggers])
def test_e73_ble_rejects_ambiguous_captures(decode):
    packet = e73_block(0, stm32_frame(5))
    for other, reason in [
        (e73_block(1, stm32_frame(6), session=43), "sessions"),
        (e73_block(0, stm32_frame(6)), "conflicting"),
        (e73_block(2**31, stm32_frame(6)), "ambiguous"),
    ]:
        with pytest.raises(ValueError, match=reason):
            decode(packet + other, device_type="eeg32", transport="ble")


def test_e73_ble_requires_envelopes_and_preserves_rate_checks():
    raw = stm32_frame(5) + stm32_event(12)
    assert not len(o.decode_frames(raw, device_type="eeg32", transport="ble"))
    assert not o.decode_triggers(raw, transport="ble")
    for transport in ("serial", "esb"):
        batch = o.decode_frames(raw, device_type="eeg32", transport=transport)
        assert batch.sequence.tolist() == [5]
        assert o.decode_triggers(raw, transport=transport)[0].code == 12
    mixed = e73_block(0, stm32_frame(5)) + e73_block(1, stm32_frame(6, 1))
    with pytest.raises(ValueError, match="mixed sample rates"):
        o.decode_frames(mixed, device_type="eeg32", transport="ble")


def test_decode_transport_validation():
    with pytest.raises(ValueError, match="esb"):
        o.decode_frames(b"", device_type="eeg8", transport="esb")
    with pytest.raises(ValueError, match="esb"):
        o.decode_triggers(b"", device_type="eeg8", transport="esb")
    with pytest.raises(ValueError, match="transport"):
        o.decode_frames(b"", device_type="eeg8", transport="usb")
    with pytest.raises(ValueError, match="transport"):
        o.decode_triggers(b"", device_type="eeg32", transport="usb")
    with pytest.raises(TypeError, match="bytes"):
        o.decode_triggers("not-bytes")


@pytest.mark.parametrize(
    "placeholder",
    ["", "   ", "00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff", "FF:FF:FF:FF:FF:FF"],
)
def test_ble_placeholder_address_and_peripheral_uuid(placeholder):
    uid = "12345678-9abc-def0-1234-56789abcdef0"
    info = o.DeviceInfo(
        id=f"PeripheralId({uid})",
        name="OmniBCI",
        transport="ble",
        address=placeholder,
    )
    assert info.peripheral_uuid == uid
    assert info.ble_peripheral_uuid == uid
    assert info.display_address == "ID 12345678"

    raw_id_info = o.DeviceInfo(
        id=uid, name="OmniBCI", transport="ble", address=placeholder
    )
    assert raw_id_info.ble_peripheral_uuid == uid
    assert raw_id_info.display_address == "ID 12345678"


def test_ble_nil_uuid_rejected_and_real_address_kept():
    nil_info = o.DeviceInfo(
        id="PeripheralId(00000000-0000-0000-0000-000000000000)",
        name="OmniBCI",
        transport="ble",
        address="00:00:00:00:00:00",
    )
    assert nil_info.ble_peripheral_uuid is None
    assert nil_info.display_address is None

    real_info = o.DeviceInfo(
        id="AA:BB:CC:DD:EE:FF",
        name="OmniBCI",
        transport="ble",
        address="AA:BB:CC:DD:EE:FF",
    )
    assert real_info.ble_peripheral_uuid is None
    assert real_info.display_address == "AA:BB:CC:DD:EE:FF"


def test_discover_ble_ignores_extra_display_address_key(monkeypatch):
    uid = "abcdef01-2345-6789-abcd-ef0123456789"
    payload = [
        {
            "id": f"PeripheralId({uid})",
            "name": "OmniBCI-8CH",
            "address": "00:00:00:00:00:00",
            "peripheral_uuid": uid,
            "display_address": "ID abcdef01",
            "rssi_dbm": -55,
        }
    ]
    monkeypatch.setattr(
        o._native, "discover_ble_json", lambda timeout, kind: json.dumps(payload)
    )
    (device,) = o.Board.discover(transport="ble", device_type="eeg8")
    assert device.peripheral_uuid == uid
    assert device.ble_peripheral_uuid == uid
    assert device.display_address == "ID abcdef01"


def test_board_capabilities_status_and_triggers_for_eeg8(monkeypatch):
    eeg8_caps = {
        "board": "v2",
        "board_id": 2,
        "uid": "11" * 16,
        "protocol_mode": "odcp",
        "writable": True,
        "channels": 8,
        "sample_rates": [250, 500, 1000, 2000],
        "gains": [1, 2, 4, 6, 8, 12, 24],
        "per_channel_gain": True,
        "srb2_supported": True,
        "input_modes": [0, 1, 2, 3, 4],
        "bias_modes": [0, 1, 2],
        "live_loff": True,
        "impedance": {
            "odcp_scan": True,
            "odcp_continuous": True,
            "srb1": True,
            "srb2": True,
            "dynamic_bias": True,
            "legacy_b0": False,
            "legacy_a9": False,
        },
        "trigger_input": True,
        "trigger_usb": True,
        "trigger_ble": True,
        "ble_codecs": [0x8B],
        "ble_format_eeg": "V6",
        "ble_format_triggers": "V6",
    }
    eeg8_status = {
        "owned": True,
        "lease_seconds": 30,
        "device_state": 1,
        "config_revision": 4,
        "active_epoch": 2,
        "active_task": 0,
    }
    triggers_payload = {
        "generation": 2,
        "events": [
            {
                "generation": 2,
                "code": 42,
                "sequence": 1,
                "source_timestamp_ms": 100,
                "timing": {"trigger_timestamp_us": 500, "anchor_timestamp_us": 400},
            }
        ],
    }

    dev8 = FakeDevice()
    enabled_calls = []
    monkeypatch.setattr(
        dev8, "capabilities_json", lambda: json.dumps(eeg8_caps), raising=False
    )
    monkeypatch.setattr(
        dev8, "status_json", lambda: json.dumps(eeg8_status), raising=False
    )
    monkeypatch.setattr(
        dev8, "enable_triggers", lambda en: enabled_calls.append(en), raising=False
    )
    monkeypatch.setattr(
        dev8, "read_triggers_json", lambda: json.dumps(triggers_payload), raising=False
    )

    board8 = o.Board(dev8, "eeg8")
    caps8 = board8.capabilities
    assert isinstance(caps8, o.Esp32Capabilities)
    assert caps8.board == "v2"
    assert caps8.sample_rates == (250, 500, 1000, 2000)
    assert caps8.impedance.odcp_scan is True
    for name in ("input_modes", "bias_modes", "ble_codecs"):
        assert get_type_hints(o.Esp32Capabilities)[name] == tuple[int, ...]
        assert getattr(caps8, name) == tuple(eeg8_caps[name])
    assert caps8.ble_format() == "V6"
    assert caps8.ble_format(events=True) == "V6"

    status8 = board8.session_status
    assert isinstance(status8, o.Esp32SessionStatus)
    assert status8.owned is True
    assert status8.lease_seconds == 30
    for name in ("device_state", "active_task", "config_revision", "active_epoch"):
        assert get_type_hints(o.Esp32SessionStatus)[name] is int
        assert getattr(status8, name) == eeg8_status[name]

    board8.enable_triggers(True)
    board8.enable_triggers(False)
    assert enabled_calls == [True, False]
    with pytest.raises(TypeError, match="bool"):
        board8.enable_triggers(1)  # type: ignore[arg-type]

    evs8 = board8.read_triggers()
    assert len(evs8) == 1 and evs8[0].code == 42


@pytest.mark.parametrize(
    ("route", "revisions"),
    [
        ("usb", {0: 257}),
        ("ble", {2: 258, 0: 257}),
        ("esb", {3: 0xFFFFFFFF, 2: 258, 0: 257}),
    ],
)
def test_eeg32_capabilities_keep_target_revisions(monkeypatch, route, revisions):
    eeg32_caps = {
        "route": route,
        "table_revisions": revisions,
        "sample_rates": [250] if route == "ble" else [250, 500, 1000],
        "impedance_scan": True,
        "impedance_continuous": False,
        "live_loff": True,
        "battery_voltage": True,
        "sd_status": True,
        "sd_control": False,
    }
    dev32 = FakeDevice()
    monkeypatch.setattr(
        dev32, "capabilities_json", lambda: json.dumps(eeg32_caps), raising=False
    )
    monkeypatch.setattr(dev32, "status_json", lambda: "null", raising=False)
    triggers = {
        "generation": 2,
        "events": [
            {"code": 42, "sequence": 1, "source_timestamp_ms": 100, "timing": None}
        ],
    }
    monkeypatch.setattr(
        dev32, "read_triggers_json", lambda: json.dumps(triggers), raising=False
    )

    board32 = o.Board(dev32, "eeg32")
    caps32 = board32.capabilities
    assert isinstance(caps32, o.Stm32Capabilities)
    assert caps32.route == route
    assert caps32.table_revisions == tuple(sorted(revisions.items()))
    assert dict(caps32.table_revisions) == revisions
    assert board32.session_status is None
    (event,) = board32.read_triggers()
    assert event.generation == 2 and event.code == 42


def test_scan_impedance_unmeasured_mask_and_zero_kohm_preserved():
    fake = FakeEsp32Device(state="ready", config=DEFAULT_CONFIG)
    # CH1 = 0.0 kOhm (valid connected reading, must not be treated as falsy/open)
    # CH2 = 10.0 kOhm (unmeasured -> marked open via unmeasured_mask)
    fake.scan_impedance_esp32 = lambda mask, series, timeout: (
        [0.0, 10.0, None, None, None, None, None, None],
        0x00,
        0x00,
        0x02,
    )
    result = o.Board(fake).scan_impedance_esp32(mask=0x03)
    assert result.values_kohm[0] == 0.0
    assert result.raw_values_kohm[0] == 0.0
    assert result.values_kohm[1] is None
    assert result.unmeasured_mask == 0x02
    assert result.open_mask == 0x02
