"""ISO 11898-1 fault confinement model (TEC/REC, error states, bus-off).

Used to work out, bit by bit, what the ECU's error counters should do in
the hardware fault tests (README case studies 1 and 4) before measuring
them on the board. It models the transmitter only; timing is counted in
bit times at the configured bit rate.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .wire import stuff, unstuffed_bits

ERROR_FLAG = 6
ERROR_DELIMITER = 8
INTERMISSION = 3
SUSPEND_TRANSMISSION = 8  # error-passive transmitter waits 8 extra bits
BUSOFF_RECOVERY_BITS = 128 * 11


def state_of(tec: int, rec: int = 0) -> str:
    if tec > 255:
        return "bus-off"
    if tec >= 128 or rec >= 128:
        return "error-passive"
    if tec >= 96 or rec >= 96:
        return "error-warning"
    return "error-active"


@dataclass
class Attempt:
    n: int
    t_ms: float
    tec: int
    state: str


@dataclass
class TxRun:
    attempts: list[Attempt] = field(default_factory=list)
    bus_off_at_ms: float | None = None

    def first(self, state: str) -> Attempt | None:
        return next((a for a in self.attempts if a.state == state), None)


def simulate_tx_errors(
    fault: str, can_id: int, data: bytes, bitrate: int = 125_000, max_attempts: int = 200
) -> TxRun:
    """Retransmit one frame that always fails.

    fault="ack":  nobody acknowledges (lone node). Error found at the ACK slot.
    fault="bit0": the node cannot drive the bus dominant (TX wire not connected to the bus).
                  Error found at SOF.
    """
    if fault == "ack":
        bits_to_error = len(stuff(unstuffed_bits(can_id, data))) + 2  # + CRC delim + ACK slot
    elif fault == "bit0":
        bits_to_error = 1
    else:
        raise ValueError("fault must be 'ack' or 'bit0'")

    run = TxRun()
    tec, bits = 0, 0
    for n in range(1, max_attempts + 1):
        passive = state_of(tec) == "error-passive"
        bits += bits_to_error + ERROR_FLAG + ERROR_DELIMITER + INTERMISSION
        if passive:
            bits += SUSPEND_TRANSMISSION
        # ACK error exception: an error-passive transmitter that sees no ACK
        # (and no dominant bit during its passive error flag) keeps its TEC.
        if not (fault == "ack" and passive):
            tec += 8
        t_ms = bits / bitrate * 1000
        run.attempts.append(Attempt(n, t_ms, tec, state_of(tec)))
        if tec > 255:
            run.bus_off_at_ms = t_ms
            break
    return run


def recovery_time_ms(bitrate: int = 125_000) -> float:
    """Minimum bus-off recovery time on an idle bus (128 x 11 recessive bits)."""
    return BUSOFF_RECOVERY_BITS / bitrate * 1000
