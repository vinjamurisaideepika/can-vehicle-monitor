"""Use the monitor on real hardware without a USB-CAN adapter.

Both firmware nodes can print every received frame on their serial console
(STM32: ``log on``, ESP32-S3: ``l``) in the same format::

    RX 0x0C0 [8] 2C 0B 57 73 2A 05 1D F2

This module turns those lines back into ``can.Message`` objects. The
Arduino IDE Serial Monitor's "Show timestamp" prefix (``15:24:01.123 -> ``)
is used as the timestamp when present. Without it the host receive time is
used, which includes UART and USB latency - fine for decoding and E2E checks,
too coarse for jitter measurements (use a logic analyser for those).
"""

from __future__ import annotations

import re
import time
from collections.abc import Iterable, Iterator

import can

FRAME_RE = re.compile(r"RX 0x([0-9A-Fa-f]{1,3}) \[(\d)\]((?:\s+[0-9A-Fa-f]{2})*)")
ARDUINO_TS_RE = re.compile(r"^(\d{2}):(\d{2}):(\d{2})\.(\d{3}) -> ")


def parse_line(line: str, default_ts: float | None = None) -> can.Message | None:
    m = FRAME_RE.search(line)
    if not m:
        return None
    can_id = int(m.group(1), 16)
    dlc = int(m.group(2))
    data = bytes(int(b, 16) for b in m.group(3).split())
    if len(data) != dlc:
        return None  # line was cut (UART overrun?) - don't invent bytes
    ts = default_ts if default_ts is not None else time.time()
    a = ARDUINO_TS_RE.match(line)
    if a:
        h, mi, s, ms = (int(x) for x in a.groups())
        ts = h * 3600 + mi * 60 + s + ms / 1000
    return can.Message(arbitration_id=can_id, data=data, is_extended_id=False, timestamp=ts)


def parse_lines(lines: Iterable[str]) -> Iterator[can.Message]:
    for i, line in enumerate(lines):
        msg = parse_line(line, default_ts=i * 0.001)
        if msg is not None:
            yield msg


def read_serial(port: str, baud: int = 115200) -> Iterator[can.Message]:
    try:
        import serial  # pyserial, optional dependency
    except ImportError as exc:  # pragma: no cover
        raise SystemExit("pip install pyserial  (or: pip install -e 'host[serial]')") from exc
    with serial.Serial(port, baud, timeout=0.05) as ser:
        buf = b""
        while True:
            buf += ser.read(256)
            *lines, buf = buf.split(b"\n")
            for raw in lines:
                msg = parse_line(raw.decode("ascii", "replace"))
                if msg is not None:
                    yield msg
            if not lines:
                yield None  # let the caller poll timeouts
