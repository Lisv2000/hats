#!/usr/bin/env python3
"""Backtest demo on real IMOEXF M5 candles (cached in data/candles).

Reads the Parquet cache, builds M5 scores (WEIGHTS_M5), runs the event-driven engine
and writes reports/backtest_demo.json. Signal parameters are hypotheses — results are
in-sample and must not be treated as expected live performance.
"""

from __future__ import annotations

import json
import sys
from decimal import Decimal
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hats.backtesting import BacktestConfig, compute_metrics, run_backtest  # noqa: E402
from hats.indicators import atr as atr_indicator  # noqa: E402
from hats.strategy import WEIGHTS_M5, component_signals, score_series  # noqa: E402


def main() -> int:
    path = ROOT / "data" / "candles" / "IMOEXF_5m.parquet"
    raw = pd.read_parquet(path)
    df = pd.DataFrame(
        {
            "open": raw["open"].astype(float).to_numpy(),
            "high": raw["high"].astype(float).to_numpy(),
            "low": raw["low"].astype(float).to_numpy(),
            "close": raw["close"].astype(float).to_numpy(),
            "volume": raw["volume"].astype(float).to_numpy(),
            "volume_buy": raw["volume_buy"].astype(float).to_numpy(),
            "volume_sell": raw["volume_sell"].astype(float).to_numpy(),
        },
        index=pd.to_datetime(raw["open_time"], utc=True),
    ).sort_index()
    df = df[~df.index.duplicated(keep="last")]

    sig = component_signals(df)
    long_score = score_series(sig, WEIGHTS_M5, "LONG")
    short_score = score_series(sig, WEIGHTS_M5, "SHORT")
    atr_s = atr_indicator(df["high"], df["low"], df["close"], 14)

    cfg = BacktestConfig(starting_equity=Decimal("400000"))
    res = run_backtest(df, long_score, short_score, atr_s, cfg)
    m = compute_metrics(res.trades, cfg.starting_equity)

    report = {
        "symbol": "IMOEXF",
        "timeframe": "5m",
        "bars": int(len(df)),
        "period": [str(df.index[0]), str(df.index[-1])],
        "config": {
            "entry_score": cfg.entry_score, "exit_score": cfg.exit_score, "stop_atr": cfg.stop_atr,
            "trail_atr": cfg.trail_atr, "risk_pct": cfg.risk_pct, "starting_equity": str(cfg.starting_equity),
            "commission_rate": str(cfg.commission_rate), "slippage_ticks": cfg.slippage_ticks,
        },
        "metrics": {k: str(v) if isinstance(v, Decimal) else v for k, v in m.__dict__.items()},
        "trades_sample": [
            {"side": t.side, "entry_time": str(t.entry_time), "exit_time": str(t.exit_time),
             "entry": str(t.entry_price), "exit": str(t.exit_price), "qty": t.quantity,
             "pnl": str(t.pnl), "fees": str(t.fees), "reason": t.reason, "bars": t.bars}
            for t in res.trades[:5]
        ],
        "note": "hypothesis parameters, in-sample demo; not a validated expectation",
    }
    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports" / "backtest_demo.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                                          encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=1)[:3000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
