import can

from canmon.errorframes import (
    CAN_ERR_ACK,
    CAN_ERR_BUSOFF,
    CAN_ERR_CNT,
    CAN_ERR_CRTL,
    CAN_ERR_PROT,
    decode_error_frame,
    fault_state,
)
from canmon.monitor import BusMonitor


def test_decode_protocol_error_with_counters():
    ef = decode_error_frame(
        CAN_ERR_PROT | CAN_ERR_CNT | CAN_ERR_CRTL, bytes([0, 0x20, 0x04, 0x0A, 0, 0, 136, 0])
    )
    assert "protocol-violation" in ef.classes
    assert ef.prot == ["stuff"]
    assert ef.location == "DATA"
    assert ef.ctrl == ["tx-passive"]
    assert (ef.tec, ef.rec) == (136, 0)
    assert "TEC=136" in str(ef)


def test_fault_confinement_thresholds():
    assert fault_state(0, 0) == "error-active"
    assert fault_state(96, 0) == "error-warning"
    assert fault_state(127, 128) == "error-passive"
    assert fault_state(256, 0) == "bus-off"


def _err(t, cls, data=bytes(8)):
    return can.Message(timestamp=t, arbitration_id=cls, data=data, is_error_frame=True)


def test_ack_error_storm_is_rate_limited(db):
    """No ACK -> one error frame per retransmission. Don't flood the log."""
    mon = BusMonitor(db)
    events = []
    for i in range(1000):
        events += mon.process(_err(i * 0.001, CAN_ERR_ACK))
    assert mon.error_frames == 1000
    assert 1 <= len([e for e in events if e.kind == "ERROR_FRAME"]) <= 2


def test_bus_off_tracked(db):
    mon = BusMonitor(db)
    mon.process(_err(0.0, CAN_ERR_CNT, bytes([0, 0, 0, 0, 0, 0, 130, 5])))
    assert mon.controller_state == "error-passive"
    mon.process(_err(0.1, CAN_ERR_BUSOFF))
    assert mon.controller_state == "bus-off"
    assert not mon.healthy()
