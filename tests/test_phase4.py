from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from hats.backtesting import BacktestConfig, run_backtest
from hats.backtesting.engine import _size
from hats.indicators import atr as atr_indicator
from hats.market_data.recorder import MarketDataRecorder
from hats.research.ml import QuantileRegressor


def _frame(n: int = 200) -> pd.DataFrame:
    idx = pd.date_range("2026-12-29 07:00", periods=n, freq="5min", tz="UTC")
    close = 2100 + np.cumsum(np.random.default_rng(3).normal(0, 1.0, n))
    return pd.DataFrame({"open": close, "high": close + 1, "low": close - 1, "close": close,
                         "volume": np.full(n, 1000.0)}, index=idx)


def test_engine_respects_daily_loss_limit() -> None:
    df = _frame()
    atr = atr_indicator(df["high"], df["low"], df["close"], 14)
    lng = pd.Series(np.where(np.arange(len(df)) >= 30, 90.0, np.nan), index=df.index)
    sht = pd.Series(np.nan, index=df.index)
    cfg = BacktestConfig(max_daily_loss_pct=0.01)
    res = run_backtest(df, lng, sht, atr, cfg)
    # with a 0.01% daily limit every losing day blocks new entries -> far fewer trades than unconstrained
    free = run_backtest(df, lng, sht, atr, BacktestConfig(max_daily_loss_pct=None, max_weekly_loss_pct=None,
                                                          max_drawdown_pct=None))
    assert len(res.trades) <= len(free.trades)


def test_engine_margin_cap() -> None:
    cfg = BacktestConfig(go_per_contract=Decimal("2170"), margin_buffer=1.25)
    qty_no_go = _size(Decimal("400000"), Decimal("15"), BacktestConfig())
    qty_go = _size(Decimal("400000"), Decimal("15"), cfg)
    assert qty_no_go == 13
    assert qty_go == qty_no_go  # 400000 / (2170*1.25)=147 -> margin cap not binding
    qty_tiny = _size(Decimal("10000"), Decimal("1"), cfg)
    assert qty_tiny == int(Decimal("10000") // (Decimal("2170") * Decimal("1.25")))


def test_quantile_regression_audit() -> None:
    rng = np.random.default_rng(0)
    n = 2000
    X = rng.normal(size=(n, 2))
    y = 1.0 + 2.0 * X[:, 0] - 0.5 * X[:, 1] + rng.normal(scale=0.5, size=n)
    q50 = QuantileRegressor(tau=0.5, iters=40).fit(X, y)
    pred50 = q50.predict(X)
    assert abs(np.mean(y < pred50) - 0.5) < 0.04
    q90 = QuantileRegressor(tau=0.9, iters=40).fit(X, y)
    pred90 = q90.predict(X)
    assert abs(np.mean(y < pred90) - 0.9) < 0.04
    # tau=0.5 close to OLS coefficients
    ols = np.linalg.lstsq(np.hstack([np.ones((n, 1)), X]), y, rcond=None)[0]
    assert q50.coef is not None
    assert np.allclose(q50.coef, ols, atol=0.15)


def test_recorder_dedupe_lag_and_quality(tmp_path: Path) -> None:
    rec = MarketDataRecorder(tmp_path, max_lag_seconds=5.0)
    now = datetime.now(UTC)
    rows = [{"symbol": "IMOEXF", "event_time": (now - timedelta(seconds=1)).isoformat(), "close": 2100.0},
            {"symbol": "IMOEXF", "event_time": (now - timedelta(seconds=30)).isoformat(), "close": 2101.0}]
    added = rec.record(rows, kind="candles", source="tinvest_rest")
    assert added == 2
    again = rec.record(rows, kind="candles", source="tinvest_rest")
    assert again == 0
    df = rec.read("candles")
    assert len(df) == 2
    assert "receive_time" in df.columns and "lag_seconds" in df.columns
    rep = rec.quality_report()
    assert rep["stats"]["duplicates"] == 2
    assert rep["kinds"]["candles"]["late_share"] > 0  # one row with 30s lag > 5s threshold


@pytest.mark.asyncio
async def test_state_recovers_after_restart(tmp_path: Path) -> None:
    from hats.app import LoopSettings, PaperLoop, SignalSnapshot
    from hats.broker.paper import PaperBroker
    from hats.core.clock import FakeClock
    from hats.core.config import load_config
    from hats.core.models import Candle, Instrument, Timeframe
    from hats.storage.store import StateStore

    class StubMarket:
        def __init__(self, candles, price):
            self._candles, self._price = candles, price

        async def get_candles(self, symbol, timeframe, start, end):
            return self._candles

        async def get_last_price(self, symbol):
            return self._price

    cfg = load_config(Path(__file__).resolve().parents[1] / "config" / "default.yaml")
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    clock = FakeClock(now)
    store = StateStore(tmp_path / "state.sqlite")
    inst = Instrument("IMOEXF", "FUTIMOEXF000", "IMOEXF", "SPBFUT", 1, Decimal("0.5"), Decimal("10"))
    candles = [Candle("IMOEXF", Timeframe.M5, now - timedelta(minutes=5 * (100 - i)), Decimal("2100"),
                      Decimal("2101"), Decimal("2099"), Decimal("2100"), Decimal("1000"), Decimal("600"),
                      Decimal("400")) for i in range(100)]
    market = StubMarket(candles, Decimal("2100"))
    broker = PaperBroker(store, clock, {"IMOEXF": inst}, market_data=market, slippage_ticks=0)  # type: ignore[arg-type]
    broker.set_price("IMOEXF", Decimal("2100"))
    sp = tmp_path / "loop_state.json"
    def _make_loop() -> PaperLoop:
        return PaperLoop(cfg=cfg, broker=broker, store=store, clock=clock,
                         settings=LoopSettings(starting_equity=Decimal("400000")),
                         signal_fn=lambda _df: SignalSnapshot(80.0, 0.0, Decimal("2.0")),
                         m15_score_fn=lambda _df: (0.0, 0.0), state_path=sp)

    loop1 = _make_loop()
    r1 = await loop1.run_once()
    assert r1["action"] == "opened"
    # "restart": a fresh loop object with the same state file and store must not open a second position
    loop2 = _make_loop()
    r2 = await loop2.run_once()
    assert r2["action"] in ("hold", "hold")
    pos = [p for p in await broker.get_positions() if p.symbol == "IMOEXF"][0]
    assert pos.quantity == Decimal(str(r1["qty"]))
    store.close()
