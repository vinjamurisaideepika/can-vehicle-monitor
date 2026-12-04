"""Python mirror of firmware/common/can_messages.h.

Only the parts that are *not* in the DBC live here: the E2E checksum,
the rolling counter rule and the dashboard warning bits. The unit tests
compile the C header and compare both implementations byte for byte.
"""

from __future__ import annotations

CAN_ID_ENGINE_STATUS = 0x0C0
CAN_ID_DASH_STATUS = 0x2A0
CAN_ID_BODY_STATUS = 0x3C0

#: A message counts as lost after this many missing periods (same as firmware).
CAN_TIMEOUT_PERIODS = 5

#: byte 6, bits 0-3 of every frame
COUNTER_BYTE = 6
COUNTER_MASK = 0x0F
#: byte 7 of every frame
CHECKSUM_BYTE = 7

DASH_WARNINGS = {
    0x01: "OVERHEAT",
    0x02: "OVERSPEED",
    0x04: "LOW_FUEL",
    0x08: "LOW_BATT",
    0x10: "ENGINE_TIMEOUT",
    0x20: "BODY_TIMEOUT",
    0x40: "E2E_ERROR",
    0x80: "CHECK_ENGINE",
}

#: Messages that carry counter + checksum
E2E_PROTECTED_IDS = frozenset({CAN_ID_ENGINE_STATUS, CAN_ID_DASH_STATUS, CAN_ID_BODY_STATUS})


def checksum(can_id: int, data: bytes | bytearray) -> int:
    """0xFF XOR (ID low + ID high + data[0..6]) mod 256 - includes the ID on purpose."""
    s = (can_id & 0xFF) + (can_id >> 8)
    s += sum(data[:7])
    return (s & 0xFF) ^ 0xFF


def checksum_ok(can_id: int, data: bytes | bytearray) -> bool:
    return len(data) == 8 and checksum(can_id, data) == data[CHECKSUM_BYTE]


def counter_of(data: bytes | bytearray) -> int:
    return data[COUNTER_BYTE] & COUNTER_MASK


def counter_ok(prev: int, now: int) -> bool:
    return ((prev + 1) & COUNTER_MASK) == (now & COUNTER_MASK)


def counter_delta(prev: int, now: int) -> int:
    """How far the counter moved (1 = normal, 0 = repeated/frozen, n>1 = n-1 frames lost)."""
    return (now - prev) & COUNTER_MASK


def seal(can_id: int, data: bytes | bytearray, counter: int) -> bytearray:
    """Write the rolling counter and the checksum into an 8-byte payload."""
    out = bytearray(data)
    out[COUNTER_BYTE] = (out[COUNTER_BYTE] & ~COUNTER_MASK & 0xFF) | (counter & COUNTER_MASK)
    out[CHECKSUM_BYTE] = checksum(can_id, out)
    return out


def warning_names(flags: int) -> list[str]:
    return [name for bit, name in DASH_WARNINGS.items() if flags & bit]
