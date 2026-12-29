from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from hats.backtesting import BacktestConfig, CostModel, Trade, compute_metrics, run_backtest


def _frame(n: int = 120) -> pd.DataFrame:
    idx = pd.date_range("2026-12-29 07:00", periods=n, freq="5min", tz="UTC")
    close = 2100 + np.arange(n) * 0.5
    return pd.DataFrame(
        {"open": close - 0.1, "high": close + 1.0, "low": close - 1.0, "close": close,
         "volume": np.full(n, 1000.0)},
        index=idx,
    )


def test_cost_model() -> None:
    cm = CostModel()
    assert cm.fill_price(Decimal("2100"), "BUY", is_entry=True) == Decimal("2100.5")
    assert cm.fill_price(Decimal("2100"), "SELL", is_entry=False) == Decimal("2099.5")
    fee = cm.commission(Decimal("2100"), 2, Decimal("10"))
    assert fee == (Decimal("2100") * Decimal("10") * 2 * Decimal("0.00025")).quantize(Decimal("0.01"))


def test_backtest_single_winner_trend() -> None:
    df = _frame()
    atr = pd.Series(2.0, index=df.index)
    long_score = pd.Series(np.where(np.arange(len(df)) >= 30, 80.0, np.nan), index=df.index)
    short_score = pd.Series(np.nan, index=df.index)
    res = run_backtest(df, long_score, short_score, atr, BacktestConfig())
    assert len(res.trades) == 1
    t = res.trades[0]
    assert t.side == "LONG"
    assert t.entry_time == df.index[31]
    assert t.exit_time == df.index[-1]
    assert t.reason == "end_of_data"
    assert t.pnl > 0
    assert res.final_equity > res.starting_equity
    assert len(res.equity_curve) == len(df) - 1


def test_backtest_no_signal_no_trades() -> None:
    df = _frame()
    atr = pd.Series(2.0, index=df.index)
    nan_scores = pd.Series(np.nan, index=df.index)
    res = run_backtest(df, nan_scores, nan_scores, atr, BacktestConfig())
    assert res.trades == []
    assert res.final_equity == res.starting_equity


def test_backtest_stop_loss_hit() -> None:
    df = _frame()
    atr = pd.Series(2.0, index=df.index)
    long_score = pd.Series(np.where(np.arange(len(df)) >= 30, 80.0, np.nan), index=df.index)
    short_score = pd.Series(np.nan, index=df.index)
    # crash after entry: bar 40 drops hard -> stop hit
    df.loc[df.index[40], "low"] = 1900.0
    df.loc[df.index[40], "close"] = 1905.0
    res = run_backtest(df, long_score, short_score, atr, BacktestConfig())
    assert len(res.trades) >= 1
    assert res.trades[0].reason == "stop"
    # trailing now starts on the entry bar (unified core): the stop can lock in a small profit,
    # so only the exit reason is asserted here
    assert res.trades[0].quantity > 0


def test_metrics_basic() -> None:
    t0 = datetime(2026, 12, 29, 7, 0, tzinfo=UTC)
    trades = [
        Trade("LONG", t0, t0, Decimal("2100"), Decimal("2105"), 1, Decimal("50"), Decimal("1"), "tp", 3),
        Trade("LONG", t0, t0, Decimal("2100"), Decimal("2095"), 1, Decimal("-50"), Decimal("1"), "stop", 2),
        Trade("LONG", t0, t0, Decimal("2100"), Decimal("2110"), 1, Decimal("100"), Decimal("1"), "tp", 4),
    ]
    m = compute_metrics(trades, Decimal("1000"))
    assert m.n_trades == 3
    assert m.win_rate == pytest.approx(66.67, abs=0.01)
    assert m.net_pnl == Decimal("100")
    assert m.gross_profit == Decimal("150")
    assert m.gross_loss == Decimal("-50")
    assert m.profit_factor == pytest.approx(3.0)
    assert m.final_equity == Decimal("1100")
    assert m.max_drawdown == Decimal("50")
    empty = compute_metrics([], Decimal("1000"))
    assert empty.n_trades == 0 and empty.final_equity == Decimal("1000")
