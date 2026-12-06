"""Command line entry point: ``canmon {monitor,sim,report,serial,wire}``."""

from __future__ import annotations

import argparse
import csv
import sys
import time
from pathlib import Path

import can

from . import __version__, protocol
from .database import VehicleDatabase
from .monitor import BusMonitor, Event
from .simulator import FAULT_KINDS, Fault, run, run_offline
from .wire import frame_bits, stuff, unstuffed_bits, worst_case_bits


# ----------------------------------------------------------------- helpers
class EventSink:
    """Prints events and optionally appends them to a CSV file."""

    def __init__(self, csv_path: str | None, echo: bool):
        self.echo = echo
        self._fh = open(csv_path, "w", newline="") if csv_path else None  # noqa: SIM115
        self._csv = csv.writer(self._fh) if self._fh else None
        if self._csv:
            self._csv.writerow(["t", "severity", "kind", "id", "text"])

    def __call__(self, ev: Event) -> None:
        if self.echo:
            print(ev, flush=True)
        if self._csv:
            cid = f"0x{ev.can_id:03X}" if ev.can_id is not None else ""
            self._csv.writerow([f"{ev.t:.6f}", ev.severity, ev.kind, cid, ev.text])

    def close(self) -> None:
        if self._fh:
            self._fh.close()


def render_live(mon: BusMonitor, now: float) -> str:
    out = [
        f"canmon {__version__}  load {mon.bus_load(now) * 100:5.1f}% "
        f"(peak {mon.peak_load * 100:.1f}%)  frames {mon.total_frames}  "
        f"error frames {mon.error_frames}  controller {mon.controller_state}",
        "",
    ]
    for cid, st in sorted(mon.stats.items()):
        age = f"{(now - st.last_t) * 1000:6.0f} ms ago" if st.last_t is not None else "never"
        flag = "TIMEOUT" if st.timed_out else ("ok" if st.count else "-")
        out.append(
            f"0x{cid:03X} {st.name:<14} {flag:<8} {age}  e2e={st.e2e_errors} "
            f"lost={st.lost} rep={st.repeated}"
        )
        if st.signals:
            sig = "  ".join(
                f"{k}={v:g}" if isinstance(v, float) else f"{k}={v}"
                for k, v in st.signals.items()
                if k not in ("Counter", "Checksum")
            )
            out.append(f"      {sig}")
    if mon.dash_warnings is not None:
        out.append("")
        out.append(
            "dashboard warnings: " + (" ".join(protocol.warning_names(mon.dash_warnings)) or "none")
        )
    out.append("")
    out.append("recent events:")
    out += [f"  {ev}" for ev in list(mon.events)[-10:]]
    return "\n".join(out)


def hex_id(text: str) -> int:
    return int(text, 16)


def open_bus(args: argparse.Namespace) -> can.BusABC:
    kwargs = {"interface": args.interface, "channel": args.channel}
    if args.interface != "socketcan" and args.bitrate:
        kwargs["bitrate"] = args.bitrate
    return can.Bus(**kwargs)


# ---------------------------------------------------------------- commands
def cmd_monitor(args: argparse.Namespace) -> int:
    db = VehicleDatabase(args.dbc)
    sink = EventSink(args.events, echo=not args.live)
    mon = BusMonitor(db, bitrate=args.bitrate, on_event=sink, ignore_ids=set(args.ignore))
    writer = can.Logger(args.log) if args.log else None
    deadline = time.time() + args.duration if args.duration else None
    next_draw = 0.0
    try:
        with open_bus(args) as bus:
            print(f"listening on {args.interface}:{args.channel} (Ctrl+C to stop)", file=sys.stderr)
            while deadline is None or time.time() < deadline:
                msg = bus.recv(timeout=0.05)
                now = time.time()
                if msg is not None:
                    if writer:
                        writer(msg)
                    mon.process(msg)
                else:
                    mon.poll(now)
                if args.live and now >= next_draw:
                    next_draw = now + 0.5
                    print("\x1b[H\x1b[2J" + render_live(mon, now), flush=True)
    except KeyboardInterrupt:
        pass
    finally:
        if writer:
            writer.stop()
        sink.close()
    print("\n" + mon.summary())
    return 0 if mon.healthy() else 1


def cmd_sim(args: argparse.Namespace) -> int:
    faults = [Fault.parse(f) for f in args.fault]
    for f in faults:
        print(
            f"scheduled fault: {f.kind} at {f.start_s:g} s for {f.duration_s:g} s", file=sys.stderr
        )
    if args.offline:
        duration = args.duration or 30.0
        traffic = run_offline(duration, faults, args.drive)
        with can.Logger(args.offline) as log:
            for msg in traffic:
                msg.channel = args.channel
                log(msg)
        print(f"wrote {len(traffic)} frames ({duration:g} s) to {args.offline}", file=sys.stderr)
        return 0
    with open_bus(args) as ecu_bus:
        dash_bus = None if args.no_dash else open_bus(args)
        try:
            print(
                f"simulating on {args.interface}:{args.channel} (Ctrl+C to stop)", file=sys.stderr
            )
            ecu = run(ecu_bus, dash_bus, args.duration, faults, args.drive)
            print(f"sent {ecu.sent} ECU frames", file=sys.stderr)
        except KeyboardInterrupt:
            pass
        finally:
            if dash_bus:
                dash_bus.shutdown()
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    db = VehicleDatabase(args.dbc)
    sink = EventSink(args.events, echo=args.verbose)
    mon = BusMonitor(db, bitrate=args.bitrate, on_event=sink, ignore_ids=set(args.ignore))
    last = None
    for msg in can.LogReader(args.logfile):
        mon.process(msg)
        last = msg.timestamp
    if last is not None:
        mon.poll(last)
    sink.close()
    print(mon.summary())
    return 0 if mon.healthy() else 1


def cmd_serial(args: argparse.Namespace) -> int:
    from .serial_bridge import parse_lines, read_serial

    db = VehicleDatabase(args.dbc)
    sink = EventSink(args.events, echo=True)
    mon = BusMonitor(db, bitrate=args.bitrate, on_event=sink, ignore_ids=set(args.ignore))
    if args.file:
        with open(args.file, encoding="utf-8", errors="replace") as fh:
            for msg in parse_lines(fh):
                mon.process(msg)
    else:
        try:
            for msg in read_serial(args.port, args.baud):
                if msg is None:
                    mon.poll(time.time())
                else:
                    mon.process(msg)
        except KeyboardInterrupt:
            pass
    sink.close()
    print("\n" + mon.summary())
    return 0 if mon.healthy() else 1


def cmd_wire(args: argparse.Namespace) -> int:
    can_id = int(args.id, 16)
    data = bytes.fromhex(args.data.replace(".", "").replace(" ", ""))
    raw = unstuffed_bits(can_id, data)
    stuffed = stuff(raw)
    bits = frame_bits(can_id, data)
    print(f"ID 0x{can_id:03X} DLC {len(data)} data {data.hex(' ').upper()}")
    print(f"SOF..CRC unstuffed ({len(raw)} bits): {''.join(map(str, raw))}")
    print(f"SOF..CRC stuffed   ({len(stuffed)} bits): {''.join(map(str, stuffed))}")
    print(
        f"stuff bits: {len(stuffed) - len(raw)}   frame incl. intermission: {bits} bits "
        f"(worst case {worst_case_bits(len(data))})"
    )
    sof_to_eof = bits - 3  # what a logic analyser shows: SOF .. end of EOF
    print(
        f"at {args.bitrate // 1000} kbit/s: SOF..EOF {sof_to_eof} bits = "
        f"{sof_to_eof / args.bitrate * 1e6:.0f} us, with intermission "
        f"{bits / args.bitrate * 1e6:.0f} us"
    )
    return 0


def cmd_faultsim(args: argparse.Namespace) -> int:
    from .faultconf import recovery_time_ms, simulate_tx_errors

    data = bytes.fromhex(args.data)
    run = simulate_tx_errors(args.fault, int(args.id, 16), data, args.bitrate, args.attempts)
    print(f"fault={args.fault} ID 0x{args.id.upper()} @ {args.bitrate // 1000} kbit/s (model)")
    print(f"{'attempt':>7} {'t [ms]':>8} {'TEC':>4}  state")
    last_state = None
    for a in run.attempts:
        if a.state != last_state or a is run.attempts[-1]:
            print(f"{a.n:>7} {a.t_ms:>8.3f} {a.tec:>4}  {a.state}")
            last_state = a.state
    if run.bus_off_at_ms is not None:
        print(
            f"bus-off after {len(run.attempts)} attempts = {run.bus_off_at_ms:.3f} ms; "
            f"recovery needs >= {recovery_time_ms(args.bitrate):.3f} ms of idle bus"
        )
    else:
        print(f"no bus-off after {len(run.attempts)} attempts: TEC stays at {run.attempts[-1].tec}")
    return 0


# -------------------------------------------------------------------- main
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="canmon", description=__doc__)
    p.add_argument("--version", action="version", version=f"canmon {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    def bus_opts(sp: argparse.ArgumentParser) -> None:
        sp.add_argument(
            "-i",
            "--interface",
            default="socketcan",
            help="python-can interface (socketcan, virtual, slcan, pcan, ...)",
        )
        sp.add_argument("-c", "--channel", default="vcan0")
        sp.add_argument(
            "-b",
            "--bitrate",
            type=int,
            default=125_000,
            help="for bus-load calculation (and non-SocketCAN adapters)",
        )
        sp.add_argument("--dbc", default=None, help="default: docs/vehicle.dbc")

    m = sub.add_parser("monitor", help="decode and supervise live traffic")
    bus_opts(m)
    m.add_argument("--live", action="store_true", help="full-screen live view")
    m.add_argument("--log", help="record raw frames (.log = candump format, .asc, .blf, .csv)")
    m.add_argument("--events", help="write detected events to this CSV")
    m.add_argument("--duration", type=float, help="stop after N seconds")
    m.add_argument(
        "--ignore",
        type=hex_id,
        action="append",
        default=[],
        metavar="ID",
        help="hex ID to leave out of supervision (repeatable)",
    )
    m.set_defaults(func=cmd_monitor)

    s = sub.add_parser("sim", help="simulate Engine ECU + Dashboard with fault injection")
    bus_opts(s)
    s.add_argument("--duration", type=float, help="seconds (default: forever / 30 s offline)")
    s.add_argument(
        "--drive", default="cycle", choices=["cycle", "idle", "accel", "cruise", "brake"]
    )
    s.add_argument(
        "--fault",
        action="append",
        default=[],
        metavar="KIND@START[+DUR]",
        help=f"schedule a fault; KIND is one of {', '.join(FAULT_KINDS)}",
    )
    s.add_argument("--no-dash", action="store_true", help="simulate the ECU only (real dashboard)")
    s.add_argument(
        "--offline",
        metavar="FILE.log",
        help="no bus: simulate as fast as possible and write a candump log",
    )
    s.set_defaults(func=cmd_sim)

    r = sub.add_parser("report", help="analyse a recorded log (candump -l, .asc, .blf)")
    r.add_argument("logfile", type=Path)
    r.add_argument("-b", "--bitrate", type=int, default=125_000)
    r.add_argument("--dbc", default=None)
    r.add_argument("--events", help="write detected events to this CSV")
    r.add_argument("-v", "--verbose", action="store_true", help="print every event")
    r.add_argument(
        "--ignore",
        type=hex_id,
        action="append",
        default=[],
        metavar="ID",
        help="hex ID to leave out of supervision (repeatable)",
    )
    r.set_defaults(func=cmd_report)

    se = sub.add_parser("serial", help="monitor via the nodes' UART frame log (no CAN adapter)")
    se.add_argument("port", nargs="?", help="e.g. /dev/ttyACM0 or COM5")
    se.add_argument("--file", help="parse a saved serial-monitor log instead")
    se.add_argument("--baud", type=int, default=115200)
    se.add_argument("-b", "--bitrate", type=int, default=125_000)
    se.add_argument("--dbc", default=None)
    se.add_argument("--events")
    se.add_argument(
        "--ignore",
        type=hex_id,
        action="append",
        default=[],
        metavar="ID",
        help="hex ID to leave out of supervision (repeatable); via the ESP32 use --ignore 2A0",
    )
    se.set_defaults(func=cmd_serial)

    w = sub.add_parser("wire", help="show a frame's bit stream incl. stuff bits")
    w.add_argument("id", help="hex, e.g. 0C0")
    w.add_argument("data", help="hex bytes, e.g. 2C0B57732A051DF2")
    w.add_argument("-b", "--bitrate", type=int, default=125_000)
    w.set_defaults(func=cmd_wire)

    fs = sub.add_parser("faultsim", help="model TEC/error states for a frame that always fails")
    fs.add_argument("fault", choices=["ack", "bit0"])
    fs.add_argument("--id", default="0C0")
    fs.add_argument("--data", default="2C0B57732A051DF2")
    fs.add_argument("--attempts", type=int, default=200)
    fs.add_argument("-b", "--bitrate", type=int, default=125_000)
    fs.set_defaults(func=cmd_faultsim)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "serial" and not (args.port or args.file):
        build_parser().error("serial: give a PORT or --file")
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
