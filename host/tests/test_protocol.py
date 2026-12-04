"""The firmware header, the DBC and the Python mirror must agree byte for byte.

The C side is compiled from firmware/common/can_messages.h, so a layout
change that is not made in all three places fails here.
"""

import shutil
import subprocess
from pathlib import Path

import pytest

from canmon import protocol

ROOT = Path(__file__).resolve().parents[2]
HEADER_DIR = ROOT / "firmware" / "common"


@pytest.fixture(scope="module")
def c_vectors(tmp_path_factory):
    cc = shutil.which("cc") or shutil.which("gcc")
    if cc is None:
        pytest.skip("no C compiler")
    exe = tmp_path_factory.mktemp("c") / "c_vectors"
    src = Path(__file__).with_name("c_vectors.c")
    subprocess.run(
        [cc, "-std=c11", "-Wall", "-Werror", f"-I{HEADER_DIR}", str(src), "-o", str(exe)],
        check=True,
    )
    out = subprocess.run([str(exe)], check=True, capture_output=True, text=True).stdout
    rows = []
    for line in out.splitlines():
        cid, data, *vals = line.split()
        rows.append((int(cid, 16), bytes.fromhex(data), [int(v) for v in vals]))
    return rows


def test_c_frames_pass_python_checksum(c_vectors):
    for cid, data, _ in c_vectors:
        assert protocol.checksum_ok(cid, data), f"0x{cid:03X} {data.hex()}"


def test_dbc_decodes_c_frames(c_vectors, db):
    for cid, data, v in c_vectors:
        sig = db.decode(cid, data)
        if cid == protocol.CAN_ID_ENGINE_STATUS:
            got = [
                sig["RPM"],
                sig["Speed"],
                sig["CoolantTemp"],
                sig["Throttle"],
                sig["Gear"],
                sig["CheckEngine"],
                sig["Counter"],
            ]
            assert got == v
        elif cid == protocol.CAN_ID_BODY_STATUS:
            got = [
                round(sig["Battery"] * 1000),
                sig["Fuel"],
                sig["Ignition"],
                sig["DoorOpen"],
                sig["BeltFastened"],
                sig["Counter"],
            ]
            assert got == v
        else:
            assert [sig["Warnings"], sig["RxOk"], sig["RxRejected"], sig["Counter"]] == v


def test_dbc_encode_plus_seal_equals_c_pack(c_vectors, db):
    """What the simulator sends is bit-identical to what the firmware sends."""
    for cid, data, _ in c_vectors:
        sig = db.decode(cid, data)
        counter = sig["Counter"]
        raw = db.encode(cid, {**sig, "Counter": 0, "Checksum": 0})
        assert bytes(protocol.seal(cid, raw, counter)) == data


def test_checksum_includes_the_id():
    data = protocol.seal(protocol.CAN_ID_ENGINE_STATUS, bytes(8), 3)
    assert protocol.checksum_ok(protocol.CAN_ID_ENGINE_STATUS, data)
    assert not protocol.checksum_ok(protocol.CAN_ID_BODY_STATUS, data)


def test_every_single_bit_flip_is_detected():
    data = protocol.seal(protocol.CAN_ID_DASH_STATUS, bytes([0x81, 200, 3, 0, 0, 0, 0, 0]), 4)
    for byte in range(8):
        for bit in range(8):
            bad = bytearray(data)
            bad[byte] ^= 1 << bit
            assert not protocol.checksum_ok(protocol.CAN_ID_DASH_STATUS, bad)


@pytest.mark.parametrize(
    "prev,now,delta", [(0, 1, 1), (15, 0, 1), (3, 3, 0), (3, 6, 3), (14, 2, 4)]
)
def test_counter_delta(prev, now, delta):
    assert protocol.counter_delta(prev, now) == delta
    assert protocol.counter_ok(prev, now) == (delta == 1)


def test_dbc_cycle_times_match_header(db):
    header = (HEADER_DIR / "can_messages.h").read_text()
    for name, cid in (("ENGINE", 0x0C0), ("DASH", 0x2A0), ("BODY", 0x3C0)):
        line = next(ln for ln in header.splitlines() if f"CAN_PERIOD_{name}_MS" in ln)
        assert db.info(cid).cycle_ms == int(line.split()[2].rstrip("u"))
