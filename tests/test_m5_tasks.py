"""Offline M5 tests: capability assessments, Band IMU, stream pilots and RK3506."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

import omnibci
import pytest
from omnibci import inspection, stream_pilot, tasks


def _eligibility(
    board="supported", path="supported", codec=True, available=True, ready=True
):
    return {
        "board": board,
        "path": path,
        "codec": codec,
        "available": available,
        "ready": ready,
    }


def test_target_inspection_parses_optional_m5_assessments():
    raw = {
        "port": "COM9",
        "legacy_only": False,
        "target": 0,
        "complete": True,
        "assessments": {
            "bulk_config": _eligibility(),
            "usb_impedance_scan": _eligibility(ready=False),
            "usb_impedance_continuous": _eligibility(ready=False),
            "native_impedance_scan": _eligibility(board="unsupported", ready=False),
            "native_impedance_continuous": _eligibility(
                board="unsupported", ready=False
            ),
            "live_loff": _eligibility(),
            "trigger_events": _eligibility(path="unknown", ready=False),
            "imu": _eligibility(board="supported", path="unsupported", ready=False),
            "sd_recording": _eligibility(available=False, ready=False),
            "device_recording": _eligibility(board="unsupported", ready=False),
            "stream_subscription": _eligibility(board="unsupported", ready=False),
        },
    }
    parsed = inspection._target(raw, omnibci.TargetInspection)
    assert parsed.assessments is not None
    assert parsed.assessments.bulk_config.ready is True
    assert parsed.assessments.sd_recording.board == "supported"
    assert parsed.assessments.sd_recording.available is False
    assert parsed.assessments.imu.path == "unsupported"
    assert parsed.assessments.trigger_events.path == "unknown"


def test_stream_pilot_validation_rejects_mismatched_uid_and_unqualified_calls():
    uid = "000102030405060708090A0B0C0D0E0F"
    with pytest.raises(ValueError, match="qualified_pilot"):
        stream_pilot.set_radio_rate_pilot(
            "COM1",
            transport="esb",
            peer="0102030405060708",
            expected_uid=uid,
            expected_sps=250,
            new_sps=500,
            qualified_pilot=False,
        )
    bad = json.dumps(
        {
            "transport": "esb",
            "key": "COM1",
            "uid": "110102030405060708090A0B0C0D0E0F",
            "requested_sps": 500,
            "state": "verified",
            "baseline_sps": 250,
            "baseline_revision": 1,
            "applied_sps": 500,
            "applied_revision": 2,
            "pending_txid": None,
            "closed": True,
            "error": None,
            "close_error": None,
        }
    )
    with pytest.raises(ValueError, match="does not match"):
        stream_pilot._parse_radio_rate_report(bad, "esb", "COM1", uid, 250, 500)


def test_band_imu_status_and_packet_wrap_decoding():
    on_reply = bytes(
        [0, 0x13, 1, 1, 1, 2, 4, 1, 2, 0, 0, 0, 42, 0, 0, 0, 8, 0, 0xE8, 3]
    )
    st = tasks.decode_band_imu_status(0x13, on_reply)
    assert st.requested is True
    assert st.state == "On"
    assert st.errors == 2
    assert st.generation == 42
    assert st.ranges == (8, 1000)
    assert st.ready_for_stream is True

    no_scale = bytes(on_reply[:16] + bytes(4))
    assert tasks.decode_band_imu_status(0x13, no_scale).ready_for_stream is False

    pkt1 = bytes([0x52, 255, 255, 255, 1, 0, 2, 0, 3, 0, 4, 0, 5, 0, 6, 0])
    pkt2 = bytes([0x52, 0, 25, 0, 1, 0, 2, 0, 3, 0, 4, 0, 5, 0, 6, 0])
    samples = tasks.decode_band_imu_packets(42, 8, 1000, [pkt1, pkt2])
    assert len(samples) == 2
    assert samples[0].angular_velocity_mdps == (35, 70, 105)
    assert samples[0].acceleration_ug == (976, 1220, 1464)
    assert (samples[1].sequence, samples[1].tick) == (256, 65561)

    with pytest.raises(ValueError):
        tasks.decode_band_imu_packets(42, 4, 1000, [pkt1])


def test_rk3506_loopback_inspection_preview_marker_and_stop():
    import hashlib

    root = os.environ.get("OMNIBCI_RK3506_ROOT")
    if not root:
        pytest.skip("OMNIBCI_RK3506_ROOT not set")

    candidates = [
        os.environ.get("OMNIBCI_TEST_PYTHON"),
        sys.executable if sys.version_info >= (3, 12) else None,
        shutil.which("python"),
    ]
    server_python = None
    for candidate in candidates:
        if not candidate:
            continue
        check = subprocess.run(
            [
                candidate,
                "-c",
                "import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)",
            ],
            capture_output=True,
            check=False,
        )
        if check.returncode == 0:
            server_python = candidate
            break
    if not server_python:
        pytest.skip(
            "requires Python >= 3.12 for RK3506 recorder service (set OMNIBCI_TEST_PYTHON)"
        )

    proc = subprocess.Popen(
        [server_python, "-B", "-X", "utf8", "device/check_odcp.py", "--serve"],
        cwd=root,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdout is not None and proc.stdin is not None
        addr_line = proc.stdout.readline().strip()
        host, port_str = addr_line.split(":")
        port = int(port_str)
        uid = (
            hashlib.sha256(b"OmniBCI.DeviceUID.v1\x04\x10" + bytes(range(16)))
            .digest()[:16]
            .hex()
            .upper()
        )

        inspected = tasks.inspect_odmx_tcp(host, port, include_health=True, timeout=5.0)
        assert inspected.target.uid == uid
        assert inspected.target.assessments is not None
        assert inspected.target.assessments.device_recording.board == "supported"
        assert inspected.target.assessments.stream_subscription.board == "supported"
        assert inspected.health is not None
        assert inspected.health.faults == 0

        cycle = tasks.rk3506_record_cycle(
            host, port, expected_uid=uid, marker_code=123, preview_blocks=2, timeout=8.0
        )
        assert cycle.preview.recording_still_active is True
        assert cycle.preview.unique_records > 0
        assert cycle.preview.stopped_applicable == 0x42
        assert len(cycle.preview.markers) == 1
        assert cycle.stop.closed is True
        assert cycle.stop.durable is True
        assert cycle.stop.session_closed is True
        assert cycle.stop.record_id_hex == cycle.preview.record_id_hex

        proc.stdin.write("\n")
        proc.stdin.flush()
        assert proc.wait(timeout=5) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
