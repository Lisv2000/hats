from __future__ import annotations

from decimal import Decimal

import numpy as np
import pandas as pd
import pytest

from hats.core.models import OrderBook, OrderBookLevel
from hats.indicators import (
    basis_spread,
    basis_zscore,
    breadth_ratio,
    delta_oi,
    funding_rate_pct,
    lead_lag,
    order_book_imbalance,
    pct_above_ma,
    supertrend,
    weighted_momentum,
)


def _series(n: int = 80, start: float = 100.0, step: float = 1.0) -> pd.Series:
    return pd.Series(np.arange(n, dtype=float) * step + start)


def test_supertrend_uptrend_and_downtrend() -> None:
    up = _series(80, 100.0, 1.0)
    high = up + 1.0
    low = up - 1.0
    line, direction = supertrend(high, low, up, period=10, multiplier=3.0)
    assert direction.iloc[-1] == 1.0
    assert line.iloc[-1] < up.iloc[-1]

    down = _series(80, 200.0, -1.0)
    line_d, direction_d = supertrend(down + 1.0, down - 1.0, down, period=10, multiplier=3.0)
    assert direction_d.iloc[-1] == -1.0
    assert line_d.iloc[-1] > down.iloc[-1]
    assert line.iloc[:5].isna().all()


def test_order_book_imbalance() -> None:
    book = OrderBook(
        symbol="IMOEXF",
        bids=(OrderBookLevel(Decimal("2167.5"), Decimal("100")),),
        asks=(OrderBookLevel(Decimal("2168"), Decimal("100")),),
    )
    assert order_book_imbalance(book, 5) == pytest.approx(0.0)
    book2 = OrderBook(
        symbol="IMOEXF",
        bids=(OrderBookLevel(Decimal("2167.5"), Decimal("300")),),
        asks=(OrderBookLevel(Decimal("2168"), Decimal("100")),),
    )
    assert order_book_imbalance(book2, 5) == pytest.approx(0.5)
    empty = OrderBook(symbol="IMOEXF")
    assert order_book_imbalance(empty, 5) == 0.0


def test_basis_and_zscore() -> None:
    idx = pd.RangeIndex(80)
    index = pd.Series(np.linspace(2100, 2200, 80), index=idx)
    fut = index + 5.0
    b = basis_spread(fut, index)
    assert (b == 5.0).all()
    z = basis_zscore(b, 20)
    assert z.dropna().empty  # constant basis -> std 0 -> NaN z-score
    varying = pd.Series(np.sin(np.arange(80) / 5.0) * 3.0)
    zv = basis_zscore(varying, 20).dropna()
    assert len(zv) > 0 and zv.abs().max() <= 5.0


def test_weighted_momentum_and_breadth() -> None:
    ret = pd.DataFrame({"A": [0.01, -0.01], "B": [0.02, 0.0]})
    w = pd.Series({"A": 0.5, "B": 0.5})
    wm = weighted_momentum(ret, w)
    assert wm.iloc[0] == pytest.approx(0.015)
    br = breadth_ratio(ret)
    assert br.iloc[0] == pytest.approx(1.0)
    assert br.iloc[1] == pytest.approx(-0.5)


def test_pct_above_ma() -> None:
    prices = pd.DataFrame({"A": np.arange(1.0, 41.0), "B": np.arange(40.0, 0.0, -1.0)})
    r = pct_above_ma(prices, 20).dropna()
    assert (r.iloc[20:] == 0.5).all()


def test_lead_lag_detects_shift() -> None:
    rng = np.random.default_rng(3)
    a = pd.Series(rng.normal(size=400))
    b = a.shift(2)
    res = lead_lag(a, b, max_lag=6)
    assert int(res["lag"]) == 2
    assert abs(res["corr"]) > 0.99


def test_delta_oi_and_funding() -> None:
    oi = pd.Series([100.0, 110.0, 105.0])
    d = delta_oi(oi)
    assert d.iloc[1] == 10.0 and d.iloc[2] == -5.0
    swap = pd.Series([10.0, 0.0])
    price = pd.Series([2000.0, 2000.0])
    f = funding_rate_pct(swap, price, 10.0)
    assert f.iloc[0] == pytest.approx(10.0 / 20000.0 * 100.0)
    assert f.iloc[1] == 0.0
