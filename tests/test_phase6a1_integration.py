from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pandas as pd

from hats.backtesting.engine import BacktestConfig, run_backtest
from hats.core.trading_core import (
    Action,
    CoreConfig,
    FillEvent,
    PortfolioLedger,
    TradeDecisionEngine,
)

T0 = datetime(2026, 1, 5, 7, 0, tzinfo=UTC)


def _frame(closes: list[float], spread: float = 1.0, step_min: int = 5) -> tuple[pd.DataFrame, pd.Series]:
    rows = []
    prev = closes[0]
    for c in closes:
        rows.append((prev, max(prev, c) + spread, min(prev, c) - spread, c))
        prev = c
    idx = pd.DatetimeIndex([T0 + timedelta(minutes=step_min * i) for i in range(len(closes))])
    df = pd.DataFrame(rows, columns=["open", "high", "low", "close"], index=idx)
    return df, pd.Series(2.0, index=idx)


def _scores(idx: pd.Index, bar: int, value: float, *, short: bool = False) -> tuple[pd.Series, pd.Series]:
    long_s = pd.Series(0.0, index=idx)
    short_s = pd.Series(0.0, index=idx)
    if short:
        short_s.iloc[bar] = value
    else:
        long_s.iloc[bar] = value
    return long_s, short_s


def _trend(n: int = 30, slope: float = 8.0, start: float = 2000.0) -> list[float]:
    return [start + slope * (k + 1) for k in range(n)]


def _first_half(cfg: BacktestConfig, atr: float = 2.0) -> int:
    core = CoreConfig(point_value=cfg.point_value, commission_rate=cfg.commission_rate,
                      starting_equity=cfg.starting_equity, go_per_contract=cfg.go_per_contract,
                      margin_buffer=cfg.margin_buffer, risk_pct_total=cfg.risk_pct,
                      max_quantity=cfg.max_quantity)
    target = TradeDecisionEngine(core).size_target(equity=cfg.starting_equity,
                                                   free_margin=cfg.starting_equity,
                                                   stop_distance=Decimal(str(atr * cfg.stop_atr)))
    return target // 2


def test_long_first_entry_is_half_and_fills_next_bar() -> None:
    cfg = BacktestConfig()
    closes = _trend()
    df, atr = _frame(closes)
    long_s, short_s = _scores(df.index, 10, 80.0)
    res = run_backtest(df, long_s, short_s, atr, cfg)
    assert len(res.trades) == 1
    t = res.trades[0]
    assert t.side == "LONG"
    assert t.entry_time == df.index[11].to_pydatetime()
    # bar 11 open == closes[10]; LONG entry pays 1 tick of slippage
    assert t.entry_price == Decimal(str(closes[10])) + Decimal("0.5")
    assert t.quantity == _first_half(cfg)
    assert t.quantity > 0
    assert res.adds == 0


def test_short_first_entry_is_half() -> None:
    cfg = BacktestConfig()
    closes = [3000.0 - 8.0 * (k + 1) for k in range(30)]
    df, atr = _frame(closes)
    long_s, short_s = _scores(df.index, 10, 80.0, short=True)
    res = run_backtest(df, long_s, short_s, atr, cfg)
    assert len(res.trades) == 1
    t = res.trades[0]
    assert t.side == "SHORT"
    assert t.quantity == _first_half(cfg)
    assert t.pnl > 0


def test_add_second_half_on_m15_confirmation() -> None:
    cfg = BacktestConfig(confirm_score=75.0)
    closes = _trend()
    df, atr = _frame(closes)
    long_s, short_s = _scores(df.index, 10, 80.0)
    conf = pd.Series(90.0, index=df.index)
    conf_s = pd.Series(0.0, index=df.index)  # no opposite (SHORT) M15 confirmation
    res = run_backtest(df, long_s, short_s, atr, cfg, confirm_long_score=conf, confirm_short_score=conf_s)
    assert res.adds == 1
    adds = [f for f in res.fills if f.action is Action.ADD]
    assert len(adds) == 1
    assert adds[0].ts == df.index[12].to_pydatetime()
    t = res.trades[-1]
    assert t.quantity == 2 * _first_half(cfg)
    assert t.quantity == 2 * adds[0].qty  # uneven target keeps remainder in the add


def test_no_add_before_profit_threshold() -> None:
    cfg = BacktestConfig(confirm_score=75.0)
    closes = [2000.0 + 0.5 * (k + 1) for k in range(16)]  # 0.025%/bar, below 0.25%
    df, atr = _frame(closes)
    long_s, short_s = _scores(df.index, 10, 80.0)
    conf = pd.Series(90.0, index=df.index)
    res = run_backtest(df, long_s, short_s, atr, cfg, confirm_long_score=conf, confirm_short_score=conf)
    assert res.adds == 0
    assert res.trades[-1].quantity == _first_half(cfg)


def test_stop_before_add() -> None:
    cfg = BacktestConfig(confirm_score=75.0, trail_atr=1000.0)
    closes = _trend()[:14] + [2000.0] * 8
    df, atr = _frame(closes)
    long_s, short_s = _scores(df.index, 10, 80.0)
    conf = pd.Series(0.0, index=df.index)  # confirmation never comes
    res = run_backtest(df, long_s, short_s, atr, cfg, confirm_long_score=conf, confirm_short_score=conf)
    assert res.adds == 0
    assert res.trades[0].reason == "stop"
    assert res.trades[0].quantity == _first_half(cfg)
    assert res.trades[0].pnl < 0


def test_stop_after_add_moves_to_breakeven() -> None:
    cfg = BacktestConfig(confirm_score=75.0, trail_atr=1000.0)
    closes = _trend()[:13] + [2000.0] * 8
    df, atr = _frame(closes)
    long_s, short_s = _scores(df.index, 10, 80.0)
    conf = pd.Series(90.0, index=df.index)
    conf_s = pd.Series(0.0, index=df.index)  # no opposite (SHORT) M15 confirmation
    res = run_backtest(df, long_s, short_s, atr, cfg, confirm_long_score=conf, confirm_short_score=conf_s)
    assert res.adds == 1
    t = res.trades[0]
    assert t.reason == "stop"
    assert t.quantity == 2 * _first_half(cfg)
    avg = t.entry_price
    # stop after add is breakeven: exit price = avg * (1 + 2*commission) or gap open below it
    # breakeven covers both commissions; 1 tick of exit slippage adds a small residual loss
    assert t.exit_price <= avg * Decimal("1.0006")
    assert Decimal("-300") < t.pnl <= Decimal("0")


def test_gap_through_stop_fills_at_open() -> None:
    cfg = BacktestConfig(trail_atr=1000.0)
    closes = _trend(14)[:14]
    df, atr = _frame(closes)
    # bar 13 opens far below the stop (gap)
    gap_open = float(df["close"].iloc[12]) - 60.0
    idx = df.index
    df.loc[idx[13], ["open", "high", "low", "close"]] = [gap_open, gap_open + 2.0, gap_open - 1.0, gap_open]
    long_s, short_s = _scores(idx, 10, 80.0)
    res = run_backtest(df, long_s, short_s, atr, cfg)
    t = res.trades[0]
    assert t.reason == "stop"
    # gap -> open, exit pays 1 tick of slippage
    assert t.exit_price == Decimal(str(gap_open)) - Decimal("0.5")
    stop_level = Decimal(str(closes[9])) - Decimal("3.0")
    assert t.exit_price < stop_level


def test_insufficient_margin_blocks_entry() -> None:
    cfg = BacktestConfig(go_per_contract=Decimal("300000"))
    df, atr = _frame(_trend())
    long_s, short_s = _scores(df.index, 10, 80.0)
    res = run_backtest(df, long_s, short_s, atr, cfg)
    assert res.trades == []
    assert res.fills == []


def test_daily_loss_limit_blocks_new_entries() -> None:
    closes = [2000.0 - 4.0 * (k + 1) for k in range(40)]
    df, atr = _frame(closes)
    long_s = pd.Series(80.0, index=df.index)
    short_s = pd.Series(0.0, index=df.index)
    free = run_backtest(df, long_s, short_s, atr, BacktestConfig(max_daily_loss_pct=None,
                                                                max_weekly_loss_pct=None,
                                                                max_drawdown_pct=None))
    limited = run_backtest(df, long_s, short_s, atr, BacktestConfig(max_daily_loss_pct=0.3,
                                                                    max_weekly_loss_pct=None,
                                                                    max_drawdown_pct=None))
    assert 0 < len(limited.trades) < len(free.trades)
    # after the limit is hit no new entry fills happen
    block_ts = limited.trades[-1].exit_time
    assert all(f.ts <= block_ts for f in limited.fills)


def test_weekly_loss_limit_halts() -> None:
    closes = [2000.0 - 4.0 * (k + 1) for k in range(800)]
    df, atr = _frame(closes, step_min=60)
    long_s = pd.Series(80.0, index=df.index)
    short_s = pd.Series(0.0, index=df.index)
    res = run_backtest(df, long_s, short_s, atr, BacktestConfig(max_weekly_loss_pct=0.5,
                                                               max_daily_loss_pct=None,
                                                               max_drawdown_pct=None))
    assert res.halted is True
    unlim = run_backtest(df, long_s, short_s, atr, BacktestConfig(max_weekly_loss_pct=None,
                                                                  max_daily_loss_pct=None,
                                                                  max_drawdown_pct=None))
    assert len(res.trades) < len(unlim.trades)


def test_kill_switch_stops_new_entries() -> None:
    closes = _trend(40)
    df, atr = _frame(closes)
    long_s = pd.Series(80.0, index=df.index)
    short_s = pd.Series(0.0, index=df.index)
    res = run_backtest(df, long_s, short_s, atr, BacktestConfig(), kill_switch=lambda i: i >= 15)
    assert res.halted is True
    enters = [f for f in res.fills if f.action is Action.ENTER]
    assert enters and all(f.ts < df.index[15].to_pydatetime() for f in enters)


def test_no_lookahead_future_bars_do_not_change_past() -> None:
    closes = _trend(40)
    df, atr = _frame(closes)
    long_s, short_s = _scores(df.index, 10, 80.0)
    base = run_backtest(df, long_s, short_s, atr, BacktestConfig())
    df2 = df.copy()
    cut = 30
    for k in range(cut, len(df2)):
        df2.iloc[k, :] = df2.iloc[k, :] * 0.5
    other = run_backtest(df2, long_s, short_s, atr, BacktestConfig())
    cut_ts = df.index[cut].to_pydatetime()
    a = [(f.ts, f.action, f.qty, f.price) for f in base.fills if f.ts < cut_ts]
    b = [(f.ts, f.action, f.qty, f.price) for f in other.fills if f.ts < cut_ts]
    assert a == b and a


def test_reproducibility() -> None:
    df, atr = _frame(_trend(40))
    long_s, short_s = _scores(df.index, 10, 80.0)
    conf = pd.Series(90.0, index=df.index)
    cfg = BacktestConfig(confirm_score=75.0)
    r1 = run_backtest(df, long_s, short_s, atr, cfg, confirm_long_score=conf, confirm_short_score=conf)
    r2 = run_backtest(df, long_s, short_s, atr, cfg, confirm_long_score=conf, confirm_short_score=conf)
    assert r1.trades == r2.trades
    assert r1.fills == r2.fills
    assert r1.equity_curve.equals(r2.equity_curve)


def test_fill_event_is_not_applied_twice() -> None:
    core = CoreConfig()
    led = PortfolioLedger(core, starting_equity=Decimal("400000"))
    ts = T0
    fill = FillEvent(ts, "LONG", Action.ENTER, 2, Decimal("2000"), Decimal("10"), "FULL", "id-1")
    led.apply_fill(fill)
    qty_after_first = led.qty
    fee_after_first = led.fees
    led.apply_fill(fill)
    assert led.qty == qty_after_first == 2
    assert led.fees == fee_after_first == Decimal("10")
