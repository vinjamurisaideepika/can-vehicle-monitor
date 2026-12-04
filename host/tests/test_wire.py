import random

import pytest

from canmon.wire import crc15, frame_bits, stuff, unstuffed_bits, worst_case_bits


def destuff(bits):
    out, run_bit, run_len, skip = [], None, 0, False
    for b in bits:
        if skip:
            assert b != run_bit, "stuff bit must be the complement"
            skip, run_bit, run_len = False, b, 1
            continue
        out.append(b)
        run_len = run_len + 1 if b == run_bit else 1
        run_bit = b
        if run_len == 5:
            skip = True
    return out


def test_crc_residue_is_zero():
    """Running the CRC over data + its own CRC must give 0 (receiver check)."""
    rng = random.Random(1)
    for _ in range(200):
        data = bytes(rng.randrange(256) for _ in range(rng.randrange(9)))
        bits = unstuffed_bits(rng.randrange(0x800), data)
        assert crc15(bits) == 0


def test_no_run_longer_than_five_after_stuffing():
    rng = random.Random(2)
    for _ in range(500):
        data = bytes(rng.choice([0x00, 0xFF, rng.randrange(256)]) for _ in range(8))
        s = stuff(unstuffed_bits(rng.randrange(0x800), data))
        run = max(
            len(r) for r in "".join(map(str, s)).replace("01", "0 1").replace("10", "1 0").split()
        )
        assert run <= 5


def test_destuff_roundtrip():
    rng = random.Random(3)
    for _ in range(500):
        raw = unstuffed_bits(rng.randrange(0x800), bytes(rng.randrange(256) for _ in range(8)))
        assert destuff(stuff(raw)) == raw


@pytest.mark.parametrize("dlc", range(9))
def test_frame_length_within_bounds(dlc):
    rng = random.Random(dlc)
    for _ in range(300):
        n = frame_bits(rng.randrange(0x800), bytes(rng.randrange(256) for _ in range(dlc)))
        assert 47 + 8 * dlc <= n <= worst_case_bits(dlc)


def test_known_worst_case_8_bytes():
    assert worst_case_bits(8) == 135  # textbook value for an 8-byte 11-bit frame
    assert worst_case_bits(8, extended=True) == 160


def test_all_zero_frame_is_heavily_stuffed():
    # ID 0 + zero data: long dominant runs -> many stuff bits
    assert frame_bits(0x000, bytes(8)) - (47 + 64) >= 15
