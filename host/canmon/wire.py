"""What a frame really costs on the wire.

The bit count of a classic CAN frame depends on its content because of bit
stuffing (after 5 equal bits the transmitter inserts one opposite bit).
To estimate bus load honestly - and to compare with a logic-analyser
capture - we build the actual bit stream, compute the CRC-15 and count the
stuff bits.
"""

from __future__ import annotations

CRC15_POLY = 0x4599  # x^15 + x^14 + x^10 + x^8 + x^7 + x^4 + x^3 + 1

#: CRC delimiter, ACK slot, ACK delimiter, 7 bit EOF, 3 bit intermission
TRAILER_BITS = 1 + 1 + 1 + 7 + 3


def _bits(value: int, width: int) -> list[int]:
    return [(value >> (width - 1 - i)) & 1 for i in range(width)]


def crc15(bits: list[int]) -> int:
    crc = 0
    for b in bits:
        nxt = b ^ ((crc >> 14) & 1)
        crc = (crc << 1) & 0x7FFF
        if nxt:
            crc ^= CRC15_POLY
    return crc


def unstuffed_bits(
    can_id: int, data: bytes, extended: bool = False, rtr: bool = False
) -> list[int]:
    """SOF .. CRC (the part that is bit-stuffed), without stuff bits."""
    dlc = len(data)
    if extended:
        head = (
            [0]
            + _bits(can_id >> 18, 11)
            + [1, 1]  # SRR, IDE
            + _bits(can_id & 0x3FFFF, 18)
            + [int(rtr), 0, 0]  # RTR, r1, r0
        )
    else:
        head = [0] + _bits(can_id, 11) + [int(rtr), 0, 0]  # SOF, ID, RTR, IDE, r0
    bits = head + _bits(dlc, 4)
    if not rtr:
        for byte in data:
            bits += _bits(byte, 8)
    return bits + _bits(crc15(bits), 15)


def stuff(bits: list[int]) -> list[int]:
    out: list[int] = []
    run_bit, run_len = None, 0
    for b in bits:
        out.append(b)
        if b == run_bit:
            run_len += 1
        else:
            run_bit, run_len = b, 1
        if run_len == 5:
            out.append(1 - b)
            run_bit, run_len = 1 - b, 1
    return out


def frame_bits(can_id: int, data: bytes, extended: bool = False, rtr: bool = False) -> int:
    """Total bit times of one frame including stuff bits and the 3-bit intermission."""
    return len(stuff(unstuffed_bits(can_id, data, extended, rtr))) + TRAILER_BITS


def worst_case_bits(dlc: int, extended: bool = False) -> int:
    """Upper bound used in schedulability analysis (Davis et al. 2007)."""
    g = 54 if extended else 34
    return g + 8 * dlc + 13 + (g + 8 * dlc - 1) // 4
