from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from hats.core.replay import SignalRow, run_replay
from hats.core.trading_core import (
    Action,
    Bar,
    CoreConfig,
    Decision,
    FillEvent,
    HistoricalFillAdapter,
    PaperFillAdapter,
    PortfolioLedger,
    PositionState,
    PositionStateMachine,
    RiskState,
    RiskStateMachine,
    TradeDecisionEngine,
)


def _bars(n: int = 120) -> list[Bar]:
    t0 = datetime(2026, 12, 29, 7, 0, tzinfo=UTC)
    out = []
    px = Decimal("2100")
    for i in range(n):
        step = Decimal("0.4") if i < 90 else Decimal("-1.2")
        o = px
        c = px + step
        out.append(Bar(t0 + timedelta(minutes=5 * i), o, max(o, c) + Decimal("1"), min(o, c) - Decimal("1"), c))
        px = c
    return out


def test_ledger_fees_pnl_margin_funding() -> None:
    cfg = CoreConfig(go_per_contract=Decimal("2170"))
    led = PortfolioLedger(cfg)
    fee = (Decimal("2100") * Decimal("10") * Decimal(10) * cfg.commission_rate).quantize(Decimal("0.01"))
    led.apply_fill(FillEvent(datetime(2026, 12, 29, tzinfo=UTC), "LONG", Action.ENTER, 10,
                             Decimal("2100"), fee))
    assert led.qty == 10 and led.avg_price == Decimal("2100") and led.fees == fee
    assert led.used_margin() == Decimal("21700")
    assert led.unrealized(Decimal("2110")) == Decimal("1000")
    led.apply_fill(FillEvent(datetime(2026, 12, 29, tzinfo=UTC), "LONG", Action.EXIT, 10,
                             Decimal("2110"), fee))
    assert led.qty == 0
    assert led.realized == Decimal("1000")
    assert led.equity(Decimal("2110")) == cfg.starting_equity + Decimal("1000") - led.fees
    led.add_funding(Decimal("5"))
    assert led.funding == Decimal("5")


def test_position_state_machine_partial_fill_and_cancel() -> None:
    cfg = CoreConfig(go_per_contract=None)
    led = PortfolioLedger(cfg)
    sm = PositionStateMachine()
    assert sm.state is PositionState.FLAT
    enter = Decision(Action.ENTER, side="LONG", qty=10, stop_price=Decimal("2090"))
    sm.on_decision(enter)
    assert str(sm.state) == "ENTRY_PENDING"
    sm.on_fill(FillEvent(datetime(2026, 12, 29, tzinfo=UTC), "LONG", Action.ENTER, 10, Decimal("2100"),
                         Decimal("52.5"), "PARTIAL"), led)
    # partial: ledger not changed here (caller must apply fill), state still pending
    assert str(sm.state) == "ENTRY_PENDING"
    led.apply_fill(FillEvent(datetime(2026, 12, 29, tzinfo=UTC), "LONG", Action.ENTER, 10, Decimal("2100"),
                             Decimal("52.5")))
    sm.on_fill(FillEvent(datetime(2026, 12, 29, tzinfo=UTC), "LONG", Action.ENTER, 10, Decimal("2100"),
                         Decimal("52.5")), led)
    # after the ledger is updated and the pending qty is filled, the SM moves to POSITION_50
    assert str(sm.state) == "POSITION_50"
    # cancel path restores previous state
    sm2 = PositionStateMachine()
    sm2.on_decision(Decision(Action.ENTER, side="LONG", qty=4))
    assert sm2.on_cancel() is PositionState.FLAT


def test_risk_state_machine_transitions() -> None:
    sm = RiskStateMachine()
    assert sm.evaluate(equity=Decimal("400000"), peak=Decimal("400000"), day_start=Decimal("400000"),
                       week_start=Decimal("400000")) is RiskState.NORMAL
    assert sm.evaluate(equity=Decimal("392000"), peak=Decimal("400000"), day_start=Decimal("400000"),
                       week_start=Decimal("400000")) is RiskState.RESTRICTED  # day -2%
    assert sm.evaluate(equity=Decimal("380000"), peak=Decimal("400000"), day_start=Decimal("400000"),
                       week_start=Decimal("400000")) is RiskState.HALT
    assert sm.evaluate(equity=Decimal("399000"), peak=Decimal("400000"), day_start=Decimal("400000"),
                       week_start=Decimal("400000"), emergency=True) is RiskState.EMERGENCY
    assert sm.allows_new_risk() is False


def test_decision_engine_sizes_half_and_gates_adds() -> None:
    cfg = CoreConfig(go_per_contract=Decimal("2170"))
    eng = TradeDecisionEngine(cfg)
    dec = eng.entry(long_score=80, short_score=0, price=Decimal("2100"), atr=Decimal("2"),
                    equity=Decimal("400000"), free_margin=Decimal("400000"))
    assert dec.action is Action.ENTER and dec.side == "LONG"
    # target = 400000*1% / (3*10) = 133 -> capped 20 (max_quantity) -> margin cap 400000//2170=184 -> 20 -> first=10
    assert dec.qty == 10
    assert eng.add(side="LONG", profit_pct=0.1, m15_score=90, adds_done=0, target=20, current_qty=10).action is Action.HOLD
    assert eng.add(side="LONG", profit_pct=0.3, m15_score=70, adds_done=0, target=20, current_qty=10).action is Action.HOLD
    assert eng.add(side="LONG", profit_pct=0.3, m15_score=90, adds_done=0, target=20, current_qty=10).action is Action.ADD
    assert eng.exit_on_stop(side="LONG", price=Decimal("2090"), stop=Decimal("2095"), qty=20).action is Action.EXIT


def test_golden_replay_backtest_vs_paper_same_trace(tmp_path: Path) -> None:
    bars = _bars()
    cfg = CoreConfig(go_per_contract=Decimal("2170"))
    sigs = [SignalRow(80.0, 0.0, Decimal("2.0"), 80.0)] * len(bars)
    t1 = run_replay(bars, sigs, cfg, HistoricalFillAdapter(cfg))
    t2 = run_replay(bars, sigs, cfg, PaperFillAdapter(cfg, slippage_ticks=0))
    t3 = run_replay(bars, sigs, cfg, HistoricalFillAdapter(cfg))
    h = lambda t: hashlib.sha256(json.dumps(t, sort_keys=True).encode()).hexdigest()  # noqa: E731
    assert h(t1) == h(t2) == h(t3)
    fills = [e for e in t1 if e["event"] == "fill"]
    exits = [e for e in t1 if e["event"] == "exit_stop"]
    assert fills and any(e["action"] == "ENTER" for e in fills) and exits
    # save golden hash + trace summary for the report
    out = Path(__file__).resolve().parents[1] / "reports" / "GOLDEN_REPLAY_RESULTS.json"
    out.write_text(json.dumps({"hash": h(t1), "bars": len(bars), "events": len(t1),
                               "fills": len(fills), "exits": len(exits), "final_equity": t1[-1]["equity"],
                               "identical": True}, ensure_ascii=False, indent=2), encoding="utf-8")
