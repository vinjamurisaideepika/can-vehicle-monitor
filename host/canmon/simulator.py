"""Two-node simulator, so the whole system runs on a laptop with vcan0.

* ``EngineEcuNode`` - port of firmware/stm32_engine_ecu vehicle_sim.c (same
  integer model) that sends ENGINE_STATUS / BODY_STATUS.
* ``DashboardNode`` - port of the ESP32-S3 sketch's checks: validates E2E,
  supervises timeouts and answers with DASH_STATUS.

Payloads are encoded from the DBC (so a wrong DBC shows up immediately),
then sealed with counter + checksum by ``protocol.seal``.

Faults can be scheduled to reproduce the debugging scenarios in the README:

    crc        corrupt the checksum of ENGINE_STATUS
    counter    freeze the rolling counter
    mute       ECU stops transmitting (dashboard reports ENGINE/BODY timeout)
    dlc        send ENGINE_STATUS with DLC 6
    wrongid    send the engine payload under the BODY_STATUS ID
    jitter     delay ENGINE_STATUS randomly by up to 3 periods
    babble     a "babbling idiot" floods ID 0x000 (highest priority)
    dashoff    the dashboard node goes silent
"""

from __future__ import annotations

import random
import time
from collections.abc import Iterable
from dataclasses import dataclass

import can

from . import protocol
from .database import VehicleDatabase

FAULT_KINDS = ("crc", "counter", "mute", "dlc", "wrongid", "jitter", "babble", "dashoff")


@dataclass
class Fault:
    kind: str
    start_s: float
    duration_s: float = 1.0

    def active(self, t: float) -> bool:
        return self.start_s <= t < self.start_s + self.duration_s

    @classmethod
    def parse(cls, spec: str) -> Fault:
        """``kind@start[+duration]`` in seconds, e.g. ``crc@5`` or ``mute@10+3``."""
        try:
            kind, rest = spec.split("@", 1)
            start, _, dur = rest.partition("+")
            fault = cls(kind.strip(), float(start), float(dur) if dur else 1.0)
        except ValueError as exc:
            raise ValueError(f"bad fault spec {spec!r}, expected kind@start[+duration]") from exc
        if fault.kind not in FAULT_KINDS:
            raise ValueError(f"unknown fault {fault.kind!r}, choose from {', '.join(FAULT_KINDS)}")
        return fault


# ------------------------------------------------------------------ model
class VehicleModel:
    """Integer port of vehicle_sim.c - stepped every 100 ms."""

    RPM_PER_KMH = (0, 120, 70, 48, 37, 30, 25)
    MODES = ("idle", "accel", "cruise", "brake")

    def __init__(self, seed: int = 12345):
        self.mode = "idle"
        self.speed_d = 0  # 0.1 km/h
        self.coolant_c = 2000  # 0.01 C
        self.fuel_c = 3500  # 0.01 %
        self.rpm = 800
        self.gear = 0
        self.throttle = 0
        self.door_open = False
        self._rng = random.Random(seed)

    def _noise(self, amp: int) -> int:
        return self._rng.randint(-amp, amp)

    @staticmethod
    def gear_for_speed(kmh: int) -> int:
        for limit, gear in ((15, 1), (30, 2), (50, 3), (70, 4), (95, 5)):
            if kmh < limit:
                return gear
        return 6

    def step_100ms(self) -> None:
        if self.mode == "accel":
            self.speed_d += 15
            self.throttle = 70
        elif self.mode == "cruise":
            self.throttle = 25
        elif self.mode == "brake":
            self.speed_d -= 30
            self.throttle = 0
        else:
            self.speed_d -= 3
            self.throttle = 0
        self.speed_d = max(0, min(1800, self.speed_d))

        kmh = self.speed_d // 10
        if kmh == 0 and self.mode != "accel":
            self.gear = 0
            self.rpm = 800 + self._noise(20)
        else:
            self.gear = self.gear_for_speed(kmh)
            self.rpm = max(900, min(6500, kmh * self.RPM_PER_KMH[self.gear] + self._noise(30)))

        heavy_load = self.mode == "accel" and kmh > 100
        target = 11200 if heavy_load else 9000
        self.coolant_c += int((target - self.coolant_c) / 100)  # C truncates toward zero
        self.fuel_c = max(0, self.fuel_c - (1 + self.throttle // 10))

    def engine_signals(self) -> dict[str, int]:
        return {
            "RPM": self.rpm,
            "Speed": self.speed_d // 10,
            "CoolantTemp": int(self.coolant_c / 100),
            "Throttle": self.throttle,
            "Gear": self.gear,
            "CheckEngine": int(self.coolant_c > 11000),
        }

    def body_signals(self) -> dict[str, float | int]:
        return {
            "Battery": (14100 + self._noise(40)) / 1000,
            "Fuel": self.fuel_c // 100,
            "Ignition": 1,
            "DoorOpen": int(self.door_open),
            "BeltFastened": 1,
        }


#: (seconds, mode) - a lap that visits every warning the dashboard knows
DRIVE_CYCLE = (
    (3, "idle"),
    (60, "accel"),  # 0 -> 90 km/h, then > 100 km/h heats the engine
    (25, "cruise"),
    (20, "brake"),
)


def drive_cycle_mode(t: float) -> str:
    total = sum(d for d, _ in DRIVE_CYCLE)
    t %= total
    for dur, mode in DRIVE_CYCLE:
        if t < dur:
            return mode
        t -= dur
    return "idle"


# ------------------------------------------------------------------ nodes
class EngineEcuNode:
    def __init__(
        self,
        bus: can.BusABC,
        db: VehicleDatabase,
        faults: Iterable[Fault] = (),
        drive: str = "cycle",
        seed: int = 12345,
    ):
        self.bus = bus
        self.db = db
        self.faults = list(faults)
        self.drive = drive
        self.model = VehicleModel(seed)
        self.engine_counter = 0
        self.body_counter = 0
        self.sent = 0
        self._rng = random.Random(seed + 1)
        self._next_engine = 0.0
        self._next_body = 0.0
        self._next_babble = 0.0

    def fault(self, kind: str, t: float) -> bool:
        return any(f.kind == kind and f.active(t) for f in self.faults)

    def _send(self, can_id: int, data: bytes, t0: float, t: float) -> None:
        self.bus.send(
            can.Message(arbitration_id=can_id, data=data, is_extended_id=False, timestamp=t0 + t)
        )
        self.sent += 1

    def tick(self, t: float, t0: float = 0.0) -> None:
        """Run everything that is due at simulation time ``t`` (seconds)."""
        if self.drive == "cycle":
            self.model.mode = drive_cycle_mode(t)
        else:
            self.model.mode = self.drive

        if t >= self._next_engine:
            period = 0.1
            if self.fault("jitter", t):
                self._next_engine = t + period * self._rng.uniform(0.2, 3.0)
            else:
                self._next_engine += period
                if self._next_engine <= t:  # we fell behind (e.g. laptop suspended)
                    self._next_engine = t + period
            self.model.step_100ms()
            if not self.fault("counter", t):
                self.engine_counter = (self.engine_counter + 1) & 0x0F
            raw = self.db.encode(
                protocol.CAN_ID_ENGINE_STATUS,
                {**self.model.engine_signals(), "Counter": 0, "Checksum": 0},
            )
            data = protocol.seal(protocol.CAN_ID_ENGINE_STATUS, raw, self.engine_counter)
            if self.fault("crc", t):
                data[7] ^= 0x5A
            can_id = protocol.CAN_ID_ENGINE_STATUS
            if self.fault("wrongid", t):
                can_id = protocol.CAN_ID_BODY_STATUS
            if self.fault("dlc", t):
                data = data[:6]
            if not self.fault("mute", t):
                self._send(can_id, bytes(data), t0, t)

        if t >= self._next_body:
            self._next_body += 0.5
            self.body_counter = (self.body_counter + 1) & 0x0F
            raw = self.db.encode(
                protocol.CAN_ID_BODY_STATUS,
                {**self.model.body_signals(), "Counter": 0, "Checksum": 0},
            )
            data = protocol.seal(protocol.CAN_ID_BODY_STATUS, raw, self.body_counter)
            if not self.fault("mute", t):
                self._send(protocol.CAN_ID_BODY_STATUS, bytes(data), t0, t)

        if self.fault("babble", t) and t >= self._next_babble:
            self._next_babble = t + 0.001
            self._send(0x000, bytes(8), t0, t)


class DashboardNode:
    """Port of esp32s3_dashboard_node.ino (warning thresholds and E2E checks)."""

    OVERHEAT_C, OVERSPEED_KMH, LOW_FUEL_PCT, LOW_BATT_V = 105, 130, 10, 11.8

    def __init__(self, bus: can.BusABC, db: VehicleDatabase, faults: Iterable[Fault] = ()):
        self.bus = bus
        self.db = db
        self.faults = list(faults)
        self.rx_ok = 0
        self.rx_rejected = 0
        self.e2e_recent = 0
        self.counter = 0
        self.last: dict[int, tuple[float, int, dict]] = {}
        self._next_tx = 0.0
        self._next_e2e_reset = 3.0

    def _receive(self, now: float) -> None:
        while (msg := self.bus.recv(timeout=0)) is not None:
            cid = msg.arbitration_id
            if cid not in (protocol.CAN_ID_ENGINE_STATUS, protocol.CAN_ID_BODY_STATUS):
                continue
            data = bytes(msg.data)
            if not protocol.checksum_ok(cid, data):
                self.rx_rejected += 1
                self.e2e_recent += 1
                continue
            ctr = protocol.counter_of(data)
            prev = self.last.get(cid)
            if prev and not protocol.counter_ok(prev[1], ctr):
                self.e2e_recent += 1
            self.rx_ok += 1
            self.last[cid] = (now, ctr, self.db.decode(cid, data))

    def _alive(self, cid: int, period: float, now: float) -> dict | None:
        entry = self.last.get(cid)
        if entry is None or now - entry[0] > period * protocol.CAN_TIMEOUT_PERIODS:
            return None
        return entry[2]

    def warnings(self, now: float) -> int:
        w = 0
        eng = self._alive(protocol.CAN_ID_ENGINE_STATUS, 0.1, now)
        body = self._alive(protocol.CAN_ID_BODY_STATUS, 0.5, now)
        if eng is None:
            w |= 0x10
        else:
            w |= 0x01 if eng["CoolantTemp"] > self.OVERHEAT_C else 0
            w |= 0x02 if eng["Speed"] > self.OVERSPEED_KMH else 0
            w |= 0x80 if eng["CheckEngine"] else 0
        if body is None:
            w |= 0x20
        else:
            w |= 0x04 if body["Fuel"] < self.LOW_FUEL_PCT else 0
            w |= 0x08 if body["Battery"] < self.LOW_BATT_V else 0
        if self.e2e_recent:
            w |= 0x40
        return w

    def tick(self, t: float, t0: float = 0.0) -> None:
        self._receive(t)
        if t >= self._next_e2e_reset:
            self._next_e2e_reset += 3.0
            self.e2e_recent = 0
        if t >= self._next_tx:
            self._next_tx += 0.2
            if any(f.kind == "dashoff" and f.active(t) for f in self.faults):
                return
            self.counter = (self.counter + 1) & 0x0F
            raw = self.db.encode(
                protocol.CAN_ID_DASH_STATUS,
                {
                    "Warnings": self.warnings(t),
                    "RxOk": self.rx_ok & 0xFF,
                    "RxRejected": self.rx_rejected & 0xFF,
                    "Counter": 0,
                    "Checksum": 0,
                },
            )
            data = protocol.seal(protocol.CAN_ID_DASH_STATUS, raw, self.counter)
            self.bus.send(
                can.Message(
                    arbitration_id=protocol.CAN_ID_DASH_STATUS,
                    data=bytes(data),
                    is_extended_id=False,
                    timestamp=t0 + t,
                )
            )


def run(
    ecu_bus: can.BusABC,
    dash_bus: can.BusABC | None,
    duration_s: float | None,
    faults: Iterable[Fault] = (),
    drive: str = "cycle",
    db: VehicleDatabase | None = None,
    step_s: float = 0.002,
) -> EngineEcuNode:
    """Real-time loop. ``dash_bus=None`` simulates the ECU only."""
    db = db or VehicleDatabase()
    faults = list(faults)
    ecu = EngineEcuNode(ecu_bus, db, faults, drive)
    dash = DashboardNode(dash_bus, db, faults) if dash_bus is not None else None
    t0 = time.monotonic()
    while True:
        t = time.monotonic() - t0
        if duration_s is not None and t >= duration_s:
            return ecu
        ecu.tick(t)
        if dash:
            dash.tick(t)
        time.sleep(step_s)


def run_offline(
    duration_s: float,
    faults: Iterable[Fault] = (),
    drive: str = "cycle",
    db: VehicleDatabase | None = None,
    step_s: float = 0.001,
    channel: str | None = None,
) -> list[can.Message]:
    """Simulate ``duration_s`` seconds as fast as possible and return the bus traffic.

    Uses python-can's in-process virtual bus with preserved timestamps, so
    the result is deterministic - ideal for tests and for producing a
    candump log on a machine without SocketCAN (macOS, Windows).
    """
    db = db or VehicleDatabase()
    faults = list(faults)
    channel = channel or f"canmon-offline-{id(faults)}-{time.monotonic_ns()}"
    opts = {"interface": "virtual", "channel": channel, "preserve_timestamps": True}
    with can.Bus(**opts) as ecu_bus, can.Bus(**opts) as dash_bus, can.Bus(**opts) as tap:
        ecu = EngineEcuNode(ecu_bus, db, faults, drive)
        dash = DashboardNode(dash_bus, db, faults)
        traffic: list[can.Message] = []
        steps = int(round(duration_s / step_s))
        for i in range(steps):
            t = i * step_s
            ecu.tick(t)
            dash.tick(t)
            while (msg := tap.recv(timeout=0)) is not None:
                traffic.append(msg)
        return traffic
