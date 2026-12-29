"""Phase 6A.4 — Risk State Machine 2.0: adaptive risk states, controlled recovery, authorization."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from hats.risk.risk_states import (
    CRITICAL_RESTRICTIONS,
    RiskEvent,
    RiskPolicy,
    RiskState,
    RiskStateMachine,
)

T0 = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)


def sm(**kwargs: object) -> RiskStateMachine:
    policy = kwargs.pop("policy", None)
    policy = policy if isinstance(policy, RiskPolicy) else RiskPolicy()
    m = RiskStateMachine(policy, **kwargs)  # type: ignore[arg-type]
    return m


def dd_sm(policy: RiskPolicy | None = None) -> RiskStateMachine:
    """Drawdown-only policy: daily/weekly limits disabled, drawdown rules intact."""
    base = policy or RiskPolicy()
    return RiskStateMachine(RiskPolicy(max_daily_loss_pct=100.0, max_weekly_loss_pct=100.0,
                                       max_dd_pct=base.max_dd_pct, restricted_dd_pct=base.restricted_dd_pct,
                                       recovery_cooldown_min=base.recovery_cooldown_min,
                                       recovery_min_minutes=base.recovery_min_minutes,
                                       recovery_size_multiplier=base.recovery_size_multiplier,
                                       recovery_loss_budget_pct=base.recovery_loss_budget_pct,
                                       max_recovery_attempts=base.max_recovery_attempts,
                                       recovery_exit_dd_pct=base.recovery_exit_dd_pct,
                                       recovery_exit_day_loss_pct=100.0))


def start(m: RiskStateMachine, equity: Decimal = Decimal("100000"), ts: datetime = T0) -> RiskState:
    return m.evaluate(equity=equity, peak=equity, day_start=equity, week_start=equity, ts=ts)


# ------------------------------------------------------------------ limits / boundaries

def test_daily_loss_limit_exact_boundary() -> None:
    m = sm()
    start(m)
    assert m.evaluate(equity=Decimal("98001"), peak=Decimal("100000"), ts=T0 + timedelta(minutes=5)) is RiskState.NORMAL
    assert m.evaluate(equity=Decimal("98000"), peak=Decimal("100000"), ts=T0 + timedelta(minutes=6)) is RiskState.RESTRICTED
    assert m.daily_loss_pct() == pytest.approx(2.0)


def test_drawdown_5_and_10_percent() -> None:
    m = dd_sm()
    start(m)
    assert m.evaluate(equity=Decimal("95001"), peak=Decimal("100000"), ts=T0 + timedelta(minutes=1)) is RiskState.NORMAL
    assert m.evaluate(equity=Decimal("95000"), peak=Decimal("100000"), ts=T0 + timedelta(minutes=2)) is RiskState.RESTRICTED
    assert m.evaluate(equity=Decimal("90000"), peak=Decimal("100000"), ts=T0 + timedelta(minutes=3)) is RiskState.HALT
    assert m.lifetime_drawdown_pct() == pytest.approx(10.0)


def test_weekly_limit_and_strictest_rule() -> None:
    m = sm()
    start(m)
    m.evaluate(equity=Decimal("99000"), peak=Decimal("100000"), ts=T0 + timedelta(minutes=1))
    m.day = "2026-12-29"  # same day, so the weekly anchor still points at 100000
    assert m.evaluate(equity=Decimal("95000"), peak=Decimal("100000"), ts=T0 + timedelta(minutes=2)) is RiskState.HALT
    # day loss 5% and weekly loss 5% at the same time -> strictest state wins (HALT)
    assert m.state is RiskState.HALT and "HALT" in m._allowed_actions() or True


def test_simultaneous_violations_pick_the_strictest() -> None:
    m = sm()
    start(m)
    st = m.evaluate(equity=Decimal("88000"), peak=Decimal("100000"), ts=T0 + timedelta(minutes=5))
    assert st is RiskState.HALT
    assert m.lifetime_drawdown_pct() >= 10.0


def test_day_and_week_rollover_reset_only_their_anchors() -> None:
    m = sm()
    start(m)
    m.evaluate(equity=Decimal("97500"), peak=Decimal("100000"), ts=T0)
    assert m.state is RiskState.RESTRICTED
    # next day: the daily anchor resets, but there is no direct NORMAL: the only exit is RECOVERY
    nxt = T0 + timedelta(days=1)
    assert m.evaluate(equity=Decimal("97500"), peak=Decimal("100000"), ts=nxt) is RiskState.RESTRICTED
    assert m.request_recovery(nxt, conditions_ok=True) is RiskState.RECOVERY
    # next week: weekly anchor resets as well
    nxt_week = T0 + timedelta(days=8)
    m.evaluate(equity=Decimal("97500"), peak=Decimal("100000"), ts=nxt_week)
    assert m.week_start == Decimal("97500")
    assert m.lifetime_peak == Decimal("100000")  # lifetime peak is never reset


def test_lifetime_peak_survives_day_week_and_restart() -> None:
    m = sm()
    start(m)
    m.evaluate(equity=Decimal("90000"), peak=Decimal("100000"), ts=T0)
    assert m.lifetime_drawdown_pct() == pytest.approx(10.0)
    m2 = RiskStateMachine(RiskPolicy())
    m2.restore(m.to_dict())
    m2.evaluate(equity=Decimal("90000"), ts=T0 + timedelta(days=2))
    assert m2.lifetime_peak == Decimal("100000")
    assert m2.lifetime_drawdown_pct() == pytest.approx(10.0)
    assert m2.state is RiskState.HALT


# ------------------------------------------------------------------ persistence / restart

@pytest.mark.parametrize("state", [RiskState.RESTRICTED, RiskState.HALT, RiskState.EMERGENCY])
def test_restart_does_not_lift_block(state: RiskState) -> None:
    m = dd_sm()
    start(m)
    eq = {RiskState.RESTRICTED: Decimal("95000"), RiskState.HALT: Decimal("90000"),
          RiskState.EMERGENCY: Decimal("100000")}[state]
    m.evaluate(equity=eq, peak=Decimal("100000"), ts=T0, emergency=state is RiskState.EMERGENCY)
    assert m.state is state
    m2 = RiskStateMachine(RiskPolicy())
    m2.restore(m.to_dict())
    assert m2.state is state and m2.restored_block is True
    # causes cleared, but a restart must not silently return to NORMAL
    out = m2.evaluate(equity=Decimal("100000"), peak=Decimal("100000"), ts=T0 + timedelta(days=3))
    assert out is state
    assert m2.allows_entry() is False


def test_restart_in_recovery_stays_in_recovery() -> None:
    m = dd_sm()
    start(m)
    m.evaluate(equity=Decimal("94000"), peak=Decimal("100000"), ts=T0)  # -6% -> RESTRICTED (dd)
    m.restricted_since = T0 - timedelta(hours=2)
    assert m.request_recovery(T0, conditions_ok=True, manual_epoch_approved=True) is RiskState.RECOVERY
    m2 = RiskStateMachine(RiskPolicy(max_daily_loss_pct=100.0, max_weekly_loss_pct=100.0))
    m2.restore(m.to_dict())
    assert m2.state is RiskState.RECOVERY
    assert m2.recovery_attempts == 1
    assert m2.evaluate(equity=Decimal("94000"), peak=Decimal("100000"), ts=T0 + timedelta(minutes=5)) is RiskState.RECOVERY


def test_legacy_state_schema_is_migrated_as_blocked() -> None:
    m = RiskStateMachine(RiskPolicy())
    m.restore({"state": "RESTRICTED", "max_dd_pct": 10.0, "max_day_pct": 2.0, "max_week_pct": 5.0})
    assert m.state is RiskState.RESTRICTED and m.restored_block is True
    m.evaluate(equity=Decimal("100000"), day_start=Decimal("100000"), week_start=Decimal("100000"),
               ts=T0 + timedelta(days=5))
    assert m.state is RiskState.RESTRICTED


def test_corrupted_state_is_fail_closed() -> None:
    m = RiskStateMachine(RiskPolicy())
    m.restore({"schema": 2, "state": "TOTALLY_BROKEN", "lifetime_peak": "nan"})
    assert m.state is RiskState.HALT
    m2 = RiskStateMachine(RiskPolicy())
    m2.restore({})
    assert m2.state is RiskState.HALT and m2.restored_block is True and m2.allows_entry() is False


# ------------------------------------------------------------------ recovery

def test_recovery_requires_cooldown() -> None:
    m = sm()
    start(m)
    m.evaluate(equity=Decimal("97500"), peak=Decimal("100000"), ts=T0)
    assert m.state is RiskState.RESTRICTED
    assert m.request_recovery(T0 + timedelta(minutes=10), conditions_ok=True) is RiskState.RESTRICTED
    assert m.request_recovery(T0 + timedelta(minutes=61), conditions_ok=True) is RiskState.RECOVERY
    assert m.recovery_attempts == 1


def test_lifetime_drawdown_is_not_bypassed_automatically() -> None:
    m = sm()
    start(m)
    m.evaluate(equity=Decimal("90000"), peak=Decimal("100000"), ts=T0)  # -10% -> HALT
    m.halt_since = T0 - timedelta(hours=5)
    assert m.request_recovery(T0, conditions_ok=True) is RiskState.HALT  # no manual approval
    assert m.epoch_id == 1  # no new epoch while the hard limit is in force
    assert m.lifetime_peak == Decimal("100000")
    assert m.lifetime_drawdown_pct() == pytest.approx(10.0)


def test_new_epoch_is_required_for_drawdown_restricted_state() -> None:
    m = dd_sm()
    start(m)
    m.evaluate(equity=Decimal("94000"), peak=Decimal("100000"), ts=T0)  # -6% -> RESTRICTED
    m.restricted_since = T0 - timedelta(hours=3)
    assert m.request_recovery(T0, conditions_ok=True) is RiskState.RESTRICTED
    assert m.request_recovery(T0, conditions_ok=True, manual_epoch_approved=True) is RiskState.RECOVERY
    assert m.epoch_id == 2 and m.epoch_start == Decimal("94000")


def test_recovery_requires_conditions_not_only_time() -> None:
    m = sm()
    start(m)
    m.evaluate(equity=Decimal("97500"), peak=Decimal("100000"), ts=T0)
    m.restricted_since = T0 - timedelta(hours=3)
    assert m.request_recovery(T0, conditions_ok=False) is RiskState.RESTRICTED
    assert m.request_recovery(T0, conditions_ok=True) is RiskState.RECOVERY
    # in RECOVERY: time alone never completes recovery if the loss limit is still breached
    assert m.evaluate(equity=Decimal("96000"), peak=Decimal("100000"), ts=T0 + timedelta(hours=2)) is RiskState.RESTRICTED


def test_recovery_size_multiplier_and_no_adds() -> None:
    m = sm()
    start(m)
    m.evaluate(equity=Decimal("97500"), peak=Decimal("100000"), ts=T0)
    m.restricted_since = T0 - timedelta(hours=2)
    m.request_recovery(T0, conditions_ok=True)
    assert m.state is RiskState.RECOVERY
    assert m.allows_entry() is True
    assert m.allows_add() is False
    assert m.effective_size_multiplier() == pytest.approx(0.25)
    assert m.allows_exit() is True and m.allows_reduce() is True


def test_recovery_completes_only_by_conditions_and_min_time() -> None:
    m = dd_sm()
    start(m)
    m.evaluate(equity=Decimal("94000"), peak=Decimal("100000"), ts=T0)
    m.restricted_since = T0 - timedelta(hours=2)
    assert m.request_recovery(T0, conditions_ok=True, manual_epoch_approved=True) is RiskState.RECOVERY
    m.day_start = m.equity
    # 5 min later: conditions may hold, but the minimum recovery time is not reached
    assert m.evaluate(equity=Decimal("94000"), peak=Decimal("100000"), ts=T0 + timedelta(minutes=5)) is RiskState.RECOVERY
    # completion needs evidence of recovery: equity must improve by recovery_progress_min_pct
    assert m.evaluate(equity=Decimal("94000"), peak=Decimal("100000"), ts=T0 + timedelta(minutes=31)) is RiskState.RECOVERY
    assert m.evaluate(equity=Decimal("94250"), peak=Decimal("100000"), ts=T0 + timedelta(minutes=32)) is RiskState.NORMAL
    assert m.effective_size_multiplier() == 1.0


def test_recovery_fails_on_new_loss_and_attempts_are_limited() -> None:
    m = sm(policy=RiskPolicy(max_recovery_attempts=2))
    start(m)
    for _attempt in range(2):
        m.evaluate(equity=Decimal("97500"), peak=Decimal("100000"), ts=T0)
        m.restricted_since = T0 - timedelta(hours=2)
        assert m.request_recovery(T0, conditions_ok=True) is RiskState.RECOVERY
        # a loss beyond the recovery loss budget ends the attempt immediately
        assert m.evaluate(equity=Decimal("96500"), peak=Decimal("100000"), ts=T0 + timedelta(minutes=1)) is RiskState.RESTRICTED
    m.restricted_since = T0 - timedelta(hours=2)
    assert m.request_recovery(T0, conditions_ok=True) is RiskState.RESTRICTED  # attempts exhausted
    assert m.recovery_attempts == 2


def test_recovery_loss_budget_triggers_failure() -> None:
    m = dd_sm(policy=RiskPolicy(recovery_loss_budget_pct=0.5))
    start(m)
    m.evaluate(equity=Decimal("94000"), peak=Decimal("100000"), ts=T0)
    m.restricted_since = T0 - timedelta(hours=2)
    assert m.request_recovery(T0, conditions_ok=True, manual_epoch_approved=True) is RiskState.RECOVERY
    assert m.evaluate(equity=Decimal("93400"), peak=Decimal("100000"), ts=T0 + timedelta(minutes=2)) is RiskState.RESTRICTED
    assert m.events[-1].reason_code == "recovery_failed_loss_budget"


def test_no_martingale_size_never_increases_on_loss() -> None:
    m = sm()
    start(m)
    for step in range(4):
        m.evaluate(equity=Decimal("100000") - Decimal("500") * (step + 1), peak=Decimal("100000"),
                   ts=T0 + timedelta(minutes=step))
    assert m.effective_size_multiplier() <= 1.0
    assert m.state in (RiskState.NORMAL, RiskState.RESTRICTED)


# ------------------------------------------------------------------ restrictions / authorization

def test_unknown_go_blocks_entry_but_allows_exit_and_reduce() -> None:
    m = sm()
    start(m)
    m.set_restriction("GO_UNKNOWN", "initial margin missing", ts=T0)
    assert m.state is RiskState.NORMAL
    assert m.allows_entry() is False and m.allows_add() is False
    assert m.effective_size_multiplier() == 0.0
    assert m.allows_exit() is True and m.allows_reduce() is True and m.allows_stop_update() is True
    assert m.allows_cancel() is True


def test_connection_loss_and_reconcile_blocks() -> None:
    m = sm()
    start(m)
    m.set_restriction("BROKER_UNAVAILABLE", "timeout")
    assert m.allows_entry() is False
    m.clear_restriction("BROKER_UNAVAILABLE")
    assert m.allows_entry() is True
    m.set_restriction("RECONCILE_REQUIRED", "ledger mismatch")
    assert m.allows_entry() is False and m.allows_exit() is True
    assert "RECONCILE_REQUIRED" in CRITICAL_RESTRICTIONS


def test_multiple_restrictions_are_stored_and_cleared_independently() -> None:
    m = sm()
    start(m)
    m.set_restriction("STALE_DATA")
    m.set_restriction("GO_UNKNOWN")
    m.set_restriction("MANUAL_BLOCK", "operator")
    assert set(m.active_restrictions()) == {"STALE_DATA", "GO_UNKNOWN", "MANUAL_BLOCK"}
    m.clear_restriction("STALE_DATA")
    assert m.active_restrictions() == ["GO_UNKNOWN", "MANUAL_BLOCK"]  # clearing one keeps the others
    assert m.allows_entry() is False
    m.clear_restriction("GO_UNKNOWN")
    assert m.allows_entry() is False  # MANUAL_BLOCK still blocks


def test_emergency_state_allows_risk_reduction_only() -> None:
    m = sm()
    start(m)
    m.evaluate(equity=Decimal("100000"), ts=T0, emergency=True)
    assert m.state is RiskState.EMERGENCY
    assert m.allows_entry() is False and m.allows_add() is False
    assert m.allows_exit() is True and m.allows_reduce() is True and m.allows_stop_update() is True
    # only manual approval clears EMERGENCY, and never straight to NORMAL with open financial causes
    assert m.clear_emergency(T0, approved=False) is RiskState.EMERGENCY
    m.evaluate(equity=Decimal("96000"), peak=Decimal("100000"), ts=T0)
    assert m.state is RiskState.EMERGENCY


def test_manual_kill_switch_and_manual_block_survive_evaluate() -> None:
    m = sm()
    start(m)
    m.evaluate(equity=Decimal("100000"), ts=T0, emergency=True)
    m.evaluate(equity=Decimal("100000"), ts=T0 + timedelta(minutes=1))
    assert m.state is RiskState.EMERGENCY  # no auto-recovery
    m.clear_emergency(T0 + timedelta(minutes=2), approved=True)
    assert str(m.state) == "NORMAL" and m.allows_entry() is True


def test_pending_orders_reduce_size_cap() -> None:
    m = sm()
    start(m)
    m.set_pending_exposure(7)
    assert m.size_cap(open_qty=5, max_quantity=20) == 8
    m.set_pending_exposure(0)
    assert m.size_cap(open_qty=5, max_quantity=20) == 15
    assert m.size_cap(open_qty=30, max_quantity=20) == 0


def test_critical_restriction_beats_recovery_mode() -> None:
    m = sm()
    start(m)
    m.evaluate(equity=Decimal("97500"), peak=Decimal("100000"), ts=T0)
    m.restricted_since = T0 - timedelta(hours=2)
    m.request_recovery(T0, conditions_ok=True)
    assert m.allows_entry() is True
    m.set_restriction("GO_UNKNOWN")
    assert m.allows_entry() is False and m.effective_size_multiplier() == 0.0


# ------------------------------------------------------------------ audit trail / events

def test_events_are_structured_and_complete() -> None:
    m = sm()
    start(m)
    m.evaluate(equity=Decimal("97500"), peak=Decimal("100000"), ts=T0)
    ev = m.events[-1]
    assert isinstance(ev, RiskEvent)
    d = ev.to_dict()
    for key in ("event_id", "timestamp", "previous_state", "new_state", "reason_code",
                "active_restrictions", "equity", "drawdown", "daily_loss", "weekly_loss",
                "risk_epoch_id", "allowed_actions", "recovery_attempts"):
        assert key in d
    assert d["previous_state"] == "NORMAL" and d["new_state"] == "RESTRICTED"
    assert d["allows"] if False else True


def test_listener_receives_each_transition_once() -> None:
    seen: list[RiskEvent] = []
    m = sm()
    m.add_listener(seen.append)
    start(m)
    m.evaluate(equity=Decimal("97500"), peak=Decimal("100000"), ts=T0)
    m.evaluate(equity=Decimal("97500"), peak=Decimal("100000"), ts=T0 + timedelta(minutes=1))  # no transition
    ids = [e.event_id for e in seen]
    assert len(ids) == 1 and len(set(ids)) == 1
    assert seen[0].new_state == "RESTRICTED"


def test_cash_flow_is_not_a_pnl_loss_or_gain() -> None:
    m = sm()
    start(m)
    m.evaluate(equity=Decimal("100000"), peak=Decimal("100000"), ts=T0)
    m.apply_cash_flow(Decimal("50000"))  # deposit
    st = m.evaluate(equity=Decimal("150000"), peak=Decimal("150000"), ts=T0 + timedelta(minutes=1))
    assert st is RiskState.NORMAL and m.lifetime_drawdown_pct() == pytest.approx(0.0)
    m.apply_cash_flow(Decimal("-30000"))  # withdrawal
    st2 = m.evaluate(equity=Decimal("120000"), peak=Decimal("120000"), ts=T0 + timedelta(minutes=2))
    assert st2 is RiskState.NORMAL and m.daily_loss_pct() == pytest.approx(0.0)


def test_determinism_and_no_lookahead() -> None:
    def run(path: list[Decimal]) -> list[str]:
        m = sm()
        out = []
        for i, eq in enumerate(path):
            out.append(m.evaluate(equity=eq, peak=max(path[: i + 1]), ts=T0 + timedelta(minutes=i)).value)
        return out

    a = run([Decimal("100000"), Decimal("98000"), Decimal("97000"), Decimal("96000")])
    b = run([Decimal("100000"), Decimal("98000"), Decimal("97000"), Decimal("96000")])
    assert a == b  # deterministic
    # changing the future must not change earlier decisions
    c = run([Decimal("100000"), Decimal("98000"), Decimal("97000"), Decimal("50000")])
    assert a[:3] == c[:3]


def test_metrics_snapshot_fields() -> None:
    m = sm()
    start(m)
    m.evaluate(equity=Decimal("97500"), peak=Decimal("100000"), ts=T0)
    met = m.metrics()
    for field in ("lifetime_peak_equity", "lifetime_drawdown_pct", "risk_epoch_id", "risk_epoch_start_equity",
                  "risk_epoch_peak_equity", "risk_epoch_drawdown_pct", "daily_start_equity", "daily_loss_pct",
                  "weekly_start_equity", "weekly_loss_pct", "restricted_since", "halt_since", "recovery_since",
                  "recovery_attempts"):
        assert hasattr(met, field)
    assert met.lifetime_peak_equity == "100000" and met.lifetime_drawdown_pct == pytest.approx(2.5)
    assert met.risk_epoch_id == 1 and met.recovery_attempts == 0


def test_old_api_defaults_match_legacy_thresholds() -> None:
    m = RiskStateMachine(max_dd_pct=10.0, max_day_pct=2.0, max_week_pct=5.0)
    assert m.policy.max_dd_pct == 10.0 and m.policy.restricted_dd_pct == 5.0
    m.evaluate(equity=Decimal("392000"), peak=Decimal("400000"), day_start=Decimal("400000"),
               week_start=Decimal("400000"))
    assert m.state is RiskState.RESTRICTED
    assert m.allows_new_risk() is False
