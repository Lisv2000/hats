"""Event risk: block overnight carry around critical scheduled events."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta


@dataclass(frozen=True)
class EventRisk:
    name: str
    at: datetime
    severity: str = "high"


@dataclass(frozen=True)
class EventWindow:
    minutes_before: int = 30
    minutes_after: int = 0


def has_critical_event(events: Sequence[EventRisk], now: datetime, window: EventWindow | None = None) -> bool:
    """True if a high-severity event falls inside [now - after, now + before]."""
    w = window or EventWindow()
    now_utc = now.astimezone(UTC)
    for ev in events:
        if ev.severity != "high":
            continue
        at = ev.at.astimezone(UTC)
        if now_utc - timedelta(minutes=w.minutes_after) <= at <= now_utc + timedelta(minutes=w.minutes_before):
            return True
    return False
