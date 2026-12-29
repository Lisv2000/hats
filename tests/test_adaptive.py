from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import numpy as np
import pandas as pd

from hats.adaptive import (
    AdaptiveEngine,
    ParamSet,
    blend_weights,
    monitor,
    optimize,
    recent_stats,
    summarize,
)
from hats.backtesting import BacktestConfig, Trade, run_backtest
from hats.core.config import AdaptiveConfig


def _trade(pnl: str, side: str = "LONG") -> Trade:
    t0 = datetime(2026, 12, 29, 7, 0, tzinfo=UTC)
    return Trade(side, t0, t0, Decimal("2100"), Decimal("2105"), 1, Decimal(pnl), Decimal("1"), "tp", 3)


def test_summarize_and_monitor() -> None:
    stats = summarize([Decimal("50"), Decimal("-50"), Decimal("100")], "x")
    assert stats.n == 3
    assert stats.win_rate == 66.67
    assert stats.net_pnl == Decimal("100")
    assert stats.profit_factor == 3.0
    assert stats.max_drawdown == Decimal("50")
    assert stats.expectancy == Decimal("33.33")

    groups = monitor([_trade("50", "LONG"), _trade("-10", "LONG"), _trade("20", "SHORT")],
                     key_fn=lambda t: t.side)
    assert groups["LONG"].n == 2 and groups["LONG"].net_pnl == Decimal("40")
    assert groups["SHORT"].n == 1
    assert recent_stats([Decimal("10"), Decimal("20"), Decimal("-5")], window=2).n == 2


def test_blend_weights_normalises_and_tilts() -> None:
    base = {"LONG": 0.5, "SHORT": 0.5}
    pnl = {"LONG": [Decimal("10"), Decimal("5")] * 10, "SHORT": [Decimal("-10"), Decimal("-5")] * 10}
    out = blend_weights(base, pnl, learning_rate=0.2, min_trades=5, floor=0.05)
    assert abs(sum(out.values()) - 1.0) < 1e-3
    assert out["LONG"] > out["SHORT"]
    assert out["SHORT"] >= 0.05

    flat = blend_weights(base, {"LONG": [Decimal("1")], "SHORT": []}, min_trades=10)
    assert flat == {"LONG": 0.5, "SHORT": 0.5}
    assert blend_weights({}, {}) == {}
    capped = blend_weights({"A": 0.9, "B": 0.1}, {"A": [Decimal("100")] * 20, "B": [Decimal("-100")] * 20},
                           max_weight=0.6)
    assert capped["A"] <= 0.6 + 1e-6


def _frame(n: int = 120) -> pd.DataFrame:
    idx = pd.date_range("2026-12-29 07:00", periods=n, freq="5min", tz="UTC")
    close = 2100 + np.arange(n) * 0.5
    return pd.DataFrame({"open": close - 0.1, "high": close + 1.0, "low": close - 1.0, "close": close,
                         "volume": np.full(n, 1000.0)}, index=idx)


def test_optimize_picks_best_and_respects_guardrails() -> None:
    df = _frame()
    atr = pd.Series(2.0, index=df.index)
    lng = pd.Series(np.where(np.arange(len(df)) >= 30, 80.0, np.nan), index=df.index)
    sht = pd.Series(np.nan, index=df.index)
    grid = [ParamSet(entry_score=80.0, stop_atr=1.5, trail_atr=3.0),
            ParamSet(entry_score=85.0, stop_atr=1.5, trail_atr=3.0)]
    res = optimize(df, lng, sht, atr, grid, current=ParamSet(entry_score=85.0), min_trades=1)
    assert res.best is not None and res.best.entry_score == 80.0
    assert res.accepted is True  # positive vs non-positive baseline
    res_low = optimize(df, lng, sht, atr, grid, current=ParamSet(entry_score=80.0), min_trades=1)
    assert res_low.best is not None and res_low.best.entry_score == 80.0
    assert res_low.accepted is False  # same as current -> no improvement
    empty = optimize(df, pd.Series(np.nan, index=df.index), sht, atr, grid, min_trades=1)
    assert empty.best is None and empty.accepted is False


def test_adaptive_engine_never_applies_live() -> None:
    df = _frame()
    atr = pd.Series(2.0, index=df.index)
    lng = pd.Series(np.where(np.arange(len(df)) >= 30, 80.0, np.nan), index=df.index)
    sht = pd.Series(np.nan, index=df.index)
    res = run_backtest(df, lng, sht, atr, BacktestConfig())
    cfg = AdaptiveConfig()
    eng = AdaptiveEngine(cfg, weights={"LONG": 0.5, "SHORT": 0.5}, params=ParamSet())
    rep = eng.review(res.trades, key_fn=lambda t: t.side)
    assert rep.live_applied is False
    assert rep.params_accepted is False
    assert abs(sum(rep.weights.values()) - 1.0) < 1e-3
    opt = eng.suggest_params(df, lng, sht, atr, [ParamSet(80.0, 1.5, 3.0)], min_trades=1)
    assert opt.best is not None and opt.best.entry_score == 80.0
    disabled = AdaptiveEngine(AdaptiveConfig(enabled=False))
    assert disabled.review(res.trades, key_fn=lambda t: t.side).reason == "adaptive disabled"
    assert disabled.suggest_params(df, lng, sht, atr, [ParamSet()]).best is None
