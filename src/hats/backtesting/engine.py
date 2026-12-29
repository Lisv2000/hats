"""Event-driven backtest over closed bars powered by the Unified Trading Core (Phase 6A.1).

run_backtest() delegates every decision to TradeDecisionEngine, all money/position accounting to
PortfolioLedger, position transitions to PositionStateMachine, risk limits to RiskStateMachine and
fills to HistoricalFillAdapter. No trading logic is duplicated here.

Timing: signals are read on bar i (close), decisions made at bar i close, fills executed at bar i+1 open.
Stops are checked with the bar's low/high and filled at the stop price (gap -> open).
Trailing uses the bar extreme and is applied AFTER the bar where it was computed.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import numpy as np
import pandas as pd

from hats.core.trading_core import (
    Action,
    Bar,
    CoreConfig,
    Decision,
    FillEvent,
    HistoricalFillAdapter,
    PortfolioLedger,
    PositionState,
    PositionStateMachine,
    RiskState,
    RiskStateMachine,
    TradeDecisionEngine,
)


@dataclass(frozen=True)
class BacktestConfig:
    point_value: Decimal = Decimal("10")
    tick_size: Decimal = Decimal("0.5")
    commission_rate: Decimal = Decimal("0.00025")
    slippage_ticks: int = 1
    stop_atr: float = 1.5
    trail_atr: float = 2.0
    entry_score: float = 65.0
    exit_score: float = 75.0
    starting_equity: Decimal = Decimal("400000")
    risk_pct: float = 0.5  # risk of the FULL target; the first half therefore carries ~0.25%
    max_quantity: int = 40
    max_drawdown_pct: float | None = 10.0
    max_daily_loss_pct: float | None = 2.0
    max_weekly_loss_pct: float | None = 5.0
    go_per_contract: Decimal | None = None
    margin_buffer: float = 1.25
    add_min_profit_pct: float = 0.25
    confirm_score: float | None = None  # M15-confirmation threshold; None -> adds disabled
    max_adds: int = 1
    cooldown_minutes: float = 0.0
    bar_minutes: int = 5  # input index contains bar OPEN timestamps


@dataclass
class Trade:
    side: str
    entry_time: datetime
    exit_time: datetime
    entry_price: Decimal
    exit_price: Decimal
    quantity: int
    pnl: Decimal
    fees: Decimal
    reason: str
    bars: int


@dataclass
class BacktestResult:
    trades: list[Trade] = field(default_factory=list)
    equity_curve: pd.Series = field(default_factory=pd.Series)
    final_equity: Decimal = Decimal("0")
    starting_equity: Decimal = Decimal("0")
    halted: bool = False  # True if the drawdown/weekly limit reached HALT
    adds: int = 0
    fills: list[FillEvent] = field(default_factory=list)
    final_risk_state: str = ""  # NORMAL | RESTRICTED | HALT | EMERGENCY at the last bar
    state_log: list[dict[str, str]] = field(default_factory=list)  # trace=True only
    fees_total: Decimal = Decimal("0")  # sum of all fill fees (ledger.fees)


def _D(x: float) -> Decimal:
    return Decimal(str(x))


def _size(equity: Decimal, stop_distance: Decimal, cfg: BacktestConfig) -> int:
    """Backward-compatible sizing helper (risk_pct of equity, max_quantity, ГО cap)."""
    core = CoreConfig(point_value=cfg.point_value, commission_rate=cfg.commission_rate,
                      starting_equity=cfg.starting_equity, go_per_contract=cfg.go_per_contract,
                      margin_buffer=cfg.margin_buffer, risk_pct_total=cfg.risk_pct,
                      max_quantity=cfg.max_quantity)
    return TradeDecisionEngine(core).size_target(equity=equity, free_margin=equity, stop_distance=stop_distance)


def run_backtest(
    df: pd.DataFrame,
    long_score: pd.Series,
    short_score: pd.Series,
    atr_series: pd.Series,
    cfg: BacktestConfig | None = None,
    *,
    confirm_long_score: pd.Series | None = None,
    confirm_short_score: pd.Series | None = None,
    kill_switch: Callable[[int], bool] | None = None,
    trace: bool = False,
) -> BacktestResult:
    cfg = cfg or BacktestConfig()
    if cfg.bar_minutes <= 0:
        raise ValueError("bar_minutes must be positive")
    n = len(df)
    if n == 0:
        return BacktestResult(starting_equity=cfg.starting_equity, final_equity=cfg.starting_equity)

    idx = pd.DatetimeIndex(df.index)
    o = df["open"].to_numpy(dtype=float)
    h = df["high"].to_numpy(dtype=float)
    lo = df["low"].to_numpy(dtype=float)
    c = df["close"].to_numpy(dtype=float)
    atr = atr_series.to_numpy(dtype=float)
    ls = long_score.to_numpy(dtype=float)
    ss = short_score.to_numpy(dtype=float)
    cl = confirm_long_score.to_numpy(dtype=float) if confirm_long_score is not None else None
    cs = confirm_short_score.to_numpy(dtype=float) if confirm_short_score is not None else None

    core_cfg = CoreConfig(
        point_value=cfg.point_value, commission_rate=cfg.commission_rate,
        starting_equity=cfg.starting_equity, go_per_contract=cfg.go_per_contract,
        margin_buffer=cfg.margin_buffer, risk_pct_total=cfg.risk_pct, max_quantity=cfg.max_quantity,
        stop_atr=cfg.stop_atr, trail_atr=cfg.trail_atr, entry_score=cfg.entry_score,
        confirmation_score=cfg.confirm_score if cfg.confirm_score is not None else cfg.exit_score,
        add_min_profit_pct=cfg.add_min_profit_pct, max_adds=cfg.max_adds,
        cooldown_minutes=cfg.cooldown_minutes,
    )
    engine = TradeDecisionEngine(core_cfg)
    ledger = PortfolioLedger(core_cfg, starting_equity=cfg.starting_equity)
    psm = PositionStateMachine()
    adapter = HistoricalFillAdapter(core_cfg, slippage_ticks=cfg.slippage_ticks, tick=cfg.tick_size)
    risk = RiskStateMachine(
        max_dd_pct=cfg.max_drawdown_pct if cfg.max_drawdown_pct is not None else 1e9,
        max_day_pct=cfg.max_daily_loss_pct if cfg.max_daily_loss_pct is not None else 1e9,
        max_week_pct=cfg.max_weekly_loss_pct if cfg.max_weekly_loss_pct is not None else 1e9,
    )

    trades: list[Trade] = []
    fills: list[FillEvent] = []
    eq_points: list[float] = []
    pending: Decision | None = None
    side = ""
    stop: Decimal | None = None
    target = 0
    cycle_entry_ts: datetime = idx[0].to_pydatetime()
    cycle_entry_idx = 0
    cycle_start_realized = Decimal("0")
    cycle_start_fees = Decimal("0")
    halted = False
    peak = cfg.starting_equity
    day_anchor = cfg.starting_equity
    week_anchor = cfg.starting_equity
    cur_day: object = None
    cur_week: str | None = None
    last_exit_ts: datetime | None = None

    state_log: list[dict[str, str]] = []
    emergency = False  # last observed close-phase kill-switch state

    def _evaluate_risk(equity: Decimal, event_ts: datetime, *, emergency: bool,
                       attempt_recovery: bool) -> RiskState:
        nonlocal cur_day, cur_week, day_anchor, week_anchor, peak, halted
        event_ts = event_ts.astimezone(UTC) if event_ts.tzinfo is not None else event_ts.replace(tzinfo=UTC)
        day_key, week_key = event_ts.date(), event_ts.strftime("%G-%V")
        if cur_day != day_key:
            cur_day, day_anchor = day_key, equity
        if cur_week != week_key:
            cur_week, week_anchor = week_key, equity
        peak = max(peak, equity)
        state = risk.evaluate(equity=equity, peak=peak, day_start=day_anchor, week_start=week_anchor,
                              emergency=emergency, ts=event_ts)
        if attempt_recovery and state in (RiskState.RESTRICTED, RiskState.HALT) and not emergency:
            state = risk.request_automatic_recovery(event_ts)
        if state in (RiskState.HALT, RiskState.EMERGENCY):
            halted = True
        return state

    def _snap(phase: str, ts: datetime, bar_close: Decimal, *, event_ts: datetime | None = None) -> None:
        if trace:
            fin = ledger.financials(bar_close)
            state_log.append({"phase": phase, "ts": ts.isoformat(), "event_ts": (event_ts or ts).isoformat(),
                              "psm": str(psm.state),
                              "risk": str(risk.state), "qty": str(ledger.qty), "avg": str(ledger.avg_price),
                              "realized": str(ledger.realized), "fees": str(ledger.fees),
                              "stop": "" if stop is None else str(stop),
                              "unrealized": fin["unrealized"], "funding": fin["funding"], "cash": fin["cash"],
                              "equity": fin["equity"], "used_margin": fin["used_margin"],
                              "free_margin": fin["free_margin"],
                              "restrictions": ",".join(risk.active_restrictions()),
                              "multiplier": str(risk.effective_size_multiplier()),
                              "lifetime_dd": str(round(risk.lifetime_drawdown_pct(), 6)),
                              "epoch_dd": str(round(risk.epoch_drawdown_pct(), 6)),
                              "daily_loss": str(round(risk.daily_loss_pct(), 6)),
                              "weekly_loss": str(round(risk.weekly_loss_pct(), 6)),
                              "recovery_attempts": str(risk.recovery_attempts),
                              "recovery_loss": str(round(risk.recovery_loss_pct(), 6))})

    def _close_cycle(exit_side: str, ts: datetime, exit_avg: Decimal, exit_qty: int, fill: FillEvent,
                     reason: str, bar_i: int) -> None:
        nonlocal last_exit_ts
        last_exit_ts = ts
        pnl = ledger.realized - cycle_start_realized - (ledger.fees - cycle_start_fees)
        trades.append(Trade(exit_side, cycle_entry_ts, ts, exit_avg, fill.price, exit_qty, pnl,
                            ledger.fees - cycle_start_fees, reason, bar_i - cycle_entry_idx))

    for i in range(n):
        ts = idx[i].to_pydatetime()
        bar = Bar(ts, _D(o[i]), _D(h[i]), _D(lo[i]), _D(c[i]))
        close_ts = ts + timedelta(minutes=cfg.bar_minutes)

        # 1) execute the decision formed at the previous bar close
        if pending is not None:
            dec = pending
            pending = None
            pre_realized, pre_fees = ledger.realized, ledger.fees
            exit_avg = ledger.avg_price
            exit_qty = abs(int(ledger.qty))
            exit_side = side or dec.side
            fill = adapter.fill(dec, bar, ts)
            ledger.apply_fill(fill)
            psm.on_fill(fill, ledger)
            fills.append(fill)
            if dec.action is Action.ENTER:
                side = dec.side
                stop = dec.stop_price
                target = dec.target_qty
                cycle_entry_ts = ts
                cycle_entry_idx = i
                cycle_start_realized = pre_realized
                cycle_start_fees = pre_fees
            elif dec.action is Action.ADD:
                if stop is not None:
                    be = engine.stop_after_add(side=side, avg_price=ledger.avg_price)
                    stop = max(stop, be) if side == "LONG" else min(stop, be)
            elif dec.action is Action.EXIT:
                _close_cycle(exit_side, ts, exit_avg, exit_qty, fill, dec.reason or "exit", i)
                side = ""
                stop = None
                target = 0
                psm.pending = None

            # Value an opening execution at the observed open, not the future bar close.
            _evaluate_risk(ledger.equity(bar.open), ts, emergency=emergency, attempt_recovery=False)
            if dec.action is not Action.EXIT:
                _snap("after_fill", ts, bar.open)

        # 2) stop check on the current bar (hit by low/high, fill at stop or gap open)
        if ledger.qty != 0 and stop is not None and side:
            hit = lo[i] <= float(stop) if side == "LONG" else h[i] >= float(stop)
            if hit:
                gap = (o[i] <= float(stop)) if side == "LONG" else (o[i] >= float(stop))
                px = _D(o[i]) if gap else stop
                dec = engine.exit_on_stop(side=side, price=px, stop=stop, qty=abs(int(ledger.qty)))
                if dec.action is Action.EXIT:
                    exit_avg = ledger.avg_price
                    exit_qty = abs(int(ledger.qty))
                    exit_side = side
                    fill = adapter.fill_at(dec, px, ts)
                    ledger.apply_fill(fill)
                    psm.on_fill(fill, ledger)
                    fills.append(fill)
                    _close_cycle(exit_side, ts, exit_avg, exit_qty, fill, "stop", i)
                    side = ""
                    stop = None
                    target = 0

        # 3) trailing for the next bar (computed from this bar's extreme)
        if ledger.qty != 0 and stop is not None and side and np.isfinite(atr[i]) and atr[i] > 0:
            stop = engine.trail_stop(side=side, stop=stop, high=bar.high, low=bar.low, atr=_D(float(atr[i])))

        # 4) mark-to-market, risk state, decisions at the bar close
        mtm = ledger.equity(bar.close)
        emergency = bool(kill_switch(i)) if kill_switch is not None else False
        _evaluate_risk(mtm, close_ts, emergency=emergency, attempt_recovery=True)

        if pending is None:
            if ledger.qty == 0:
                if risk.allows_entry():
                    l_v = float(ls[i]) if np.isfinite(ls[i]) else -1.0
                    s_v = float(ss[i]) if np.isfinite(ss[i]) else -1.0
                    a_v = _D(float(atr[i])) if np.isfinite(atr[i]) else Decimal("0")
                    since = ((ts - last_exit_ts).total_seconds() / 60.0
                             if last_exit_ts is not None else None)
                    dec = engine.entry(long_score=l_v, short_score=s_v, price=bar.close, atr=a_v,
                                       equity=mtm, free_margin=ledger.free_margin(bar.close),
                                       minutes_since_exit=since,
                                       size_multiplier=risk.effective_size_multiplier(),
                                       size_cap=risk.size_cap(abs(int(ledger.qty)), cfg.max_quantity))
                    if dec.action is Action.ENTER:
                        psm.on_decision(dec)
                        pending = dec
            else:
                opp_arr = (cs if side == "LONG" else cl) if (cl is not None and cs is not None) else (
                    ss if side == "LONG" else ls)
                opp = float(opp_arr[i])
                if np.isfinite(opp) and opp >= cfg.exit_score:
                    dec = Decision(Action.EXIT, side=side, qty=abs(int(ledger.qty)), reason="opposite")
                    psm.on_decision(dec)
                    pending = dec
                elif (cfg.confirm_score is not None and psm.state is PositionState.POSITION_50
                      and psm.adds_done < cfg.max_adds and risk.allows_add()):
                    conf_arr = cl if side == "LONG" else cs
                    conf = float(conf_arr[i]) if conf_arr is not None and np.isfinite(conf_arr[i]) else float("nan")
                    if np.isfinite(conf):
                        avg = ledger.avg_price
                        profit = ((bar.close - avg) / avg * Decimal("100")) if side == "LONG" else \
                            ((avg - bar.close) / avg * Decimal("100"))
                        dec = engine.add(side=side, profit_pct=float(profit), m15_score=conf,
                                         adds_done=psm.adds_done, target=target, current_qty=abs(int(ledger.qty)))
                        if dec.action is Action.ADD:
                            psm.on_decision(dec)
                            pending = dec

        _snap("end_bar", ts, bar.close, event_ts=close_ts)
        if i >= 1:
            eq_points.append(float(mtm))

    # close any remaining position at the last close (no new decisions after the last bar)
    if ledger.qty != 0 and side:
        ts = idx[-1].to_pydatetime()
        dec = Decision(Action.EXIT, side=side, qty=abs(int(ledger.qty)), reason="end_of_data")
        exit_avg = ledger.avg_price
        exit_qty = abs(int(ledger.qty))
        exit_side = side
        fill = adapter.fill_at(dec, _D(c[-1]), ts)
        ledger.apply_fill(fill)
        fills.append(fill)
        _close_cycle(exit_side, ts, exit_avg, exit_qty, fill, "end_of_data", n - 1)

    curve = pd.Series(eq_points, index=df.index[1:]) if len(eq_points) == n - 1 else pd.Series(eq_points)
    adds = sum(1 for f in fills if f.action is Action.ADD)
    return BacktestResult(trades=trades, equity_curve=curve,
                          final_equity=ledger.equity(_D(c[-1])), starting_equity=cfg.starting_equity,
                          halted=halted, adds=adds, fills=fills, final_risk_state=str(risk.state),
                          state_log=state_log, fees_total=ledger.fees)
