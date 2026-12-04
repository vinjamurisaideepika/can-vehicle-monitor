"""Load docs/vehicle.dbc and expose what the monitor needs from it."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cantools

#: host/canmon/database.py -> repo root -> docs/vehicle.dbc
DEFAULT_DBC = Path(__file__).resolve().parents[2] / "docs" / "vehicle.dbc"


@dataclass(frozen=True)
class MessageInfo:
    frame_id: int
    name: str
    length: int
    cycle_ms: int | None
    senders: tuple[str, ...]


class VehicleDatabase:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path else DEFAULT_DBC
        self.db = cantools.database.load_file(str(self.path))
        self.messages: dict[int, MessageInfo] = {
            m.frame_id: MessageInfo(
                frame_id=m.frame_id,
                name=m.name,
                length=m.length,
                cycle_ms=m.cycle_time,
                senders=tuple(m.senders),
            )
            for m in self.db.messages
        }

    def info(self, frame_id: int) -> MessageInfo | None:
        return self.messages.get(frame_id)

    def decode(self, frame_id: int, data: bytes) -> dict[str, float | int]:
        # decode_choices=False keeps raw numbers; scaling (e.g. mV -> V) is applied
        return self.db.decode_message(frame_id, data, decode_choices=False)

    def encode(self, frame_id: int, signals: dict[str, float | int]) -> bytes:
        return self.db.encode_message(frame_id, signals, strict=True)

    def name(self, frame_id: int) -> str:
        info = self.messages.get(frame_id)
        return info.name if info else f"0x{frame_id:03X}"
