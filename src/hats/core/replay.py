"""Deterministic replay driver for the unified core (used by the golden replay test)."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from hats.core.trading_core import (
    Action,
    Bar,
    CoreConfig,
    Decision,
    FillEvent,
    HistoricalFillAdapter,
    PortfolioLedger,
    PositionStateMachine,
    RiskStateMachine,
    TradeDecisionEngine,
)


@dataclass(frozen=True)
class SignalRow:
    long_score: float
    short_score: float
    atr: Decimal
    m15_score: float = 0.0


def run_replay(
    bars: Sequence[Bar],
    signals: Sequence[SignalRow],
    cfg: CoreConfig,
    adapter: HistoricalFillAdapter,
) -> list[dict[str, str]]:
    """Signal on bar i close -> decision -> fill on bar i+1 open. Returns a trace of all events."""
    engine = TradeDecisionEngine(cfg)
    ledger = PortfolioLedger(cfg)
    psm = PositionStateMachine()
    risk = RiskStateMachine()
    trace: list[dict[str, str]] = []
    pending: Decision | None = None
    stop: Decimal | None = None
    target = 0
    side = ""
    peak = cfg.starting_equity * Decimal("1.0") + ledger.realized
    day_start = cfg.starting_equity

    for i, bar in enumerate(bars):
        # 1) execute the decision formed at the previous bar close
        if pending is not None:
            fill: FillEvent = adapter.fill(pending, bar, bar.ts)
            ledger.apply_fill(fill)
            psm.on_fill(fill, ledger)
            if pending.action is Action.ENTER:
                side = pending.side
                stop = pending.stop_price
                target = pending.qty * 2
            elif pending.action is Action.EXIT:
                side = ""
                stop = None
                target = 0
            trace.append({"ts": bar.ts.isoformat(), "event": "fill", "action": pending.action.value,
                          "side": side, "qty": str(fill.qty), "price": str(fill.price), "fee": str(fill.fee),
                          "state": psm.state.value, "equity": str(ledger.equity(bar.close))})
            pending = None

        # 2) stop check on the current bar (only after the position exists, i.e. next bars)
        if ledger.qty != 0 and stop is not None and side:
            hit_low = bar.low <= stop if side == "LONG" else bar.high >= stop
            if hit_low:
                px = bar.open if (bar.open <= stop if side == "LONG" else bar.open >= stop) else stop
                dec = engine.exit_on_stop(side=side, price=px, stop=stop, qty=ledger.qty)
                if dec.action is Action.EXIT:
                    fill = adapter.fill_at(dec, px, bar.ts)
                    ledger.apply_fill(fill)
                    psm.on_fill(fill, ledger)
                    trace.append({"ts": bar.ts.isoformat(), "event": "exit_stop", "side": side,
                                  "qty": str(fill.qty), "price": str(fill.price), "fee": str(fill.fee),
                                  "state": psm.state.value, "equity": str(ledger.equity(bar.close))})
                    side, stop, target = "", None, 0

        # 3) trailing for the NEXT bar (computed from this bar's extreme, applied after the bar)
        if ledger.qty != 0 and stop is not None and side and signals[i].atr > 0:
            band = signals[i].atr * Decimal(str(cfg.trail_atr))
            if side == "LONG":
                stop = max(stop, bar.high - band)
            else:
                stop = min(stop, bar.low + band)

        # 4) signal at the bar close -> decision for the next bar (never executed on this bar)
        sig = signals[i]
        equity = ledger.equity(bar.close)
        peak = max(peak, equity)
        risk.evaluate(equity=equity, peak=peak, day_start=day_start, week_start=day_start)
        if ledger.qty == 0:
            if risk.allows_new_risk():
                dec = engine.entry(long_score=sig.long_score, short_score=sig.short_score, price=bar.close,
                                   atr=sig.atr, equity=equity, free_margin=ledger.free_margin(bar.close))
            else:
                dec = Decision(Action.HOLD, reason="risk")
        else:
            profit_pct = float((bar.close - ledger.avg_price) / ledger.avg_price * 100) if side == "LONG" else \
                float((ledger.avg_price - bar.close) / ledger.avg_price * 100)
            if psm.state.value == "POSITION_50":
                dec = engine.add(side=side, profit_pct=profit_pct, m15_score=sig.m15_score,
                                 adds_done=psm.adds_done, target=target, current_qty=abs(ledger.qty))
            else:
                dec = Decision(Action.HOLD)
        if dec.action is not Action.HOLD:
            psm.on_decision(dec)
            pending = dec
            trace.append({"ts": bar.ts.isoformat(), "event": "decision", "action": dec.action.value,
                          "side": dec.side, "qty": str(dec.qty), "reason": dec.reason,
                          "state": psm.state.value, "equity": str(equity)})
        trace.append({"ts": bar.ts.isoformat(), "event": "mark", "state": psm.state.value,
                      "qty": str(ledger.qty), "stop": str(stop) if stop is not None else "",
                      "equity": str(equity), "fees": str(ledger.fees)})
    return trace
