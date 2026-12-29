"""Risk State Machine 2.0 (Phase 6A.4): adaptive risk states with controlled recovery.

Separates:
- financial limits (lifetime / epoch drawdown, daily and weekly loss),
- operational restrictions (broker, data, GO, orders, reconciliation, protection),
- manual blocks (kill switch, manual block),
- execution permissions (centralized: allows_entry/add/reduce/exit/stop_update/cancel, effective_size_multiplier).

Backward compatible with the Phase 6A API: RiskStateMachine(max_dd_pct=..., max_day_pct=..., max_week_pct=...),
evaluate(equity=..., peak=..., day_start=..., week_start=..., emergency=...), allows_new_risk(), to_dict()/restore().
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from enum import StrEnum


class RiskState(StrEnum):
    NORMAL = "NORMAL"
    RESTRICTED = "RESTRICTED"
    HALT = "HALT"
    RECOVERY = "RECOVERY"
    EMERGENCY = "EMERGENCY"


# operational / manual restrictions that block risk INCREASE but never risk reduction
CRITICAL_RESTRICTIONS = frozenset({
    "BROKER_UNAVAILABLE", "STALE_DATA", "GO_UNKNOWN", "UNRESOLVED_ORDER", "RECONCILE_REQUIRED",
    "PROTECTIVE_MISSING", "ACCOUNT_STALE", "MANUAL_KILL", "MANUAL_BLOCK", "LEDGER_MISMATCH",
})


@dataclass(frozen=True)
class RiskPolicy:
    max_daily_loss_pct: float = 2.0
    max_weekly_loss_pct: float = 5.0
    max_dd_pct: float = 10.0  # lifetime hard limit
    restricted_dd_pct: float = 5.0  # drawdown trigger for RESTRICTED (old: max_dd/2)
    recovery_cooldown_min: float = 60.0
    recovery_min_minutes: float = 30.0
    recovery_size_multiplier: float = 0.25
    recovery_loss_budget_pct: float = 1.0
    max_recovery_attempts: int = 3
    recovery_exit_dd_pct: float = 2.5
    recovery_exit_day_loss_pct: float = 1.0
    recovery_progress_min_pct: float = 0.25  # evidence of recovery: equity must improve this much
    max_recovery_attempts_lifetime: int = 6  # experimental, never reset by a new epoch
    max_recovery_attempts_period: int = 3  # experimental, per UTC day
    manual_epoch_can_override_hard_limit: bool = False  # experimental, default: NO


@dataclass
class Restriction:
    code: str
    source: str = "OPERATIONAL"  # OPERATIONAL | MANUAL | EXECUTION
    since: str = ""
    detail: str = ""


@dataclass
class RiskEvent:
    event_id: str
    timestamp: str
    previous_state: str
    new_state: str
    reason_code: str
    active_restrictions: list[str]
    equity: str
    drawdown: str
    daily_loss: str
    weekly_loss: str
    risk_epoch_id: int
    allowed_actions: list[str]
    recovery_attempts: int = 0
    prev_state: str = ""
    next_state: str = ""

    def to_dict(self) -> dict[str, object]:
        return {"event_id": self.event_id, "timestamp": self.timestamp, "previous_state": self.previous_state,
                "new_state": self.new_state, "reason_code": self.reason_code,
                "active_restrictions": list(self.active_restrictions), "equity": self.equity,
                "drawdown": self.drawdown, "daily_loss": self.daily_loss, "weekly_loss": self.weekly_loss,
                "risk_epoch_id": self.risk_epoch_id, "allowed_actions": list(self.allowed_actions),
                "recovery_attempts": self.recovery_attempts}


@dataclass
class RiskMetrics:
    state: str
    lifetime_peak_equity: str
    lifetime_drawdown_pct: float
    risk_epoch_id: int
    risk_epoch_start_equity: str
    risk_epoch_peak_equity: str
    risk_epoch_drawdown_pct: float
    daily_start_equity: str
    daily_loss_pct: float
    weekly_start_equity: str
    weekly_loss_pct: float
    restricted_since: str | None
    halt_since: str | None
    recovery_since: str | None
    recovery_attempts: int
    recovery_loss_pct: float
    active_restrictions: list[str] = field(default_factory=list)
    recovery_attempts_lifetime: int = 0
    recovery_attempts_period: int = 0
    recovery_kind: str = "FINANCIAL"
    recovery_progress_pct: float = 0.0
    restart_pending: bool = False
    hard_limit_lock: bool = False


def _pct(from_: Decimal, to: Decimal) -> float:
    if from_ <= 0:
        return 0.0
    return float((from_ - to) / from_ * Decimal("100"))


def _iso(ts: datetime | None) -> str | None:
    return ts.isoformat() if ts is not None else None


class RiskStateMachine:
    def __init__(self, policy: RiskPolicy | None = None, *, max_dd_pct: float | None = None,
                 max_day_pct: float | None = None, max_week_pct: float | None = None) -> None:
        if policy is not None:
            self.policy = policy
        else:
            dd = 10.0 if max_dd_pct is None else max_dd_pct
            day = 2.0 if max_day_pct is None else max_day_pct
            week = 5.0 if max_week_pct is None else max_week_pct
            self.policy = RiskPolicy(max_daily_loss_pct=day, max_weekly_loss_pct=week, max_dd_pct=dd,
                                     restricted_dd_pct=dd / 2.0)
        self.state: RiskState = RiskState.NORMAL
        self.lifetime_peak: Decimal = Decimal("0")
        self.epoch_id: int = 1
        self.epoch_start: Decimal = Decimal("0")
        self.epoch_peak: Decimal = Decimal("0")
        self.day: str | None = None
        self.week: str | None = None
        self.day_start: Decimal = Decimal("0")
        self.week_start: Decimal = Decimal("0")
        self.restricted_since: datetime | None = None
        self.halt_since: datetime | None = None
        self.recovery_since: datetime | None = None
        self.recovery_start_equity: Decimal | None = None
        self.recovery_peak_equity: Decimal | None = None
        self.recovery_kind: str = "FINANCIAL"
        self.recovery_attempts: int = 0  # per epoch (kept for backward compatibility)
        self.recovery_attempts_lifetime: int = 0
        self.recovery_attempts_period: int = 0
        self.period_day: str | None = None
        self.restart_pending: bool = False
        self.restrictions: dict[str, Restriction] = {}
        self.events: list[RiskEvent] = []
        self.restored_block: bool = False
        self.pending_exposure: int = 0
        self.equity: Decimal = Decimal("0")
        self.initialized: bool = False
        self._listeners: list[Callable[[RiskEvent], None]] = []

    # ------------------------------------------------------------------ anchors / metrics
    def _ensure_started(self, equity: Decimal) -> None:
        if not self.initialized:
            self.initialized = True
            if self.lifetime_peak <= 0:
                self.lifetime_peak = equity
            if self.epoch_start <= 0:
                self.epoch_start = equity
            if self.epoch_peak <= 0:
                self.epoch_peak = equity
            if self.day_start <= 0:
                self.day_start = equity
            if self.week_start <= 0:
                self.week_start = equity

    def lifetime_drawdown_pct(self) -> float:
        return _pct(self.lifetime_peak, self.equity)

    def epoch_drawdown_pct(self) -> float:
        return _pct(self.epoch_peak, self.equity)

    def daily_loss_pct(self) -> float:
        return _pct(self.day_start, self.equity)

    def weekly_loss_pct(self) -> float:
        return _pct(self.week_start, self.equity)

    def recovery_loss_pct(self) -> float:
        if self.recovery_start_equity is None:
            return 0.0
        return _pct(self.recovery_start_equity, self.equity)

    def recovery_progress_pct(self) -> float:
        if self.recovery_start_equity is None or self.recovery_start_equity <= 0:
            return 0.0
        peak = self.recovery_peak_equity or self.recovery_start_equity
        return float((peak - self.recovery_start_equity) / self.recovery_start_equity * Decimal("100"))

    def metrics(self) -> RiskMetrics:
        return RiskMetrics(
            state=self.state.value, lifetime_peak_equity=str(self.lifetime_peak),
            lifetime_drawdown_pct=round(self.lifetime_drawdown_pct(), 6), risk_epoch_id=self.epoch_id,
            risk_epoch_start_equity=str(self.epoch_start), risk_epoch_peak_equity=str(self.epoch_peak),
            risk_epoch_drawdown_pct=round(self.epoch_drawdown_pct(), 6), daily_start_equity=str(self.day_start),
            daily_loss_pct=round(self.daily_loss_pct(), 6), weekly_start_equity=str(self.week_start),
            weekly_loss_pct=round(self.weekly_loss_pct(), 6), restricted_since=_iso(self.restricted_since),
            halt_since=_iso(self.halt_since), recovery_since=_iso(self.recovery_since),
            recovery_attempts=self.recovery_attempts, recovery_loss_pct=round(self.recovery_loss_pct(), 6),
            active_restrictions=self.active_restrictions(),
            recovery_attempts_lifetime=self.recovery_attempts_lifetime,
            recovery_attempts_period=self.recovery_attempts_period, recovery_kind=self.recovery_kind,
            recovery_progress_pct=round(self.recovery_progress_pct(), 6),
            restart_pending=self.restart_pending, hard_limit_lock=self.hard_limit_lock())

    def active_restrictions(self) -> list[str]:
        return sorted(self.restrictions)

    def has_critical_restriction(self) -> bool:
        return any(code in CRITICAL_RESTRICTIONS for code in self.restrictions)

    # ------------------------------------------------------------------ restrictions
    def set_restriction(self, code: str, detail: str = "", *, source: str = "OPERATIONAL",
                        ts: datetime | None = None) -> None:
        if code not in self.restrictions:
            self.restrictions[code] = Restriction(code=code, source=source, since=_iso(ts) or "", detail=detail)
            self._emit(self._event(f"restriction_added:{code}", self.state, self.state))

    def clear_restriction(self, code: str) -> None:
        if self.restrictions.pop(code, None) is not None:
            self._emit(self._event(f"restriction_removed:{code}", self.state, self.state))

    # ------------------------------------------------------------------ notifications
    def add_listener(self, fn: Callable[[RiskEvent], None]) -> None:
        self._listeners.append(fn)

    def _emit(self, event: RiskEvent) -> None:
        self.events.append(event)
        if len(self.events) > 200:
            self.events = self.events[-200:]
        for fn in self._listeners:
            fn(event)

    def _allowed_actions(self) -> list[str]:
        acts: list[str] = ["reduce", "exit", "stop_update", "cancel"]
        if self.allows_add():
            acts.append("add")
        if self.allows_entry():
            acts.append("entry")
        return acts

    def _event(self, reason: str, prev: RiskState, new: RiskState) -> RiskEvent:
        return RiskEvent(event_id=uuid.uuid4().hex, timestamp="", previous_state=prev.value,
                         new_state=new.value, reason_code=reason,
                         active_restrictions=self.active_restrictions(), equity=str(self.equity),
                         drawdown=str(round(self.lifetime_drawdown_pct(), 6)),
                         daily_loss=str(round(self.daily_loss_pct(), 6)),
                         weekly_loss=str(round(self.weekly_loss_pct(), 6)), risk_epoch_id=self.epoch_id,
                         allowed_actions=self._allowed_actions(), recovery_attempts=self.recovery_attempts)

    def _transition(self, new: RiskState, reason: str, ts: datetime | None = None) -> RiskState:
        if new is self.state:
            return self.state
        prev = self.state
        self.state = new
        if new is RiskState.RESTRICTED and self.restricted_since is None:
            self.restricted_since = ts or self.halt_since
        if new is RiskState.HALT and self.halt_since is None:
            self.halt_since = ts or self.restricted_since
        if new is RiskState.RECOVERY:
            self.restricted_since = None
            self.halt_since = None
        if new is RiskState.NORMAL:
            self.restricted_since = None
            self.halt_since = None
            self.recovery_since = None
            self.recovery_start_equity = None
        ev = self._event(reason, prev, new)
        ev.timestamp = _iso(ts) or ""
        ev.prev_state = prev.value
        ev.next_state = new.value
        self._emit(ev)
        return self.state

    def hard_limit_lock(self) -> bool:
        """True while the lifetime hard drawdown limit is in force (manual epochs can not lift it)."""
        return self.policy.max_dd_pct > 0 and self.lifetime_drawdown_pct() >= self.policy.max_dd_pct

    # ------------------------------------------------------------------ evaluate
    def refresh_metrics(self, *, equity: Decimal, day_start: Decimal | None = None,
                        week_start: Decimal | None = None, ts: datetime | None = None) -> None:
        """Revalue equity/peaks/anchors WITHOUT transitions or counter changes.

        For diagnostics only: callers must use evaluate() before authorizing new
        risk or persisting a newly executed order, so limit violations are processed.
        """
        self.equity = equity
        if equity > self.lifetime_peak:
            self.lifetime_peak = equity
        if equity > self.epoch_peak:
            self.epoch_peak = equity
        if self.recovery_start_equity is not None and (self.recovery_peak_equity is None
                                                       or equity > self.recovery_peak_equity):
            self.recovery_peak_equity = equity
        if day_start is not None and self.day_start <= 0:
            self.day_start = day_start
        if week_start is not None and self.week_start <= 0:
            self.week_start = week_start
        if ts is not None:
            today = ts.date().isoformat()
            iso = ts.isocalendar()
            week = f"{iso[0]}-{iso[1]:02d}"
            if self.day is not None and self.day != today:
                self.day = today
                self.day_start = equity
            if self.week is not None and self.week != week:
                self.week = week
                self.week_start = equity

    def evaluate(self, *, equity: Decimal, peak: Decimal | None = None, day_start: Decimal | None = None,
                 week_start: Decimal | None = None, emergency: bool = False,
                 ts: datetime | None = None) -> RiskState:
        self.equity = equity
        if day_start is not None and self.day_start <= 0:
            self.day_start = day_start
        if week_start is not None and self.week_start <= 0:
            self.week_start = week_start
        if peak is not None and peak > 0 and self.lifetime_peak <= 0:
            self.lifetime_peak = peak
            self.epoch_peak = peak
        self._ensure_started(equity)
        if peak is not None and peak > self.lifetime_peak:
            self.lifetime_peak = peak
        if equity > self.lifetime_peak:
            self.lifetime_peak = equity
        if equity > self.epoch_peak:
            self.epoch_peak = equity
        if ts is not None:
            today = ts.date().isoformat()
            if self.period_day != today:
                self.period_day = today
                self.recovery_attempts_period = 0
            iso = ts.isocalendar()
            week = f"{iso[0]}-{iso[1]:02d}"
            if self.day is None:
                # first evaluation: trust the anchors supplied by the caller (e.g. restored state)
                self.day = today
                self.day_start = day_start if day_start is not None else equity
            elif self.day != today:
                self.day = today
                self.day_start = equity
            if self.week is None:
                self.week = week
                self.week_start = week_start if week_start is not None else equity
            elif self.week != week:
                self.week = week
                self.week_start = equity
        else:
            if day_start is not None:
                self.day_start = day_start
            if week_start is not None:
                self.week_start = week_start

        if emergency:
            self.set_restriction("MANUAL_KILL", "emergency flag", source="MANUAL", ts=ts)
        else:
            self.clear_restriction("MANUAL_KILL")

        dd_life = self.lifetime_drawdown_pct()
        dd_epoch = self.epoch_drawdown_pct()
        day_loss = self.daily_loss_pct()
        week_loss = self.weekly_loss_pct()
        hard = dd_life >= self.policy.max_dd_pct
        halt_cause = hard or week_loss >= self.policy.max_weekly_loss_pct
        dd_cause = dd_epoch >= self.policy.restricted_dd_pct
        restricted_cause = day_loss >= self.policy.max_daily_loss_pct or dd_cause

        if emergency or self.state is RiskState.EMERGENCY and emergency:
            return self._transition(RiskState.EMERGENCY, "emergency", ts)
        if self.state is RiskState.EMERGENCY:
            return self.state  # only an explicit clear_emergency() leaves EMERGENCY

        if self.state is RiskState.RECOVERY:
            if self.recovery_start_equity is not None and (self.recovery_peak_equity is None
                                                            or equity > self.recovery_peak_equity):
                self.recovery_peak_equity = equity
            if halt_cause:
                return self._transition(RiskState.HALT, "hard_limit" if hard else "weekly_loss", ts)
            if restricted_cause:
                return self._transition(RiskState.RESTRICTED, "recovery_failed_limits", ts)
            if self.recovery_loss_pct() >= self.policy.recovery_loss_budget_pct:
                return self._transition(RiskState.RESTRICTED, "recovery_failed_loss_budget", ts)
            # completion needs evidence of recovery, not only elapsed time:
            # equity must have improved by recovery_progress_min_pct since the recovery start,
            progress_ok = self.recovery_progress_pct() >= self.policy.recovery_progress_min_pct
            if (ts is not None and self.recovery_since is not None
                    and dd_epoch <= self.policy.recovery_exit_dd_pct
                    and day_loss < self.policy.recovery_exit_day_loss_pct
                    and progress_ok
                    and (ts - self.recovery_since) >= timedelta(minutes=self.policy.recovery_min_minutes)):
                return self._transition(RiskState.NORMAL, "recovery_complete", ts)
            return self.state

        if halt_cause:
            return self._transition(RiskState.HALT, "hard_limit_lifetime" if hard else "weekly_loss", ts)
        if restricted_cause:
            return self._transition(RiskState.RESTRICTED,
                                    "drawdown" if dd_cause else "daily_loss", ts)
        if self.state in (RiskState.RESTRICTED, RiskState.HALT):
            # no direct return to NORMAL: the only exit is RECOVERY (request_recovery) or a manual release
            return self.state
        if self.state is RiskState.NORMAL:
            return self.state
        return self.state

    # ------------------------------------------------------------------ recovery
    def grant_risk_epoch(self, now: datetime | None = None, equity: Decimal | None = None) -> int:
        """Manual approval: start a new risk epoch (lifetime peak is NEVER reset)."""
        if equity is not None:
            self.equity = equity
        self.epoch_id += 1
        self.epoch_start = self.equity
        self.epoch_peak = self.equity
        self.recovery_attempts = 0  # epoch counter only; lifetime/period budgets are kept
        self.restricted_since = None
        self.halt_since = None
        self.recovery_since = None
        self.recovery_start_equity = None
        return self.epoch_id

    def request_automatic_recovery(self, now: datetime, *, conditions_ok: bool = True) -> RiskState:
        """Do not spend automatic recovery attempts while a financial limit still binds."""
        if (self.daily_loss_pct() >= self.policy.max_daily_loss_pct
                or self.weekly_loss_pct() >= self.policy.max_weekly_loss_pct):
            return self.state
        return self.request_recovery(now, conditions_ok=conditions_ok)

    def request_recovery(self, now: datetime, *, conditions_ok: bool = True,
                         manual_epoch_approved: bool = False) -> RiskState:
        if self.state not in (RiskState.RESTRICTED, RiskState.HALT):
            return self.state
        dd_cause = (self.epoch_drawdown_pct() >= self.policy.restricted_dd_pct
                    or self.lifetime_drawdown_pct() >= self.policy.restricted_dd_pct)
        hard = self.lifetime_drawdown_pct() >= self.policy.max_dd_pct
        if not conditions_ok:
            return self.state
        if hard:
            # HATS-RISK-001: the lifetime hard limit is never lifted by a manual epoch
            if not self.policy.manual_epoch_can_override_hard_limit:
                return self.state
            if not manual_epoch_approved:
                return self.state
        elif dd_cause and not manual_epoch_approved:
            return self.state  # epoch drawdown can not be bypassed automatically
        since = self.halt_since or self.restricted_since
        if since is not None and (now - since) < timedelta(minutes=self.policy.recovery_cooldown_min):
            return self.state
        if self.recovery_attempts >= self.policy.max_recovery_attempts:
            return self.state
        if self.recovery_attempts_lifetime >= self.policy.max_recovery_attempts_lifetime:
            return self.state
        if self.recovery_attempts_period >= self.policy.max_recovery_attempts_period:
            return self.state
        if manual_epoch_approved and (dd_cause or hard):
            self.grant_risk_epoch(now, self.equity)
        self.restored_block = False
        self.recovery_attempts += 1
        self.recovery_attempts_lifetime += 1
        self.recovery_attempts_period += 1
        self.recovery_since = now
        self.recovery_start_equity = self.equity
        self.recovery_peak_equity = self.equity
        self.recovery_kind = "FINANCIAL"
        return self._transition(RiskState.RECOVERY, "recovery_granted", now)

    def apply_cash_flow(self, amount: Decimal) -> None:
        """External deposit (+) / withdrawal (-): shifts every anchor so it is not read as P&L."""
        self.lifetime_peak += amount
        self.epoch_start += amount
        self.epoch_peak += amount
        self.day_start += amount
        self.week_start += amount
        if self.recovery_start_equity is not None:
            self.recovery_start_equity += amount
        self.equity += amount

    def complete_operational_recovery(self, now: datetime, *, approved: bool = False) -> RiskState:
        """Operator-driven operational exit from RECOVERY (does not claim financial recovery)."""
        if self.state is not RiskState.RECOVERY or not approved:
            return self.state
        if self.has_critical_restriction() or self.hard_limit_lock():
            return self.state
        self.recovery_kind = "OPERATIONAL"
        return self._transition(RiskState.NORMAL, "recovery_operational_manual", now)

    def confirm_reconciliation(self) -> None:
        """Called by a loop after a successful broker reconciliation (startup gate)."""
        self.restart_pending = False

    def allows_protective_cancel(self, *, safe_replacement_in_place: bool = False) -> bool:
        """Active protection may be cancelled only when a safe replacement already exists."""
        return bool(safe_replacement_in_place)

    def clear_emergency(self, now: datetime, *, approved: bool = False) -> RiskState:
        if self.state is not RiskState.EMERGENCY or not approved:
            return self.state
        self.clear_restriction("MANUAL_KILL")
        dd_cause = (self.epoch_drawdown_pct() >= self.policy.restricted_dd_pct
                    or self.lifetime_drawdown_pct() >= self.policy.restricted_dd_pct)
        day_cause = self.daily_loss_pct() >= self.policy.max_daily_loss_pct
        week_cause = self.weekly_loss_pct() >= self.policy.max_weekly_loss_pct
        if week_cause or self.lifetime_drawdown_pct() >= self.policy.max_dd_pct:
            return self._transition(RiskState.HALT, "emergency_cleared_financial_halt", now)
        if dd_cause or day_cause:
            self.restricted_since = now
            return self._transition(RiskState.RESTRICTED, "emergency_cleared_financial", now)
        return self._transition(RiskState.NORMAL, "emergency_cleared_manual", now)

    # ------------------------------------------------------------------ authorization
    def allows_entry(self) -> bool:
        return (self.state in (RiskState.NORMAL, RiskState.RECOVERY)
                and not self.has_critical_restriction() and not self.restart_pending
                and not self.hard_limit_lock())

    def allows_add(self) -> bool:
        return (self.state is RiskState.NORMAL and not self.has_critical_restriction()
                and not self.restart_pending and not self.hard_limit_lock())

    def allows_cancel_risk_order(self) -> bool:
        """Cancelling an order that increases risk is always allowed (it reduces exposure)."""
        return True

    def allows_reduce(self) -> bool:
        return True

    def allows_exit(self) -> bool:
        return True

    def allows_stop_update(self) -> bool:
        return True

    def allows_cancel(self) -> bool:
        return True

    def allows_new_risk(self) -> bool:
        return self.allows_entry()

    def effective_size_multiplier(self) -> float:
        if self.has_critical_restriction() or self.restart_pending or self.hard_limit_lock():
            return 0.0
        if self.state is RiskState.NORMAL:
            return 1.0
        if self.state is RiskState.RECOVERY:
            return self.policy.recovery_size_multiplier
        return 0.0

    def set_pending_exposure(self, qty: int) -> None:
        self.pending_exposure = max(int(qty), 0)

    def size_cap(self, open_qty: int, max_quantity: int) -> int:
        return max(0, int(max_quantity) - int(open_qty) - int(self.pending_exposure))

    # ------------------------------------------------------------------ persistence
    def to_dict(self) -> dict[str, object]:
        return {
            "schema": 2, "state": self.state.value, "policy": self.policy.__dict__,
            "lifetime_peak": str(self.lifetime_peak), "epoch_id": self.epoch_id,
            "epoch_start": str(self.epoch_start), "epoch_peak": str(self.epoch_peak),
            "day": self.day, "week": self.week, "day_start": str(self.day_start),
            "week_start": str(self.week_start), "restricted_since": _iso(self.restricted_since),
            "halt_since": _iso(self.halt_since), "recovery_since": _iso(self.recovery_since),
            "recovery_start_equity": None if self.recovery_start_equity is None else str(self.recovery_start_equity),
            "recovery_attempts": self.recovery_attempts, "restored_block": self.restored_block,
            "recovery_attempts_lifetime": self.recovery_attempts_lifetime,
            "recovery_attempts_period": self.recovery_attempts_period, "period_day": self.period_day,
            "recovery_kind": self.recovery_kind,
            "recovery_peak_equity": None if self.recovery_peak_equity is None
            else str(self.recovery_peak_equity),
            "restrictions": {k: {"code": v.code, "source": v.source, "since": v.since, "detail": v.detail}
                             for k, v in self.restrictions.items()},
            "events": [e.to_dict() for e in self.events[-50:]],
        }

    def restore(self, data: Mapping[str, object]) -> None:
        if not data:
            self.state = RiskState.HALT
            self.restored_block = True
            return
        state_val = data.get("state")
        try:
            self.state = RiskState(str(state_val)) if state_val is not None else self.state
        except ValueError:
            self.state = RiskState.HALT  # corrupted state: fail-closed
        if data.get("schema") != 2:
            # legacy v1: only the state was persisted -> treat as a restored block
            self.restored_block = self.state is not RiskState.NORMAL
            self.initialized = False
            return
        self.restored_block = bool(data.get("restored_block", False)) or self.state is not RiskState.NORMAL
        self.restart_pending = True  # no trading until a loop confirms reconciliation
        try:
            peak = Decimal(str(data.get("lifetime_peak", self.lifetime_peak)))
        except Exception:  # noqa: BLE001 - corrupted numeric state
            peak = Decimal("-1")
        if not peak.is_finite() or peak < 0:
            self.state = RiskState.HALT
            self.restored_block = True
            return
        self.lifetime_peak = peak
        self.lifetime_peak = Decimal(str(data.get("lifetime_peak", self.lifetime_peak)))
        self.epoch_id = int(str(data.get("epoch_id", self.epoch_id)))
        self.epoch_start = Decimal(str(data.get("epoch_start", self.epoch_start)))
        self.epoch_peak = Decimal(str(data.get("epoch_peak", self.epoch_peak)))
        self.day = None if data.get("day") is None else str(data.get("day"))
        self.week = None if data.get("week") is None else str(data.get("week"))
        self.day_start = Decimal(str(data.get("day_start", self.day_start)))
        self.week_start = Decimal(str(data.get("week_start", self.week_start)))
        for name in ("restricted_since", "halt_since", "recovery_since"):
            raw = data.get(name)
            setattr(self, name, datetime.fromisoformat(str(raw)) if raw else None)
        raw_rec = data.get("recovery_start_equity")
        self.recovery_start_equity = None if raw_rec is None else Decimal(str(raw_rec))
        self.recovery_attempts = int(str(data.get("recovery_attempts", 0)))
        self.recovery_attempts_lifetime = int(str(data.get("recovery_attempts_lifetime", 0)))
        self.recovery_attempts_period = int(str(data.get("recovery_attempts_period", 0)))
        self.period_day = None if data.get("period_day") is None else str(data.get("period_day"))
        self.recovery_kind = str(data.get("recovery_kind", "FINANCIAL"))
        raw_rp = data.get("recovery_peak_equity")
        self.recovery_peak_equity = None if raw_rp is None else Decimal(str(raw_rp))
        raw_res = data.get("restrictions", {})
        if isinstance(raw_res, Mapping):
            self.restrictions = {}
            for k, v in raw_res.items():
                if isinstance(v, Mapping):
                    self.restrictions[str(k)] = Restriction(
                        code=str(v.get("code", k)), source=str(v.get("source", "OPERATIONAL")),
                        since=str(v.get("since", "")), detail=str(v.get("detail", "")))
        self.initialized = True


__all__ = ["CRITICAL_RESTRICTIONS", "Restriction", "RiskEvent", "RiskMetrics", "RiskPolicy", "RiskState",
           "RiskStateMachine"]
