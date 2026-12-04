"""The bus monitor: everything the dashboard node checks, plus what a
developer wants to see while debugging.

It is transport-agnostic: feed it python-can ``Message`` objects from a
SocketCAN socket, a candump log or the serial bridge, and call ``poll()``
regularly so timeouts are noticed even when nothing arrives.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

import can

from . import protocol
from .database import VehicleDatabase
from .errorframes import ErrorFrame, decode_error_frame, fault_state
from .wire import frame_bits

INFO, WARN, ERROR = "INFO", "WARN", "ERROR"


@dataclass
class Event:
    t: float
    severity: str
    kind: str
    can_id: int | None
    text: str

    def __str__(self) -> str:
        ident = f"0x{self.can_id:03X} " if self.can_id is not None else ""
        return f"{self.t:12.3f} {self.severity:<5} {self.kind:<15} {ident}{self.text}"


@dataclass
class MessageStats:
    name: str
    cycle_ms: int | None
    count: int = 0
    e2e_errors: int = 0  # bad checksum or wrong DLC -> frame rejected
    lost: int = 0  # frames missing according to the rolling counter
    repeated: int = 0  # counter did not move (frozen / duplicated frame)
    timeouts: int = 0
    first_t: float | None = None
    last_t: float | None = None
    last_counter: int | None = None
    rejected_since_good: int = 0  # rejected frames since the last valid one
    timed_out: bool = False
    signals: dict[str, float | int] = field(default_factory=dict)
    # inter-arrival statistics (Welford), in seconds
    _n: int = 0
    _mean: float = 0.0
    _m2: float = 0.0
    period_min: float = math.inf
    period_max: float = 0.0

    def add_period(self, dt: float) -> None:
        self._n += 1
        delta = dt - self._mean
        self._mean += delta / self._n
        self._m2 += delta * (dt - self._mean)
        self.period_min = min(self.period_min, dt)
        self.period_max = max(self.period_max, dt)

    @property
    def period_mean_ms(self) -> float | None:
        return self._mean * 1000 if self._n else None

    @property
    def period_std_ms(self) -> float | None:
        return math.sqrt(self._m2 / (self._n - 1)) * 1000 if self._n > 1 else None


class BusMonitor:
    def __init__(
        self,
        db: VehicleDatabase | None = None,
        bitrate: int = 125_000,
        load_window_s: float = 1.0,
        on_event: Callable[[Event], None] | None = None,
        error_frame_holdoff_s: float = 1.0,
        ignore_ids: set[int] | frozenset[int] = frozenset(),
    ):
        self.db = db or VehicleDatabase()
        self.bitrate = bitrate
        self.load_window_s = load_window_s
        self.on_event = on_event
        self.error_frame_holdoff_s = error_frame_holdoff_s

        # ignore_ids: e.g. the node you listen through does not receive its own frames
        self.ignore_ids = frozenset(ignore_ids)
        self.stats: dict[int, MessageStats] = {
            fid: MessageStats(info.name, info.cycle_ms)
            for fid, info in self.db.messages.items()
            if fid not in self.ignore_ids
        }
        self.unknown_ids: dict[int, int] = {}
        self.events: deque[Event] = deque(maxlen=2000)
        self.event_counts: dict[str, int] = {}
        self.dash_warnings: int | None = None

        self.error_frames = 0
        self.last_error: ErrorFrame | None = None
        self._last_error_text = ""
        self._last_error_t = -math.inf
        self.tec: int | None = None
        self.rec: int | None = None
        self.controller_state = "unknown"

        self._load: deque[tuple[float, int]] = deque()
        self._load_bits = 0
        self.peak_load = 0.0
        self.total_frames = 0
        self.now = 0.0

    # ------------------------------------------------------------ events
    def _emit(self, out: list[Event], t: float, sev: str, kind: str, cid: int | None, text: str):
        ev = Event(t, sev, kind, cid, text)
        self.events.append(ev)
        self.event_counts[kind] = self.event_counts.get(kind, 0) + 1
        out.append(ev)
        if self.on_event:
            self.on_event(ev)

    # ---------------------------------------------------------- bus load
    def _account_load(self, t: float, msg: can.Message) -> None:
        if msg.is_error_frame:
            return
        bits = frame_bits(
            msg.arbitration_id,
            bytes(msg.data),
            extended=msg.is_extended_id,
            rtr=msg.is_remote_frame,
        )
        self._load.append((t, bits))
        self._load_bits += bits
        self._trim_load(t)
        self.peak_load = max(self.peak_load, self.bus_load())

    def _trim_load(self, now: float) -> None:
        while self._load and self._load[0][0] <= now - self.load_window_s:
            self._load_bits -= self._load.popleft()[1]

    def bus_load(self, now: float | None = None) -> float:
        """Fraction of the bus capacity used during the last window (0..1)."""
        if now is not None:
            self._trim_load(now)
        return self._load_bits / (self.bitrate * self.load_window_s)

    # ---------------------------------------------------------- frames in
    def process(self, msg: can.Message) -> list[Event]:
        out: list[Event] = []
        t = msg.timestamp
        out += self.poll(t)
        self.total_frames += 1
        self._account_load(t, msg)

        if msg.is_error_frame:
            self._handle_error_frame(t, msg, out)
            return out

        cid = msg.arbitration_id
        if cid in self.ignore_ids:
            return out
        st = self.stats.get(cid)
        if st is None or msg.is_extended_id:
            n = self.unknown_ids.get(cid, 0)
            self.unknown_ids[cid] = n + 1
            if n == 0:
                self._emit(out, t, WARN, "UNKNOWN_ID", cid, "ID not in the DBC")
            return out

        data = bytes(msg.data)
        if st.count == 0:
            self._emit(out, t, INFO, "FIRST_SEEN", cid, st.name)
        st.count += 1

        # timing (also for rejected frames: they were on the bus)
        if st.timed_out:
            gap_ms = (t - st.last_t) * 1000 if st.last_t is not None else 0.0
            st.timed_out = False
            st.last_counter = None  # counter restarts are expected after a gap
            st.rejected_since_good = 0
            self._emit(out, t, INFO, "RECOVERED", cid, f"{st.name} back after {gap_ms:.0f} ms")
        elif st.last_t is not None:
            st.add_period(t - st.last_t)
        if st.first_t is None:
            st.first_t = t
        st.last_t = t

        # E2E: DLC + checksum -> reject the frame like the dashboard does
        info = self.db.info(cid)
        if info and len(data) != info.length:
            st.e2e_errors += 1
            st.rejected_since_good += 1
            self._emit(
                out, t, ERROR, "BAD_DLC", cid, f"{st.name} DLC {len(data)}, DBC says {info.length}"
            )
            return out
        if cid in protocol.E2E_PROTECTED_IDS and not protocol.checksum_ok(cid, data):
            st.e2e_errors += 1
            st.rejected_since_good += 1
            self._emit(
                out,
                t,
                ERROR,
                "CHECKSUM",
                cid,
                f"{st.name} checksum 0x{data[7]:02X}, "
                f"expected 0x{protocol.checksum(cid, data):02X}",
            )
            return out

        if cid in protocol.E2E_PROTECTED_IDS:
            ctr = protocol.counter_of(data)
            if st.last_counter is not None:
                # Frames we rejected above were on the bus, so they explain
                # part of the counter gap: they are corrupted, not lost.
                # (A rejected frame may also be a foreign one sent under this
                # ID - then it explains nothing, hence the max(0, ...).)
                delta = protocol.counter_delta(st.last_counter, ctr)
                missing = max(0, delta - 1 - st.rejected_since_good)
                if delta == 0 and st.rejected_since_good == 0:
                    st.repeated += 1
                    self._emit(
                        out, t, WARN, "COUNTER_REPEAT", cid, f"{st.name} counter stuck at {ctr}"
                    )
                elif missing:
                    st.lost += missing
                    self._emit(
                        out,
                        t,
                        WARN,
                        "COUNTER_JUMP",
                        cid,
                        f"{st.name} counter {st.last_counter} -> {ctr} ({missing} frame(s) lost)",
                    )
            st.last_counter = ctr
            st.rejected_since_good = 0

        st.signals = self.db.decode(cid, data)

        if cid == protocol.CAN_ID_DASH_STATUS:
            w = int(st.signals.get("Warnings", 0))
            if w != self.dash_warnings:
                names = protocol.warning_names(w) or ["none"]
                self._emit(out, t, WARN if w else INFO, "DASH_WARNINGS", cid, " ".join(names))
                self.dash_warnings = w
        return out

    def _handle_error_frame(self, t: float, msg: can.Message, out: list[Event]) -> None:
        self.error_frames += 1
        ef = decode_error_frame(msg.arbitration_id, bytes(msg.data))
        self.last_error = ef
        if ef.tec is not None:
            self.tec, self.rec = ef.tec, ef.rec
            self.controller_state = fault_state(ef.tec, ef.rec)
        if ef.bus_off:
            self.controller_state = "bus-off"
        elif "restarted" in ef.classes or "back-to-error-active" in ef.ctrl:
            self.controller_state = "error-active"
        # A missing ACK produces one error frame per retransmission (~1 kHz).
        # Log each new kind of error, repeats only once per hold-off period.
        text = str(ef)
        if text != self._last_error_text or t - self._last_error_t >= self.error_frame_holdoff_s:
            self._emit(out, t, ERROR, "ERROR_FRAME", None, f"{text} (total {self.error_frames})")
            self._last_error_text, self._last_error_t = text, t

    # ---------------------------------------------------------- time based
    def poll(self, now: float) -> list[Event]:
        """Check cycle-time supervision. Call at least every ~50 ms."""
        out: list[Event] = []
        self.now = max(self.now, now)
        for cid, st in self.stats.items():
            if st.cycle_ms is None or st.last_t is None or st.timed_out:
                continue
            limit = st.cycle_ms / 1000 * protocol.CAN_TIMEOUT_PERIODS
            if now - st.last_t > limit:
                st.timed_out = True
                st.timeouts += 1
                self._emit(
                    out,
                    now,
                    ERROR,
                    "TIMEOUT",
                    cid,
                    f"{st.name} missing for > {limit * 1000:.0f} ms "
                    f"({protocol.CAN_TIMEOUT_PERIODS} periods)",
                )
        return out

    # ------------------------------------------------------------- report
    def healthy(self) -> bool:
        bad = ("CHECKSUM", "BAD_DLC", "TIMEOUT", "COUNTER_JUMP", "COUNTER_REPEAT", "ERROR_FRAME")
        return not any(self.event_counts.get(k) for k in bad)

    def summary(self) -> str:
        lines = [
            f"{'ID':<6}{'name':<15}{'frames':>7}{'cycle':>7}{'mean':>8}{'std':>7}"
            f"{'min':>7}{'max':>8}{'e2e':>5}{'lost':>5}{'rep':>5}{'t/o':>5}",
        ]
        for cid, st in sorted(self.stats.items()):
            mean = st.period_mean_ms
            std = st.period_std_ms
            lines.append(
                f"0x{cid:03X} {st.name:<15}{st.count:>7}"
                f"{(str(st.cycle_ms) if st.cycle_ms else '-'):>7}"
                f"{(f'{mean:.1f}' if mean is not None else '-'):>8}"
                f"{(f'{std:.1f}' if std is not None else '-'):>7}"
                f"{(f'{st.period_min * 1000:.0f}' if st.period_min != math.inf else '-'):>7}"
                f"{(f'{st.period_max * 1000:.0f}' if st.period_max else '-'):>8}"
                f"{st.e2e_errors:>5}{st.lost:>5}{st.repeated:>5}{st.timeouts:>5}"
            )
        for cid, n in sorted(self.unknown_ids.items()):
            lines.append(f"0x{cid:03X} {'(not in DBC)':<15}{n:>7}")
        lines.append(
            f"frames={self.total_frames} error_frames={self.error_frames} "
            f"peak_load={self.peak_load * 100:.1f}% @ {self.bitrate // 1000} kbit/s"
        )
        if self.tec is not None:
            lines.append(f"controller {self.controller_state} TEC={self.tec} REC={self.rec}")
        counts = ", ".join(f"{k}={v}" for k, v in sorted(self.event_counts.items()))
        lines.append(f"events: {counts or 'none'}")
        lines.append("verdict: " + ("OK" if self.healthy() else "PROBLEMS FOUND"))
        return "\n".join(lines)
