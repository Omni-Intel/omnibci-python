"""Raw, CRC-protected frames and native batch buffers."""

import binascii

import omnibci as o


def esp32_frame(seq=0, values=(0, 1, -1, 8388607, -8388608, 42, -42, 1234), valid=True):
    data = bytearray(48)
    data[:4] = bytes([0xA5, 0x5A, 1, 1])
    data[4:8] = seq.to_bytes(4, "little")
    data[12:15] = b"\xc0\x00\x01"
    data[15] = 3 if valid else 0
    for channel, value in enumerate(values):
        data[16 + 3 * channel : 19 + 3 * channel] = (value & 0xFFFFFF).to_bytes(
            3, "big"
        )
    data[43] = 1
    data[46:] = binascii.crc_hqx(data[:46], 0xFFFF).to_bytes(2, "little")
    return bytes(data)


def wire(sequences):
    return o._native.decode_frames(
        b"".join(esp32_frame(s) for s in sequences), [24] * 8
    )


def stm32_frame(sequence=0, rate_code=0):
    data = bytearray(128)
    data[:4] = b"\xa5\x5a\x03\x01"
    data[4:8] = sequence.to_bytes(4, "little")
    data[12:24] = b"\xc0\x00\x01" * 4
    data[24] = 3
    values = [0, 1, -1, 8388607, -8388608, 42, -42, 1234] * 4
    for i, value in enumerate(values):
        data[25 + 3 * i : 28 + 3 * i] = (value & 0xFFFFFF).to_bytes(3, "big")
    data[124] = rate_code
    data[125] = 4
    data[126:] = binascii.crc_hqx(data[:126], 0xFFFF).to_bytes(2, "little")
    return bytes(data)
