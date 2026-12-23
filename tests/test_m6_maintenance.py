"""Offline and RK3506 loopback tests for M6 ODMP 1.0 maintenance APIs."""

from __future__ import annotations

import hashlib
import os
import shutil
import struct
import subprocess
import sys

import pytest
from omnibci import maintenance, tasks


def _synthetic_manifest(image: bytes, generation: int = 42) -> bytes:
    buf = bytearray(192)
    buf[0:5] = b"ODUM\x01"
    buf[5] = 1  # target 01
    buf[6] = 1  # backend 01
    buf[7] = 1  # app image
    struct.pack_into("<HHH", buf, 8, 0x0181, 0xE032, 0x0202)
    buf[14:17] = bytes([1, 0, 0])
    buf[17:20] = bytes([1, 9, 9])
    struct.pack_into("<I", buf, 20, len(image))
    struct.pack_into("<Q", buf, 24, generation)
    struct.pack_into("<HHH", buf, 32, 1, 2, 3)
    buf[40:72] = hashlib.sha256(image).digest()
    buf[72:104] = b"\x55" * 32
    buf[104:120] = b"\xaa" * 16
    struct.pack_into("<II", buf, 120, 1, 3)
    buf[128:192] = b"\x77" * 64
    return bytes(buf)


def test_offline_manifest_check_and_boot_report_verdicts():
    image = bytes(range(32))
    manifest = _synthetic_manifest(image)
    res = maintenance.check_odmp_manifest_file(manifest, image)
    assert res.target == 1
    assert res.backend == 1
    assert res.layout == 3
    assert res.generation == 42
    assert res.image_size == 32
    assert res.manifest_sha256 == hashlib.sha256(manifest[:128]).hexdigest()

    with pytest.raises(ValueError):
        maintenance.check_odmp_manifest_file(manifest, b"\x01" + image[1:])

    uid_bytes = bytes([0x22] * 16)
    uid_hex = uid_bytes.hex().upper()
    job_bytes = bytes([0x10] * 16)
    job_hex = job_bytes.hex().upper()

    info = struct.pack("<16sQIBBBB Q", uid_bytes, 200, 9, 0, 6, 2, 1, 42)
    report = struct.pack(
        "<16s16sQQ32sBBHHHHHI",
        job_bytes,
        uid_bytes,
        200,
        42,
        b"\x55" * 32,
        0,
        6,
        7,
        1,
        2,
        3,
        0,
        0,
    )
    assert (
        maintenance.evaluate_odmp_boot_report(
            manifest,
            target=1,
            original_uid=uid_hex,
            original_board_uid=uid_hex,
            current_board_uid=uid_hex,
            previous_boot=100,
            job_id_hex=job_hex,
            expected_slot=0,
            through_bridge=False,
            info_40=info,
            boot_report_96=report,
        )
        == "Confirmed"
    )

    args = dict(
        original_uid=uid_hex,
        previous_boot=100,
        job_id_hex=job_hex,
        expected_slot=0,
        through_bridge=False,
        info_40=info,
        boot_report_96=report,
    )
    with pytest.raises(ValueError):
        maintenance.evaluate_odmp_boot_report(manifest, target=1, **args)
    with pytest.raises(ValueError):
        maintenance.evaluate_odmp_boot_report(
            manifest,
            target=1,
            original_board_uid=uid_hex,
            current_board_uid="33" * 16,
            **args,
        )
    component = bytearray(manifest)
    component[5] = 2
    with pytest.raises(ValueError):
        maintenance.evaluate_odmp_boot_report(
            component,
            target=2,
            original_board_uid="33" * 16,
            current_board_uid="44" * 16,
            **args,
        )
    component[5] = 3
    assert (
        maintenance.evaluate_odmp_boot_report(component, target=3, **args)
        == "Confirmed"
    )

    # Same boot_id stays Unconfirmed.
    assert (
        maintenance.evaluate_odmp_boot_report(
            manifest,
            target=1,
            original_uid=uid_hex,
            original_board_uid=uid_hex,
            current_board_uid=uid_hex,
            previous_boot=200,
            job_id_hex=job_hex,
            expected_slot=0,
            through_bridge=False,
            info_40=info,
            boot_report_96=report,
        )
        == "Unconfirmed"
    )

    # RolledBack report (state=7, flags=0x17, old generation=41).
    info_rb = struct.pack("<16sQIBBBB Q", uid_bytes, 200, 9, 0, 7, 2, 1, 41)
    report_rb = struct.pack(
        "<16s16sQQ32sBBHHHHHI",
        job_bytes,
        uid_bytes,
        200,
        41,
        b"\x27" * 32,
        0,
        7,
        0x17,
        1,
        2,
        3,
        0,
        0,
    )
    assert (
        maintenance.evaluate_odmp_boot_report(
            manifest,
            target=1,
            original_uid=uid_hex,
            original_board_uid=uid_hex,
            current_board_uid=uid_hex,
            previous_boot=100,
            job_id_hex=job_hex,
            expected_slot=0,
            through_bridge=False,
            info_40=info_rb,
            boot_report_96=report_rb,
        )
        == "RolledBack"
    )


@pytest.mark.parametrize("value", [False, "false", 1, None])
def test_export_requires_explicit_boolean_authorization(value):
    args = dict(host="127.0.0.1", port=46105, expected_uid="22" * 16)
    with pytest.raises(ValueError, match="local_authorized"):
        maintenance.export_odmx_log(**args, local_authorized=value)
    with pytest.raises(ValueError, match="local_authorized"):
        maintenance.list_odmx_records(**args)
    with pytest.raises(ValueError, match="confidential_channel"):
        maintenance.export_odmx_record(
            **args,
            record_id_hex="11" * 16,
            local_authorized=True,
            confidential_channel=value,
        )


def test_rk3506_m6_maintenance_log_and_closed_record_export():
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
        [server_python, "-B", "-X", "utf8", "device/check_odcp.py", "--serve-m6"],
        cwd=root,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert proc.stdout is not None and proc.stdin is not None
        first = proc.stdout.readline().strip().split()
        host, port_str = first[0].split(":")
        port = int(port_str)
        uid = (
            hashlib.sha256(b"OmniBCI.DeviceUID.v1\x04\x10" + bytes(range(16)))
            .digest()[:16]
            .hex()
            .upper()
        )

        # Create and stop a real SQLite recording first.
        cycle = tasks.rk3506_record_cycle(
            host, port, expected_uid=uid, marker_code=77, preview_blocks=2, timeout=8.0
        )
        assert cycle.stop.closed is True and cycle.stop.durable is True

        # Read-only ODMP Target 01 inspection.
        insp = maintenance.inspect_odmx_maintenance(host, port, target=1, timeout=5.0)
        assert insp.profile.backend == 0
        assert insp.profile.policy == 1
        assert insp.info.uid == uid
        assert insp.health.fault == 0

        # Sanitized log export (0037).
        log = maintenance.export_odmx_log(
            host, port, expected_uid=uid, local_authorized=True, timeout=5.0
        )
        assert "…A9CA" in log.text
        assert uid not in log.text

        # Closed record listing & SHA-256 verified export (0036).
        entries = maintenance.list_odmx_records(
            host,
            port,
            expected_uid=uid,
            local_authorized=True,
            confidential_channel=True,
        )
        assert len(entries) == 1
        assert entries[0].record_id_hex == cycle.stop.record_id_hex
        exported = maintenance.export_odmx_record(
            host,
            port,
            expected_uid=uid,
            record_id_hex=entries[0].record_id_hex,
            local_authorized=True,
            confidential_channel=True,
        )
        assert exported.data.startswith(b"SQLite format 3\x00")
        assert hashlib.sha256(exported.data).hexdigest() == entries[0].sha256_hex

        proc.stdin.write("\n")
        proc.stdin.flush()
        assert proc.wait(timeout=5) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
