"""Control file: START/PAUSE/STOP, LONG/SHORT/Overnight toggles, emergency close.

The loop reads this JSON at the start of every cycle. The file is the operator's
only lever over the PAPER loop (no network API in this stage).
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path


@dataclass(frozen=True)
class ControlState:
    state: str = "RUN"  # RUN | PAUSE | STOP
    allow_long: bool = True
    allow_short: bool = True
    allow_overnight: bool = True
    emergency_close: bool = False


class ControlFile:
    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)

    def read(self) -> ControlState:
        if not self._path.exists():
            return ControlState()
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return ControlState()
        if not isinstance(raw, dict):
            return ControlState()
        state = str(raw.get("state", "RUN")).upper()
        if state not in ("RUN", "PAUSE", "STOP"):
            state = "PAUSE"
        return ControlState(
            state=state,
            allow_long=bool(raw.get("allow_long", True)),
            allow_short=bool(raw.get("allow_short", True)),
            allow_overnight=bool(raw.get("allow_overnight", True)),
            emergency_close=bool(raw.get("emergency_close", False)),
        )

    def write(self, control: ControlState) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(asdict(control), ensure_ascii=False, indent=2), encoding="utf-8")
