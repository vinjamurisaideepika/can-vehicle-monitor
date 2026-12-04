import can

from canmon import protocol
from canmon.cli import main
from canmon.serial_bridge import parse_line, parse_lines


def test_parse_firmware_log_line():
    msg = parse_line("RX 0x0C0 [8] 2C 0B 57 73 2A 05 1D F2", default_ts=1.0)
    assert msg.arbitration_id == 0x0C0
    assert bytes(msg.data) == bytes.fromhex("2C0B57732A051DF2")


def test_arduino_timestamp_prefix_is_used():
    msg = parse_line("15:24:01.123 -> RX 0x3C0 [8] 12 37 22 05 00 00 01 CB")
    assert abs(msg.timestamp - (15 * 3600 + 24 * 60 + 1.123)) < 1e-6


def test_truncated_line_is_dropped():
    assert parse_line("RX 0x0C0 [8] 2C 0B 57") is None  # UART overrun cut the line
    assert parse_line("[state] RUNNING -> DEGRADED") is None


def test_parse_lines_skips_console_noise():
    lines = ["=== banner ===", "RX 0x2A0 [8] 00 05 00 00 00 00 01 57", "[dash] warnings: none"]
    msgs = list(parse_lines(lines))
    assert len(msgs) == 1


def test_offline_sim_then_report(tmp_path, capsys):
    log = tmp_path / "run.log"
    assert main(["sim", "--offline", str(log), "--duration", "5"]) == 0
    assert len(list(can.LogReader(str(log)))) > 50
    assert main(["report", str(log)]) == 0
    assert "verdict: OK" in capsys.readouterr().out


def test_report_exit_code_on_fault(tmp_path, capsys):
    log = tmp_path / "bad.log"
    events = tmp_path / "events.csv"
    main(["sim", "--offline", str(log), "--duration", "5", "--fault", "crc@2"])
    assert main(["report", str(log), "--events", str(events)]) == 1
    assert "CHECKSUM" in events.read_text()


def test_wire_command(capsys):
    data = protocol.seal(protocol.CAN_ID_ENGINE_STATUS, bytes(8), 1)
    assert main(["wire", "0C0", bytes(data).hex()]) == 0
    assert "stuff bits:" in capsys.readouterr().out


def test_example_lines_in_docs_are_valid_frames():
    for line in ("RX 0x0C0 [8] 2C 0B 57 73 2A 05 1D F2", "RX 0x3C0 [8] 12 37 22 05 00 00 01 CB"):
        msg = parse_line(line, default_ts=0.0)
        assert protocol.checksum_ok(msg.arbitration_id, bytes(msg.data))


def test_serial_via_dashboard_ignores_its_own_id(tmp_path, capsys):
    """The ESP32 does not receive its own DASH_STATUS, so it must not time out."""
    log = tmp_path / "esp32.txt"
    lines = [
        f"RX 0x0C0 [8] {bytes(protocol.seal(0x0C0, bytes(8), i % 16)).hex(' ').upper()}"
        for i in range(1, 30)
    ]
    log.write_text("\n".join(lines))
    assert main(["serial", "--file", str(log), "--ignore", "2A0", "--ignore", "3C0"]) == 0
    assert "0x2A0" not in capsys.readouterr().out.split("frames=")[0]
