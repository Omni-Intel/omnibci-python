"""Linux PTY round trips through the installed wheel, including the Rust USB worker."""

import math
import os
import select
import struct
import sys
from binascii import crc_hqx
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from functools import reduce
from operator import xor
from threading import Event

import omnibci as o
import pytest

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux pseudo-terminal")


def with_crc(body):
    return body + struct.pack("<H", crc_hqx(body, 0xFFFF))


def with_xor(body):
    return body + bytes([reduce(xor, body)])


def firmware_reply(request, exited, restored):
    assert all(0x80 <= b <= 0x8F for b in request[1:])
    frame = b"\xb0" + bytes(
        ((hi & 15) << 4) | (lo & 15)
        for hi, lo in zip(request[1::2], request[2::2], strict=True)
    )
    assert frame == with_crc(frame[:30])
    op = frame[2]
    scan_id, mask = struct.unpack_from("<II", frame, 4)
    page = struct.unpack_from("<I", frame, 20)[0]
    reply = bytearray(36)
    reply[:3] = bytes([0xB2, 1, op])
    if op == 6:  # Page 0 latches the corresponding metadata on page 2.
        if page == 0:
            struct.pack_into("<16H", reply, 4, 2236, 0xFFFE, 0xFFFF, *([0xFFFE] * 13))
        else:
            assert page == 2
            struct.pack_into("<HBBIIIII", reply, 4, 1, 0, 1, 1000, 4, 4, 0, 3)
    else:
        struct.pack_into("<II", reply, 8, scan_id or 42, 5)
        if op == 7:
            reply[4], reply[6] = 20, 1
        elif op == 8:
            reply[4], reply[6] = 24, 1
        elif op == 3 and scan_id:
            if exited:
                reply[6] = 12 if restored else 4
            else:
                reply[4], reply[6], reply[16] = 23, 0x13, 3
                reply[28:35] = bytes([4, 2, 1, 0, 1, 0, 7])
        else:
            assert op == 3 and not scan_id
    return (op, scan_id, mask, page), with_crc(reply)


def eeg_window():
    # 250 samples of a 31.25 Hz carrier at gain 24. No physical device is used.
    for seq in range(250):
        frame = bytearray(46)
        struct.pack_into("<4sII", frame, 0, b"\xa5\x5a\x01\x01", seq, 4000 * seq)
        frame[15] = 3
        counts = round(10_000 * math.sin(math.pi * seq / 4))
        frame[16:19] = counts.to_bytes(3, "big", signed=True)
        yield with_crc(frame)


@contextmanager
def serial_peer(version, *, restored=True, respond=firmware_reply):
    master, slave = os.openpty()
    done = Event()
    commands = []

    def serve():
        bias = 0x35
        exited = False
        while not done.is_set():
            if not select.select([master], [], [], 0.05)[0]:
                continue
            cmd = os.read(master, 1)
            size = {b"\xb0": 63, b"\xa5": 13, b"\xa9": 2}.get(cmd, 1)
            while len(cmd) < size:
                assert select.select([master], [], [], 2)[0], (
                    "incomplete serial request"
                )
                cmd += os.read(master, size - len(cmd))
            if cmd == b"v":
                os.write(
                    master,
                    f"OMNIBCI_INFO firmware={version};hardware=ESP32-C3+ADS1299;protocol=serial-v1;board=v1\r\n".encode(),
                )
            elif cmd == b"c":
                os.write(
                    master,
                    with_xor(bytes([0xBC, 67, 1, 0, 0, 255, bias, 0, *([24] * 8), 1])),
                )
            elif cmd[0] == 0xB0:
                info, reply = respond(cmd, exited, restored)
                commands.append(info)
                exited |= info[0] == 8
                os.write(master, reply[:12])
                os.write(master, reply[12:])
            elif cmd[0] == 0xA5:
                bias = cmd[3]
                commands.append(("bias", bias))
            elif cmd[0] == 0xA9:
                mask = cmd[1]
                commands.append(("loff", mask))
                os.write(
                    master,
                    with_xor(
                        bytes(
                            [
                                0xBC,
                                0xA9,
                                mask,
                                mask,
                                mask,
                                0,
                                2 if mask else 0,
                                0,
                                0,
                                1,
                                255,
                            ]
                        )
                    ),
                )
            elif cmd == b"b":
                for frame in eeg_window():
                    os.write(master, frame)
            else:
                assert cmd in (b"n", b"s", b"h", b"l")

    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            peer = pool.submit(serve)
            try:
                yield f"serial://{os.ttyname(slave)}", commands
            finally:
                done.set()
                peer.result(timeout=5)
    finally:
        os.close(slave)
        os.close(master)


@pytest.mark.parametrize("restored", [True, False])
def test_esp32_v0263_firmware_serial_scan_isolated_until_exit(restored):
    with serial_peer("V0.26.3", restored=restored) as (endpoint, commands):
        with o.Board.connect(endpoint, timeout=5) as board:
            if restored:
                result = board.scan_impedance_esp32(mask=5, timeout=4)
                assert result.values_kohm[0] == pytest.approx(19.29, abs=0.01)
                assert result.values_kohm[2] is None
                assert result.clipped_mask == result.open_mask == 4
                assert board.get_config().bias_mask == 0x35
                assert board.snapshot.state == "ready"
            else:
                with pytest.raises(o.TransportError, match="restore unconfirmed"):
                    board.scan_impedance_esp32(mask=5, timeout=4)
                with pytest.raises(o.DisconnectedError):
                    board.start()
    assert [op for op, *_ in commands] == [3, 7, 3, 6, 6, 8, 3]
    assert commands[0][1] == 0 and commands[1][2] == 5
    assert commands[1][1] != 0
    assert {cmd[1] for cmd in commands[1:]} == {commands[1][1]}
    assert [cmd[3] for cmd in commands[3:5]] == [0, 2]


def test_esp32_v0262_serial_scan_uses_a9_and_restores_bias():
    with serial_peer("V0.26.2") as (endpoint, commands):
        with o.Board.connect(endpoint, timeout=5) as board:
            result = board.scan_impedance_esp32(
                mask=1, window_seconds=1, settle_samples=0, timeout=4
            )
            assert result.values_kohm[0] == pytest.approx(19.28, abs=0.05)
            assert board.snapshot.state == "ready"
            assert board.get_config().bias_mask == 0x35
    assert commands == [("bias", 0), ("loff", 1), ("loff", 0), ("bias", 0x35)]


def test_esp32_scan_timeout_cannot_return_before_exit_fault_is_published():
    def stalled(request, exited, restored):
        info, reply = firmware_reply(request, exited, restored)
        op, scan_id, _, _ = info
        if op == 3 and scan_id:
            # No complete round before the scan deadline. After EXIT, keep
            # reporting EXITING until the independent restore deadline expires.
            body = bytearray(reply[:-2])
            body[4], body[6], body[16] = 24 if exited else 22, 1, 0
            body[28:35] = bytes([5 if exited else 3, 0, 0, 0, 0, 0, 1])
            reply = with_crc(body)
        return info, reply

    with serial_peer("V0.26.3", respond=stalled) as (endpoint, commands):
        with o.Board.connect(endpoint, timeout=5) as board:
            with pytest.raises(o.DeviceTimeoutError) as caught:
                board.scan_impedance_esp32(mask=5, timeout=0.3)
            assert any("session closed" in note for note in caught.value.__notes__)
            with pytest.raises(o.DisconnectedError):
                board.start()
    ops = [cmd[0] for cmd in commands]
    assert ops.count(8) == 1
    assert set(ops) == {3, 7, 8}
