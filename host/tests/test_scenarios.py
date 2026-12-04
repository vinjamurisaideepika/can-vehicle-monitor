"""End-to-end scenarios: simulated two-node bus -> monitor.

Each fault from the README's debugging section is injected into the
deterministic offline simulation, and we assert that the monitor *and* the
simulated dashboard report exactly what they should.
"""

import pytest

from canmon import protocol
from canmon.monitor import BusMonitor
from canmon.simulator import DRIVE_CYCLE, Fault, run_offline


def monitor_run(db, duration, faults=(), drive="cycle"):
    mon = BusMonitor(db)
    traffic = run_offline(duration, [Fault.parse(f) for f in faults], drive, db=db)
    events = []
    for msg in traffic:
        events += mon.process(msg)
    events += mon.poll(duration)
    return mon, events, traffic


def kinds(events, kind, cid=None):
    return [e for e in events if e.kind == kind and (cid is None or e.can_id == cid)]


def dash_warnings_at(traffic, t):
    """Warnings the simulated dashboard reported in its first frame after t."""
    for msg in traffic:
        if msg.arbitration_id == protocol.CAN_ID_DASH_STATUS and msg.timestamp >= t:
            return protocol.warning_names(msg.data[0])
    raise AssertionError("no DASH_STATUS after t")


def test_clean_bus_is_healthy(db):
    mon, events, _ = monitor_run(db, 20)
    assert mon.healthy(), mon.summary()
    eng = mon.stats[protocol.CAN_ID_ENGINE_STATUS]
    assert eng.count == 200
    assert abs(eng.period_mean_ms - 100) < 1
    assert mon.stats[protocol.CAN_ID_BODY_STATUS].count == 40
    assert mon.stats[protocol.CAN_ID_DASH_STATUS].count == 100
    # 3 messages at 10 + 2 + 5 frames/s ~ 17 * 115 bits / 125k ~ 1.6 %
    assert 0.01 < mon.peak_load < 0.03


def test_checksum_fault(db):
    mon, events, traffic = monitor_run(db, 8, ["crc@5"])
    bad = kinds(events, "CHECKSUM", protocol.CAN_ID_ENGINE_STATUS)
    assert len(bad) == 10  # 1 s of 100 ms frames
    # rejected frames are corrupted, not lost: no COUNTER_JUMP afterwards
    assert not kinds(events, "COUNTER_JUMP")
    assert mon.stats[protocol.CAN_ID_ENGINE_STATUS].lost == 0
    assert "E2E_ERROR" in dash_warnings_at(traffic, 5.2)


def test_frozen_counter(db):
    mon, events, _ = monitor_run(db, 8, ["counter@5"])
    assert len(kinds(events, "COUNTER_REPEAT")) == 10
    assert not kinds(events, "CHECKSUM")


def test_mute_causes_timeout_then_recovery(db):
    mon, events, traffic = monitor_run(db, 10, ["mute@4+2"])
    to = kinds(events, "TIMEOUT", protocol.CAN_ID_ENGINE_STATUS)
    assert len(to) == 1
    assert 4.5 <= to[0].t <= 4.65  # 5 periods after the last frame
    assert kinds(events, "RECOVERED", protocol.CAN_ID_ENGINE_STATUS)
    assert "ENGINE_TIMEOUT" in dash_warnings_at(traffic, 5.0)
    assert "ENGINE_TIMEOUT" not in dash_warnings_at(traffic, 7.0)
    # BODY (500 ms, limit 2.5 s) survives a 2 s gap but its counter shows the loss
    assert not kinds(events, "TIMEOUT", protocol.CAN_ID_BODY_STATUS)
    assert mon.stats[protocol.CAN_ID_BODY_STATUS].lost >= 3


def test_wrong_dlc(db):
    _, events, _ = monitor_run(db, 6, ["dlc@3+0.3"])
    assert len(kinds(events, "BAD_DLC")) == 3


def test_payload_under_wrong_id_is_caught_by_checksum(db):
    _, events, _ = monitor_run(db, 6, ["wrongid@3+0.2"])
    assert len(kinds(events, "CHECKSUM", protocol.CAN_ID_BODY_STATUS)) == 2
    jumps = kinds(events, "COUNTER_JUMP", protocol.CAN_ID_ENGINE_STATUS)
    assert len(jumps) == 1 and "2 frame(s) lost" in jumps[0].text


def test_dashboard_silent(db):
    _, events, _ = monitor_run(db, 6, ["dashoff@2+2"])
    assert kinds(events, "TIMEOUT", protocol.CAN_ID_DASH_STATUS)


def test_babbling_idiot_raises_bus_load(db):
    mon, events, _ = monitor_run(db, 5, ["babble@2+1"])
    assert kinds(events, "UNKNOWN_ID")
    assert mon.peak_load > 0.3


def test_jitter_is_visible_in_period_stats(db):
    mon, _, _ = monitor_run(db, 10, ["jitter@2+5"])
    eng = mon.stats[protocol.CAN_ID_ENGINE_STATUS]
    assert eng.period_max > 0.15 and eng.period_std_ms > 10


def test_drive_cycle_raises_overspeed_and_overheat(db):
    total = sum(d for d, _ in DRIVE_CYCLE)
    _, events, traffic = monitor_run(db, total, [])
    seen = set()
    for msg in traffic:
        if msg.arbitration_id == protocol.CAN_ID_DASH_STATUS:
            seen |= set(protocol.warning_names(msg.data[0]))
    assert {"OVERSPEED", "OVERHEAT", "CHECK_ENGINE"} <= seen


def test_fault_spec_parsing():
    f = Fault.parse("mute@10+2.5")
    assert (f.kind, f.start_s, f.duration_s) == ("mute", 10.0, 2.5)
    assert f.active(11) and not f.active(12.5)
    with pytest.raises(ValueError):
        Fault.parse("explode@1")
    with pytest.raises(ValueError):
        Fault.parse("crc")
