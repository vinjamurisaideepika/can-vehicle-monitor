from canmon.faultconf import recovery_time_ms, simulate_tx_errors, state_of

FRAME = (0x0C0, bytes.fromhex("2C0B57732A051DF2"))


def test_state_thresholds():
    assert state_of(95) == "error-active"
    assert state_of(96) == "error-warning"
    assert state_of(128) == "error-passive"
    assert state_of(256) == "bus-off"


def test_lone_node_never_goes_bus_off():
    run = simulate_tx_errors("ack", *FRAME, max_attempts=500)
    assert run.bus_off_at_ms is None
    assert run.first("error-passive").n == 16
    assert {a.tec for a in run.attempts[16:]} == {128}


def test_tx_disconnected_goes_bus_off_after_32_attempts():
    run = simulate_tx_errors("bit0", *FRAME)
    assert len(run.attempts) == 32
    assert run.attempts[-1].tec == 256
    assert run.bus_off_at_ms < 10  # a few ms at 125 kbit/s


def test_recovery_time_at_125k():
    assert abs(recovery_time_ms(125_000) - 11.264) < 1e-9
