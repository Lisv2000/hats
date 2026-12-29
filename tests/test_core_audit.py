from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from hats.backtesting import BacktestConfig, run_backtest
from hats.backtesting.engine import _size
from hats.backtesting.fill_simulator import CostModel
from hats.broker.paper import DEFAULT_COMMISSION_RATE
from hats.core.config import ConfigError, load_config
from hats.indicators import atr as atr_indicator

CONFIG = Path(__file__).resolve().parents[1] / "config" / "default.yaml"


def _frame(n: int = 160, crash_from: int = 80) -> pd.DataFrame:
    idx = pd.date_range("2026-12-29 07:00", periods=n, freq="5min", tz="UTC")
    close = np.concatenate([2100 + np.arange(crash_from) * 0.5,
                            2100 + crash_from * 0.5 - np.arange(n - crash_from) * 12.0])
    return pd.DataFrame({"open": close, "high": close + 1.0, "low": close - 1.0, "close": close,
                         "volume": np.full(n, 1000.0)}, index=idx)


def test_no_forced_one_lot_when_budget_is_too_small() -> None:
    cfg = BacktestConfig(risk_pct=0.5, max_quantity=40)
    assert _size(Decimal("100"), Decimal("15"), cfg) == 0  # 0.5 ₽ budget vs 150 ₽ loss per contract
    assert _size(Decimal("400000"), Decimal("15"), cfg) == 13  # 2000 ₽ budget / 150 ₽ per contract
    assert _size(Decimal("400000"), Decimal("0.1"), cfg) == 40  # capped by max_quantity
    assert _size(Decimal("400000"), Decimal("0"), cfg) == 0


def test_engine_halts_after_drawdown_limit() -> None:
    df = _frame()
    atr = atr_indicator(df["high"], df["low"], df["close"], 14)
    lng = pd.Series(np.where(np.arange(len(df)) >= 30, 90.0, np.nan), index=df.index)
    sht = pd.Series(np.nan, index=df.index)
    cfg = BacktestConfig(max_drawdown_pct=0.3)
    res = run_backtest(df, lng, sht, atr, cfg)
    assert res.halted is True
    assert len(res.trades) >= 1
    # with the limit the account cannot lose more than the limit + one trade overshoot
    assert float(res.final_equity) >= float(cfg.starting_equity) * 0.95
    unlim = run_backtest(df, lng, sht, atr, BacktestConfig(max_drawdown_pct=None, risk_pct=5.0))
    assert unlim.final_equity < res.final_equity


def test_commission_matches_between_engine_and_paper_broker() -> None:
    price, qty, point_value = Decimal("2150"), 3, Decimal("10")
    engine_fee = CostModel(commission_rate=DEFAULT_COMMISSION_RATE).commission(price, qty, point_value)
    # PaperBroker: commission = (price * point_value * qty * rate).quantize(0.01)
    paper_fee = (price * point_value * Decimal(qty) * DEFAULT_COMMISSION_RATE).quantize(Decimal("0.01"))
    assert engine_fee == paper_fee
    assert paper_fee == Decimal("16.12")


def test_scores_do_not_use_future_bars() -> None:
    from hats.strategy import WEIGHTS_M5, component_signals, score_series

    df = _frame()
    sig = component_signals(df)
    lng = score_series(sig, WEIGHTS_M5, "LONG")
    cut = 100
    df2 = df.copy()
    df2.iloc[cut:, :] = df2.iloc[cut:, :] * 1.05
    sig2 = component_signals(df2)
    lng2 = score_series(sig2, WEIGHTS_M5, "LONG")
    np.testing.assert_allclose(lng.iloc[:cut].to_numpy(), lng2.iloc[:cut].to_numpy(), equal_nan=True)
    assert not np.allclose(lng.iloc[cut:].to_numpy(), lng2.iloc[cut:].to_numpy(), equal_nan=True)


def test_research_and_portfolio_modes_are_not_live() -> None:
    cfg_r = load_config(CONFIG, env={"TRADING_MODE": "RESEARCH"})
    assert cfg_r.trading.mode == "RESEARCH" and cfg_r.is_live() is False
    cfg_p = load_config(CONFIG, env={"TRADING_MODE": "PORTFOLIO"})
    assert cfg_p.trading.mode == "PORTFOLIO" and cfg_p.is_live() is False
    with pytest.raises(ConfigError):
        load_config(CONFIG, env={"TRADING_MODE": "LIVE"})
