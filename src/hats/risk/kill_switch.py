"""Kill switch: blocks new risk when limits, data or state are not trustworthy."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime


@dataclass
class KillSwitch:
    _reasons: list[str] = field(default_factory=list)
    _tripped_at: datetime | None = None

    def trip(self, reason: str) -> None:
        if reason not in self._reasons:
            self._reasons.append(reason)
        if self._tripped_at is None:
            self._tripped_at = datetime.now(UTC)

    def reset(self) -> None:
        self._reasons.clear()
        self._tripped_at = None

    @property
    def tripped(self) -> bool:
        return bool(self._reasons)

    @property
    def reasons(self) -> tuple[str, ...]:
        return tuple(self._reasons)

    @property
    def tripped_at(self) -> datetime | None:
        return self._tripped_at

    def check(self) -> tuple[bool, str]:
        """(allowed, reason)."""
        if self.tripped:
            return False, "killswitch: " + "; ".join(self._reasons)
        return True, "ok"
