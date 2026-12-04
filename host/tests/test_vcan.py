"""Integration test on a real SocketCAN interface (vcan0).

Runs in CI after `sudo modprobe vcan && sudo ip link add vcan0 type vcan`.
Skipped automatically where vcan0 does not exist (macOS, Windows, containers).
"""

import os
import threading
import time

import can
import pytest

from canmon import protocol
from canmon.monitor import BusMonitor
from canmon.simulator import Fault, run

pytestmark = [
    pytest.mark.vcan,
    pytest.mark.skipif(not os.path.exists("/sys/class/net/vcan0"), reason="no vcan0"),
]


def test_sim_and_monitor_over_socketcan(db):
    duration = 4.0
    with (
        can.Bus(interface="socketcan", channel="vcan0") as mon_bus,
        can.Bus(interface="socketcan", channel="vcan0") as ecu_bus,
        can.Bus(interface="socketcan", channel="vcan0") as dash_bus,
    ):
        sim = threading.Thread(
            target=run, args=(ecu_bus, dash_bus, duration, [Fault.parse("crc@2+0.5")]), daemon=True
        )
        mon = BusMonitor(db)
        sim.start()
        end = time.time() + duration + 0.5
        while time.time() < end:
            msg = mon_bus.recv(timeout=0.05)
            if msg is not None:
                mon.process(msg)
            else:
                mon.poll(time.time())
        sim.join()
    eng = mon.stats[protocol.CAN_ID_ENGINE_STATUS]
    assert 35 <= eng.count <= 42
    assert 4 <= eng.e2e_errors <= 6
    assert mon.stats[protocol.CAN_ID_DASH_STATUS].count >= 18
    # real kernel timestamps: the 100 ms cycle should hold within a few ms on average
    assert abs(eng.period_mean_ms - 100) < 5
