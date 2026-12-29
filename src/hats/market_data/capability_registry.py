"""DataCapabilityRegistry: availability, quality and freshness of mandatory datasets.

Mandatory data that is not OK blocks signal generation (STRATEGY_SPEC: missing obligatory
data must block the signal instead of being fabricated).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum


class CapabilityState(StrEnum):
    OK = "OK"
    MISSING = "MISSING"
    STALE = "STALE"
    DEGRADED = "DEGRADED"


class DataUnavailableError(RuntimeError):
    """Raised when a mandatory data capability is not available."""


@dataclass(frozen=True)
class Capability:
    name: str
    state: CapabilityState
    detail: str = ""
    updated_at: datetime | None = None


class DataCapabilityRegistry:
    def __init__(self) -> None:
        self._caps: dict[str, Capability] = {}

    def register(self, name: str, state: CapabilityState, detail: str = "") -> Capability:
        cap = Capability(name=name, state=state, detail=detail, updated_at=datetime.now(UTC))
        self._caps[name] = cap
        return cap

    def get(self, name: str) -> Capability | None:
        return self._caps.get(name)

    def require(self, name: str) -> Capability:
        """Return the capability if OK; otherwise raise DataUnavailableError."""
        cap = self._caps.get(name)
        if cap is None:
            raise DataUnavailableError(f"data capability is not registered: {name}")
        if cap.state is not CapabilityState.OK:
            raise DataUnavailableError(f"data capability {name} is {cap.state.value}: {cap.detail}")
        return cap

    def is_ok(self, name: str) -> bool:
        cap = self._caps.get(name)
        return cap is not None and cap.state is CapabilityState.OK

    def snapshot(self) -> dict[str, dict[str, str | None]]:
        return {
            name: {
                "state": cap.state.value,
                "detail": cap.detail,
                "updated_at": cap.updated_at.isoformat() if cap.updated_at else None,
            }
            for name, cap in sorted(self._caps.items())
        }
