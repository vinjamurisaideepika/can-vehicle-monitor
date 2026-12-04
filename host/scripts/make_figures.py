"""Regenerate the figures and text results in docs/ from simulation.

    pip install matplotlib
    python scripts/make_figures.py

Everything here comes from the models in canmon (bit stream, fault
confinement, two-node simulator). Nothing is a hardware measurement.
"""

from __future__ import annotations

import contextlib
import io
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from canmon import protocol  # noqa: E402
from canmon.cli import main as canmon  # noqa: E402
from canmon.faultconf import simulate_tx_errors  # noqa: E402
from canmon.monitor import BusMonitor  # noqa: E402
from canmon.simulator import Fault, run_offline  # noqa: E402
from canmon.wire import stuff, unstuffed_bits  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
IMG = ROOT / "docs" / "img"
RES = ROOT / "docs" / "results"
FRAME_ID, FRAME_DATA = 0x0C0, bytes.fromhex("2C0B57732A051DF2")
BLUE, ORANGE, RED, GREY = "#1f6feb", "#d97706", "#cf222e", "#6e7781"


def frame_waveform() -> None:
    raw = unstuffed_bits(FRAME_ID, FRAME_DATA)
    # mark which positions in the stuffed stream are stuff bits
    stuffed, is_stuff = [], []
    run_bit, run_len = None, 0
    for b in raw:
        stuffed.append(b)
        is_stuff.append(False)
        run_len = run_len + 1 if b == run_bit else 1
        run_bit = b
        if run_len == 5:
            stuffed.append(1 - b)
            is_stuff.append(True)
            run_bit, run_len = 1 - b, 1
    assert stuffed == stuff(raw)
    tail = [1] + [0] + [1] + [1] * 7  # CRC delim, ACK slot (dominant = ACKed), ACK delim, EOF
    bits = stuffed + tail
    t = [i * 8 for i in range(len(bits) + 1)]  # 8 us per bit at 125 kbit/s
    fig, ax = plt.subplots(figsize=(14, 2.8))
    ax.step(t, bits + [bits[-1]], where="post", color=BLUE, lw=1.4)
    for i, s in enumerate(is_stuff):
        if s:
            ax.axvspan(i * 8, i * 8 + 8, color=ORANGE, alpha=0.35, lw=0)
    n = len(stuffed)
    ax.axvspan(n * 8 + 8, n * 8 + 16, color="#2da44e", alpha=0.3, lw=0)
    # field boundaries (in unstuffed bit counts, mapped to stuffed positions)
    edges = {"SOF": 0, "ID 0x0C0": 1, "ctrl/DLC": 12, "DATA (8 bytes)": 19, "CRC-15": 83}
    raw_to_stuffed, k = [], 0
    for s in is_stuff:
        if not s:
            raw_to_stuffed.append(k)
        k += 1
    for i, (name, pos) in enumerate(edges.items()):
        x = raw_to_stuffed[pos] * 8
        ax.axvline(x, color=GREY, lw=0.6, ls=":")
        ax.text(x + 2, 1.28 if i % 2 else 1.14, name, fontsize=8, color=GREY)
    ax.text(n * 8 + 9, -0.32, "ACK", fontsize=8, color="#2da44e")
    ax.set_ylim(-0.45, 1.45)
    ax.set_yticks([0, 1], ["dominant", "recessive"])
    ax.set_xlabel("time [µs] at 125 kbit/s")
    ax.set_title(
        f"ENGINE_STATUS 0x0C0 {FRAME_DATA.hex(' ').upper()}: {n - len(raw)} stuff bits "
        f"(orange), SOF..EOF {len(bits)} bits = {len(bits) * 8} µs",
        fontsize=10,
    )
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    fig.tight_layout()
    fig.savefig(IMG / "frame-0x0C0-bitstream.png", dpi=150)
    plt.close(fig)


def tec_curves() -> None:
    fig, ax = plt.subplots(figsize=(8, 3.6))
    for fault, color, label in (
        ("ack", BLUE, "no ACK (dashboard unplugged)"),
        ("bit0", RED, "bit0 error (ECU TX wire disconnected)"),
    ):
        run = simulate_tx_errors(fault, FRAME_ID, FRAME_DATA, max_attempts=40)
        ax.step(
            [0] + [a.t_ms for a in run.attempts],
            [0] + [a.tec for a in run.attempts],
            where="post",
            color=color,
            lw=1.8,
            label=label,
        )
    for y, name in ((96, "error-warning"), (128, "error-passive"), (256, "bus-off")):
        ax.axhline(y, color=GREY, lw=0.7, ls="--")
        ax.text(41, y + 4, name, fontsize=8, color=GREY, ha="right")
    ax.set_xlim(0, 41)
    ax.set_xlabel("time since first failed attempt [ms]")
    ax.set_ylabel("TEC")
    ax.set_title("Transmit error counter, ISO 11898-1 model (simulated)", fontsize=10)
    ax.legend(loc="upper left", bbox_to_anchor=(0.32, 0.95), fontsize=8, frameon=False)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    fig.tight_layout()
    fig.savefig(IMG / "tec-simulated.png", dpi=150)
    plt.close(fig)


FAULT_RUN = ["jitter@5+4", "crc@12", "mute@16+2"]


def fault_timeline() -> None:
    traffic = run_offline(22, [Fault.parse(f) for f in FAULT_RUN])
    mon = BusMonitor()
    for m in traffic:
        mon.process(m)
    mon.poll(22)
    eng = [m.timestamp for m in traffic if m.arbitration_id == protocol.CAN_ID_ENGINE_STATUS]
    dt = [(b - a) * 1000 for a, b in zip(eng, eng[1:], strict=False)]
    fig, ax = plt.subplots(figsize=(10, 3.6))
    ax.plot(eng[1:], dt, ".", color=BLUE, ms=3, label="ENGINE_STATUS inter-arrival")
    ax.axhline(500, color=RED, lw=0.8, ls="--")
    ax.text(0.2, 520, "timeout limit (5 × 100 ms)", fontsize=8, color=RED)
    for ev in mon.events:
        if ev.kind == "CHECKSUM":
            ax.axvline(ev.t, color=ORANGE, lw=0.8, alpha=0.7)
        if ev.kind in ("TIMEOUT", "RECOVERED"):
            ax.annotate(
                ev.kind,
                (ev.t, 500),
                (ev.t - 2.5, 1600 if ev.kind == "TIMEOUT" else 1200),
                fontsize=8,
                arrowprops={"arrowstyle": "->", "color": GREY},
            )
    ax.text(5.1, 380, "jitter fault", fontsize=8, color=GREY)
    ax.text(10.2, 160, "crc fault\n(orange)", fontsize=8, color=ORANGE)
    ax.set_xlabel("time [s]")
    ax.set_ylabel("period [ms]")
    ax.set_yscale("log")
    ax.set_title("canmon on a simulated run: faults " + ", ".join(FAULT_RUN), fontsize=10)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    fig.tight_layout()
    fig.savefig(IMG / "fault-timeline-simulated.png", dpi=150)
    plt.close(fig)


def text_results() -> None:
    def capture(*argv: str) -> str:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            canmon(list(argv))
        return f"$ canmon {' '.join(argv)}\n{buf.getvalue()}\n"

    log = RES / "simulated-faults.log"
    out = capture(
        "sim",
        "--offline",
        str(log),
        "--duration",
        "22",
        *[a for f in FAULT_RUN for a in ("--fault", f)],
    )
    out = out.replace(str(log), "docs/results/simulated-faults.log")
    out += capture("report", str(log), "-v").replace(str(log), "docs/results/simulated-faults.log")
    (RES / "canmon-report.txt").write_text(out)
    out = capture("faultsim", "ack") + capture("faultsim", "bit0")
    out += capture("wire", "0C0", FRAME_DATA.hex().upper())
    (RES / "fault-confinement-and-wire.txt").write_text(out)


if __name__ == "__main__":
    IMG.mkdir(parents=True, exist_ok=True)
    RES.mkdir(parents=True, exist_ok=True)
    frame_waveform()
    tec_curves()
    fault_timeline()
    text_results()
    print("wrote", *sorted(p.name for p in IMG.iterdir()), *sorted(p.name for p in RES.iterdir()))
