"""Decode Linux SocketCAN error frames (include/uapi/linux/can/error.h).

A real controller (e.g. a CANable / PEAK adapter on the bus) reports bus
problems as error frames when CAN_RAW_ERR_FILTER is set (python-can does
that). This turns the raw class/detail bytes into readable text and tracks
the controller's fault-confinement state.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# can_id error classes
CAN_ERR_TX_TIMEOUT = 0x001
CAN_ERR_LOSTARB = 0x002
CAN_ERR_CRTL = 0x004
CAN_ERR_PROT = 0x008
CAN_ERR_TRX = 0x010
CAN_ERR_ACK = 0x020
CAN_ERR_BUSOFF = 0x040
CAN_ERR_BUSERROR = 0x080
CAN_ERR_RESTARTED = 0x100
CAN_ERR_CNT = 0x200

ERROR_CLASSES = {
    CAN_ERR_TX_TIMEOUT: "tx-timeout",
    CAN_ERR_LOSTARB: "lost-arbitration",
    CAN_ERR_CRTL: "controller",
    CAN_ERR_PROT: "protocol-violation",
    CAN_ERR_TRX: "transceiver",
    CAN_ERR_ACK: "no-ack",
    CAN_ERR_BUSOFF: "bus-off",
    CAN_ERR_BUSERROR: "bus-error",
    CAN_ERR_RESTARTED: "restarted",
    CAN_ERR_CNT: "counters",
}

# data[1]: controller status
CTRL_STATUS = {
    0x01: "rx-overflow",
    0x02: "tx-overflow",
    0x04: "rx-warning",
    0x08: "tx-warning",
    0x10: "rx-passive",
    0x20: "tx-passive",
    0x40: "back-to-error-active",
}

# data[2]: protocol violation type
PROT_TYPE = {
    0x01: "single-bit",
    0x02: "form",
    0x04: "stuff",
    0x08: "bit0 (could not send dominant)",
    0x10: "bit1 (could not send recessive)",
    0x20: "overload",
    0x40: "active-error-announcement",
    0x80: "during-tx",
}

# data[3]: protocol violation location (subset that matters in practice)
PROT_LOCATION = {
    0x03: "SOF",
    0x02: "ID28-21",
    0x06: "ID20-18",
    0x04: "SRTR",
    0x05: "IDE",
    0x07: "ID17-13",
    0x0F: "ID12-05",
    0x0E: "ID04-00",
    0x0C: "RTR",
    0x0D: "res1",
    0x09: "res0",
    0x0B: "DLC",
    0x0A: "DATA",
    0x08: "CRC",
    0x18: "CRC-delimiter",
    0x19: "ACK-slot",
    0x1B: "ACK-delimiter",
    0x1A: "EOF",
    0x12: "intermission",
}


@dataclass
class ErrorFrame:
    classes: list[str]
    ctrl: list[str] = field(default_factory=list)
    prot: list[str] = field(default_factory=list)
    location: str | None = None
    tec: int | None = None
    rec: int | None = None

    @property
    def bus_off(self) -> bool:
        return "bus-off" in self.classes

    def __str__(self) -> str:
        parts = [",".join(self.classes) or "unknown"]
        if self.ctrl:
            parts.append("ctrl=" + ",".join(self.ctrl))
        if self.prot:
            parts.append("prot=" + ",".join(self.prot))
        if self.location:
            parts.append("at=" + self.location)
        if self.tec is not None:
            parts.append(f"TEC={self.tec} REC={self.rec}")
        return " ".join(parts)


def _flags(value: int, table: dict[int, str]) -> list[str]:
    return [name for bit, name in table.items() if value & bit]


def decode_error_frame(err_class: int, data: bytes) -> ErrorFrame:
    d = bytes(data) + bytes(8 - len(data))
    ef = ErrorFrame(classes=_flags(err_class, ERROR_CLASSES))
    if err_class & CAN_ERR_CRTL:
        ef.ctrl = _flags(d[1], CTRL_STATUS)
    if err_class & CAN_ERR_PROT:
        ef.prot = _flags(d[2], PROT_TYPE)
        ef.location = PROT_LOCATION.get(d[3])
    if err_class & CAN_ERR_CNT:
        ef.tec, ef.rec = d[6], d[7]
    return ef


def fault_state(tec: int, rec: int) -> str:
    """ISO 11898-1 fault confinement from the error counters."""
    if tec > 255:
        return "bus-off"
    if tec >= 128 or rec >= 128:
        return "error-passive"
    if tec >= 96 or rec >= 96:
        return "error-warning"
    return "error-active"
