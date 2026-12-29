"""Unit and offline protocol tests for the CH585F + ADS1298 EMG-8CH Python API."""

import json
import pickle
import struct

import numpy as np
import omnibci as o
import pytest


def _pack_raw24(values: list[int]) -> bytes:
    out = bytearray()
    for val in values:
        if val < 0:
            val += 1 << 24
        out.extend((val & 0xFF, (val >> 8) & 0xFF, (val >> 16) & 0xFF))
    return bytes(out)


def test_emg_config_validation_and_roundtrip():
    cfg = o.EmgConfig(
        mode="test", enabled_mask=0x81, rld_enabled=False, sample_rate_hz=1000
    )
    assert pickle.loads(pickle.dumps(cfg)) == cfg
    restored = o.EmgConfig._from_wire({**cfg._wire(), "verified": True})
    assert restored.verified is True
    assert restored.mode == "test"
    assert restored.enabled_mask == 0x81
    assert restored.rld_enabled is False
    assert restored.gains == (6,) * 8

    for bad in (
        dict(mode="eeg"),
        dict(enabled_mask=0),
        dict(enabled_mask=256),
        dict(enabled_mask=True),
        dict(rld_enabled=1),
        dict(gains=(24,) * 8),
        dict(sample_rate_hz=125),
    ):
        with pytest.raises(ValueError):
            o.EmgConfig(**bad)


def test_emg_dongle_target_endpoints_and_board_connect(monkeypatch):
    calls = []
    monkeypatch.setattr(
        o._native.NativeDevice, "connect", lambda *args: calls.append(args) or object()
    )
    target = o.EmgDongleBoardInfo(
        port="COM9", mac="aa:bb:cc:dd:ee:ff", addr_type=1, rssi_dbm=-55
    )
    assert target.mac == "AA:BB:CC:DD:EE:FF"
    assert target.short_id == "EEFF"
    assert target.endpoint == "serial://COM9?mac=AA:BB:CC:DD:EE:FF&addr_type=1"

    board = o.Board.connect(target, timeout=12.0)
    assert board._device_type is o.DeviceType.EMG8
    assert calls[-1] == (target.endpoint, 12.0, o.DeviceType.EMG8)

    with pytest.raises(ValueError, match="conflicts"):
        o.Board.connect(target, device_type="eeg8")


def test_emg_offline_v10_mixed_raw_and_delta_decoding():
    key = [1000, -1000, 50, -50, 0, 2047, -2048, 42]
    raw = [5000, -5000, 60, -60, 1, 2, 3, 4]
    packet1 = bytearray([0xA5, 0x5E, 254, 3, 0x02, 0x00])
    packet1.extend(_pack_raw24(key))
    # Delta frame: (+1,-1), (+2047,-2048), (0,1), (-2,2)
    packet1.extend(
        [0x01, 0xF0, 0xFF, 0xFF, 0x07, 0x80, 0x00, 0x10, 0x00, 0xFE, 0x2F, 0x00]
    )
    packet1.extend(_pack_raw24(raw))

    # Second packet skips wire seq 1..2 -> lands on wire seq 3 (expanded 259, gap of 2)
    packet2 = bytearray([0xA5, 0x5E, 3, 1, 0x00, 0x00])
    packet2.extend(_pack_raw24([10, 20, 30, 40, 50, 60, 70, 80]))

    batch = o.decode_frames(
        b"noise" + bytes(packet1) + bytes(packet2),
        device_type="emg",
        sample_rate_hz=500,
    )
    assert len(batch) == 4
    assert batch.sample_rate_hz == 500
    assert batch.eeg_uv.shape == (4, 8)
    assert batch.emg_uv is batch.eeg_uv
    assert batch.status.shape == (4, 0)
    assert batch.sequence.tolist() == [254, 255, 256, 259]
    assert batch.sample_indices.tolist() == [0, 1, 2, 5]
    np.testing.assert_array_equal(
        batch.raw_counts[1], [1001, -1001, 2097, -2098, 0, 2048, -2050, 44]
    )
    np.testing.assert_allclose(
        batch.emg_uv[0], np.array(key, dtype=np.float32) * 0.047683716, rtol=1e-6
    )

    with pytest.raises(ValueError, match="gain of 6"):
        o.decode_frames(bytes(packet2), gains=(24,) * 8, device_type="emg8")


def test_emg_battery_decoding_and_targeted_dongle_capability_pr70():
    reply = bytearray(20)
    reply[1] = 0x15
    reply[2] = 1
    reply[3] = 0x03
    reply[4:6] = struct.pack("<H", 3980)
    reply[6:8] = struct.pack("<H", 2048)
    reply[8:12] = struct.pack("<I", 7)
    reply[12:16] = struct.pack("<I", 250)
    reply[16:18] = struct.pack("<H", 1990)

    status = o.decode_emg_battery(bytes(reply))
    assert status.supported and status.valid and not status.fault
    assert status.millivolts == 3980
    assert status.volts == pytest.approx(3.98)

    # PR #70: targeted Dongle connection appends `/ MAC AA:BB:CC:DD:EE:FF`
    for ver in ("2.1.16", "2.1.17", "2.1.18"):
        proto = (
            f"EMG BLE v10 / 8ch / 1000 Hz / Dongle USB {ver} / MAC AA:BB:CC:DD:EE:FF"
        )
        o.check_emg_battery_capability("1.11.36", proto, dongle=True)

    for bad_proto in (
        "EMG BLE v10 / MAC AA:BB:CC:DD:EE:FF",
        "EMG BLE v10 / Dongle USB 2.1.1 / MAC AA:BB:CC:DD:EE:FF",
        "EMG BLE v10 / Dongle USB 2.1.18x / MAC AA:BB:CC:DD:EE:FF",
        "EMG BLE v10 / Dongle USB 2.1.18 / Dongle USB 2.1.18",
    ):
        with pytest.raises(o.ConfigurationError):
            o.check_emg_battery_capability("1.11.36", bad_proto, dongle=True)

    with pytest.raises(o.ConfigurationError):
        o.check_emg_battery_capability("1.11.1", "EMG BLE v10", dongle=False)


def test_emg_imu_and_magnetic_decoders():
    imu_reply = bytes([0, 0x14, 1, 1, 1, 2, 0, 3, 0, 0, 0, 0, 9, 0, 0, 0, 0, 0, 0, 0])
    imu_status = o.decode_emg_imu_status(0x14, imu_reply)
    assert imu_status.requested is True
    assert imu_status.state == "on"
    assert imu_status.generation == 9
    assert not imu_status.six_axis_only

    imu_pkt = bytes(
        [ord("R"), 255, 0xFE, 0xFF, 100, 0, 156, 255, 0, 128, 0, 0, 0, 16, 0, 240]
    )
    sample = o.decode_emg_imu_sample(imu_pkt)
    assert (sample.sequence, sample.tick) == (255, 65534)
    assert sample.gyro_raw == (100, -100, -32768)
    assert sample.accel_raw == (0, 4096, -4096)
    assert sample.gyro_dps[1] == pytest.approx(-3.5, abs=1e-3)
    assert sample.accel_g[1] == pytest.approx(0.999424, abs=1e-4)

    mag_reply = bytearray(20)
    mag_reply[:4] = bytes([0, 0x19, 3, 0x40])
    mag_reply[4:16] = struct.pack("<3I", 524288, 532480, 516096)
    mag = o.decode_emg_magnetic(bytes(mag_reply))
    assert mag.ut == pytest.approx((0.0, 50.0, -50.0))


def test_dual_emg_rig_anti_crosstalk_and_swap():
    rig = o.DualEmgRigConfig(
        left=o.EmgSlotBinding("left", "left_hand", "COM3", "11:22:33:44:55:01"),
        right=o.EmgSlotBinding("right", "right_arm", "COM4", "11:22:33:44:55:02"),
    )
    rig.validate()

    swapped = rig.swap_sides()
    swapped.validate()
    assert swapped.left.site is o.LimbSite.LEFT_ARM
    assert swapped.left.port_name == "COM4"
    assert swapped.left.target_mac == "11:22:33:44:55:02"
    assert swapped.right.site is o.LimbSite.RIGHT_HAND
    assert swapped.right.port_name == "COM3"
    assert swapped.right.target_mac == "11:22:33:44:55:01"

    # Conflict checks: same COM port, same MAC, or missing MAC in dual mode
    for bad in (
        o.DualEmgRigConfig(
            left=rig.left,
            right=o.EmgSlotBinding("right", "right_arm", "com3", "11:22:33:44:55:02"),
        ),
        o.DualEmgRigConfig(
            left=rig.left,
            right=o.EmgSlotBinding("right", "right_arm", "COM4", "11:22:33:44:55:01"),
        ),
        o.DualEmgRigConfig(
            left=rig.left,
            right=o.EmgSlotBinding("right", "right_arm", "COM4", None),
        ),
    ):
        with pytest.raises(o.ConfigurationError):
            bad.validate()


class _FakeEmgNative:
    def __init__(self):
        self.configured = None

    def snapshot_json(self):
        return json.dumps(
            {
                "state": "ready",
                "metadata": {
                    "firmware": "1.11.36",
                    "hardware": "CH585F EMG-8CH-V3",
                    "protocol": "EMG BLE v10 / 8ch / 1000 Hz / Dongle USB 2.1.18 / MAC AA:BB:CC:DD:EE:FF",
                    "stm32": None,
                    "e73": None,
                },
                "config": {
                    "sample_rate_hz": 1000,
                    "mode": 0,
                    "enabled_mask": 255,
                    "rld_enabled": True,
                    "gains": [6] * 8,
                    "verified": True,
                },
                "generation": 1,
                "samples": 0,
                "missing_samples": 0,
                "crc_errors": 0,
                "ble": {},
                "error": None,
            }
        )

    def configure(self, payload, timeout):
        self.configured = (json.loads(payload), timeout)

    def emg_battery_json(self):
        return json.dumps(
            {
                "status": {
                    "supported": True,
                    "valid": True,
                    "fault": False,
                    "saturated": False,
                    "millivolts": 4020,
                    "raw_adc": 2080,
                    "sample_counter": 5,
                    "age_ms": 120,
                    "adc_pin_mv": 2010,
                },
                "error": None,
                "sample_age_s": 0.12,
                "is_stale": False,
                "busy": False,
                "label": "电池 4.02 V",
                "detail": "ok",
            }
        )

    def emg_imu_json(self):
        return json.dumps(
            {
                "supported": True,
                "status": {
                    "requested": True,
                    "state": "on",
                    "error": 0,
                    "configured": 3,
                    "error_count": 0,
                    "generation": 2,
                },
                "busy": False,
                "error": None,
                "stream_ok": True,
                "stream_error": None,
                "is_measuring": True,
                "label": "测量已开启",
                "fresh_sample": None,
                "samples": [],
            }
        )

    def refresh_emg_imu_json(self, timeout):
        return self.emg_imu_json()

    def set_emg_imu_json(self, enabled, timeout):
        return self.emg_imu_json()

    def read_emg_magnetic_json(self, timeout):
        return json.dumps({"ut": [10.0, -20.0, 30.0]})

    def close(self, timeout):
        pass


def test_board_emg_controls_and_unsupported_eeg_guards():
    native = _FakeEmgNative()
    with o.Board(native, "emg") as board:
        assert board.info.mcu == "CH585F"
        assert board.info.model == "EMG-8CH-V3"
        assert board.get_config() == o.EmgConfig(verified=True)
        board.configure(
            o.EmgConfig(mode="shorted", enabled_mask=0x0F, rld_enabled=False)
        )
        assert native.configured[0]["mode"] == 1
        assert native.configured[0]["enabled_mask"] == 0x0F
        assert board.emg_battery.status.millivolts == 4020
        assert board.emg_imu.is_measuring is True
        assert board.refresh_emg_imu().status.generation == 2
        assert board.set_emg_imu(True).stream_ok is True
        assert board.read_emg_magnetic().ut == (10.0, -20.0, 30.0)

        with pytest.raises(o.ConfigurationError, match="EEG"):
            board.measure_impedance()
        with pytest.raises(o.ConfigurationError, match="EEG"):
            board.scan_impedance_esp32()
        with pytest.raises(o.ConfigurationError, match="EEG-32"):
            board.read_triggers()
