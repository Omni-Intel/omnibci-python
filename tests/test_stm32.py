import json

import numpy as np
import omnibci as o
import pytest

from .helpers.devices import FakeDevice
from .helpers.frames import stm32_frame as frame


def test_stm32_decode():
    gains = tuple(([1, 2, 4, 6, 8, 12, 24] * 5)[:32])
    batch = o.decode_frames(frame(), gains=gains, device_type="stm32")
    assert batch.eeg_uv.shape == (1, 32)
    assert batch.status.tolist() == [[192, 0, 1] * 4]
    counts = [0, 1, -1, 8388607, -8388608, 42, -42, 1234] * 4
    np.testing.assert_array_equal(batch.raw_counts[0], counts)
    np.testing.assert_allclose(
        batch.eeg_uv[0],
        np.array(counts) * 4.5e6 / (8388607 * np.array(gains)),
        rtol=2e-7,
    )
    assert not batch.eeg_uv.flags.writeable
    assert batch.sample_rate_hz == 250


def test_stm32_crc_truncation_and_wrap():
    bad = bytearray(frame(1, rate_code=2))
    bad[50] ^= 1
    batch = o.decode_frames(
        frame(0xFFFFFFFF) + frame(0) + bad + frame(3), device_type="stm32"
    )
    assert batch.sample_indices.tolist() == [0, 1, 4]
    for data in (b"", frame()[:-1], bytes(bad)):
        assert o.decode_frames(data, device_type="stm32").eeg_uv.shape == (0, 32)


@pytest.mark.parametrize(
    ("rate_code", "expected_hz"),
    [(0, 250), (1, 500), (2, 1000)],
)
def test_stm32_decode_sample_rates(rate_code, expected_hz):
    batch = o.decode_frames(
        frame(0, rate_code=rate_code) + frame(1, rate_code=rate_code),
        device_type="stm32",
    )
    assert batch.sample_rate_hz == expected_hz
    np.testing.assert_allclose(batch.sample_time_s, [0.0, 1.0 / expected_hz])


@pytest.mark.parametrize("next_sequence", [0, 2])
def test_stm32_decode_rejects_mixed_sample_rates(next_sequence):
    capture = frame(0) + frame(1) + frame(next_sequence, rate_code=2)
    with pytest.raises(ValueError, match="mixed sample rates"):
        o.decode_frames(capture, device_type="stm32")


@pytest.mark.parametrize(
    "values",
    [
        dict(gains=(24,) * 8),
        dict(gains=(3,) * 32),
        dict(sample_rate_hz=0),
        dict(sample_rate_hz=125),
        dict(sample_rate_hz=2000),
        dict(sample_rate_hz=True),
        dict(sample_rate_hz="250"),
        dict(enabled_mask=True),
        dict(enabled_mask=2**32),
        dict(enabled_mask=-1),
        dict(enabled_mask=1, bias_mask=2),
        dict(enabled_mask=1, bias_mask=1, loff_mask=2),
        dict(mode="test", loff_mask=1),
    ],
)
def test_stm32_config_validation(values):
    with pytest.raises(ValueError):
        o.Stm32Config(**values)


def test_stm32_defaults():
    config = o.Stm32Config()
    assert config.mode == "both_bias"
    assert config.sample_rate_hz == 250
    assert config.loff_mask == 0
    assert config.gains == (24,) * 32


@pytest.mark.parametrize("sample_rate_hz", [250, 500, 1000])
def test_stm32_config_sample_rate_roundtrip(sample_rate_hz):
    config = o.Stm32Config(sample_rate_hz=sample_rate_hz)
    wire = dict(config._wire(), verified=True)
    assert wire["sample_rate_hz"] == sample_rate_hz
    assert o.Stm32Config._from_wire(wire) == o.Stm32Config(
        sample_rate_hz=sample_rate_hz, verified=True
    )


def test_discovery_type_is_retained_and_conflicts_rejected(monkeypatch):

    calls = []
    monkeypatch.setattr(
        o._native,
        "discover_ble_json",
        lambda timeout, kind: json.dumps(
            [dict(id="key", name="OmniBCI32-BLE", address="address", rssi_dbm=-40)]
        ),
    )
    info = o.Board.discover(transport="ble", device_type="stm32")[0]
    assert info.device_type is o.DeviceType.EEG32

    class Native:
        @staticmethod
        def connect(*args):
            calls.append(args)
            return object()

    monkeypatch.setattr(o._native, "NativeDevice", Native)
    o.Board.connect(info)
    o.Board.connect(info, device_type="stm32")
    assert calls == [("ble://key", 15.0, "eeg32")] * 2
    with pytest.raises(ValueError, match="conflicts"):
        o.Board.connect(info, device_type="esp32")
    monkeypatch.setattr(o._native, "serial_ports", lambda kind: ["COM1"])
    assert o.Board.discover(device_type="stm32")[0].device_type is o.DeviceType.EEG32


def test_stm32_snapshot_and_config_type():

    native = FakeDevice()
    snapshot = json.loads(native.snapshot_json())
    snapshot["config"] = dict(o.Stm32Config(gains=(12,) * 32)._wire(), verified=True)
    native.snapshot_json = lambda: json.dumps(snapshot)
    board = o.Board(native, "stm32")
    assert board.get_config() == o.Stm32Config(gains=(12,) * 32, verified=True)
    with pytest.raises(TypeError):
        board.configure(o.FrontendConfig())
    board.configure(board.get_config())
    assert native.calls[-1][1]["gains"] == [12] * 32
    with pytest.raises(TypeError):
        o.Board(FakeDevice()).configure(o.Stm32Config())


def test_stm32_fixed_read_partial_and_immutable_combination():

    def packed(seq):
        return o._native.decode_frames(frame(seq), [24] * 32, "stm32")

    board = o.Board(
        FakeDevice(packed(1), packed(2), o.BufferOverflowError("full")), "stm32"
    )
    with pytest.raises(o.BufferOverflowError) as error:
        board.read(3)
    assert error.value.partial.eeg_uv.shape == (2, 32)
    assert not error.value.partial.raw_counts.flags.writeable


@pytest.mark.parametrize("device_type", ["unknown", "", None, 32])
def test_bad_device_type_rejected_before_hardware(device_type):
    with pytest.raises(ValueError):
        o.decode_frames(b"", device_type=device_type)
    with pytest.raises(ValueError):
        o.Board.discover(device_type=device_type)


def test_packed_shape_rejected():
    data = o._native.decode_frames(frame(), [24] * 32, "stm32")
    data["channel_count"] = 8
    with pytest.raises(o.TransportError):
        o.SampleBatch._from_wire(data)
    data = o._native.decode_frames(frame(), [24] * 32, "stm32")
    data["eeg_uv"] = b"\x00"
    with pytest.raises(o.TransportError):
        o.SampleBatch._from_wire(data)


def test_malformed_native_batch_keeps_consumed_partial():

    first = o._native.decode_frames(frame(1), [24] * 32, "stm32")
    malformed = o._native.decode_frames(frame(2), [24] * 32, "stm32")
    malformed["raw_counts"] = b"\x00"
    board = o.Board(FakeDevice(first, malformed), "stm32")
    with pytest.raises(o.TransportError) as error:
        board.read(2)
    assert error.value.partial.sequence.tolist() == [1]


def test_passive_receiver_refresh_does_not_scan_or_fabricate_identity(monkeypatch):
    payload = [{"port": "COM8", "name": "receiver", "vid": 0x2FE3, "pid": 0xB412}]
    monkeypatch.setattr(o._native, "list_dongles_json", lambda: json.dumps(payload))
    monkeypatch.setattr(
        o._native,
        "discover_dongles_json",
        lambda *_: pytest.fail("unexpected active scan"),
    )
    monkeypatch.setattr(o._native, "serial_ports", lambda *_: ["COM8"])
    assert o.Board.list_dongles() == [o.DongleCandidate(**payload[0])]
    assert o.Board.discover()[0].address == "COM8"
    payload.clear()
    assert o.Board.list_dongles() == []


def test_discover_dongles_and_esb_transport(monkeypatch):
    payload = [
        {
            "port": "COM28",
            "mode": "search",
            "firmware_version": "0.7.0",
            "boards": [
                {
                    "id": "A344B3C4FCB2E83F",
                    "port": "COM28",
                    "rssi_dbm": -58,
                    "owner": "idle",
                },
                {
                    "id": "1122334455667788",
                    "port": "COM28",
                    "rssi_dbm": -64,
                    "owner": "ble",
                },
            ],
        },
        {
            "port": "COM29",
            "mode": "bound",
            "firmware_version": None,
            "boards": [],
        },
    ]
    monkeypatch.setattr(
        o._native, "discover_dongles_json", lambda t: json.dumps(payload)
    )

    dongles = o.Board.discover_dongles(timeout=5)
    assert dongles == [
        o.DongleInfo(
            port="COM28",
            mode="search",
            firmware_version="0.7.0",
            boards=(
                o.DongleBoardInfo(
                    id="A344B3C4FCB2E83F", port="COM28", rssi_dbm=-58, owner="idle"
                ),
                o.DongleBoardInfo(
                    id="1122334455667788", port="COM28", rssi_dbm=-64, owner="ble"
                ),
            ),
        ),
        o.DongleInfo(port="COM29", mode="bound", firmware_version=None, boards=()),
    ]
    assert dongles[0].endpoint == "esb://COM28"
    assert dongles[0].boards[0].endpoint == "esb://COM28?board=A344B3C4FCB2E83F"
    assert not dongles[0].boards[0].is_occupied
    assert dongles[0].boards[1].is_occupied
    assert not o.DongleBoardInfo(id="A344B3C4FCB2E83F", port="COM28").is_occupied

    devices = o.Board.discover(transport="esb", device_type="stm32", timeout=5)
    assert devices == [
        o.DeviceInfo(
            id="COM28?board=A344B3C4FCB2E83F",
            name="OmniBCI-32CH · A344B3C4FCB2E83F",
            transport="esb",
            address="COM28",
            rssi_dbm=-58,
            device_type="stm32",
        ),
        o.DeviceInfo(
            id="COM28?board=1122334455667788",
            name="OmniBCI-32CH · 1122334455667788",
            transport="esb",
            address="COM28",
            rssi_dbm=-64,
            device_type="stm32",
        ),
        o.DeviceInfo(
            id="COM29",
            name="ESB Dongle (COM29)",
            transport="esb",
            address="COM29",
            rssi_dbm=None,
            device_type="stm32",
        ),
    ]
    assert devices[0].endpoint == "esb://COM28?board=A344B3C4FCB2E83F"
    assert devices[2].endpoint == "esb://COM29"

    with pytest.raises(ValueError, match="stm32"):
        o.Board.discover(transport="esb", device_type="esp32")


def test_connect_accepts_dongle_objects_and_validates_esb(monkeypatch):
    seen = []
    monkeypatch.setattr(
        o._native.NativeDevice,
        "connect",
        staticmethod(lambda *args: seen.append(args) or object()),
    )
    board_info = o.DongleBoardInfo(id="A344B3C4FCB2E83F", port="COM28", rssi_dbm=-60)
    dongle_info = o.DongleInfo(port="COM29", mode="bound")
    o.Board.connect(board_info, timeout=12)
    o.Board.connect(dongle_info, timeout=8)
    assert seen == [
        ("esb://COM28?board=A344B3C4FCB2E83F", 12.0, "eeg32"),
        ("esb://COM29", 8.0, "eeg32"),
    ]
    with pytest.raises(ValueError, match="conflicts"):
        o.Board.connect(board_info, device_type="esp32")


def test_native_esb_endpoint_validation():
    with pytest.raises(o.ConfigurationError):
        o.Board.connect("esb://COM28?board=A344B3C4FCB2E83F", device_type="esp32")
    with pytest.raises(o.ConfigurationError):
        o.Board.connect("esb://COM28?board=INVALID", device_type="stm32")


def test_expired_esb_requests_report_timeout_before_usb_access():
    # Positive in Python but shorter than one nanosecond in Rust.
    with pytest.raises(o.DeviceTimeoutError):
        o.Board.connect(
            "esb://omnibci-invalid-test-port", device_type="stm32", timeout=1e-12
        )
    with pytest.raises(o.DeviceTimeoutError):
        o.Board.discover_dongles(timeout=1e-12)
