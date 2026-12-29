#!/usr/bin/env python3
"""Phase 6A.1 practical check: run_backtest on the unified core, real IMOEXF data.

Runs two windows (2940 M5 bars and the full available history) with M5 entry and M15 confirmation add,
and writes reports/PHASE6A1_BACKTEST_RESULTS.json.
"""

from __future__ import annotations

import json
import sys
import time
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hats.backtesting import BacktestConfig, compute_metrics, run_backtest  # noqa: E402
from hats.indicators import atr as atr_indicator  # noqa: E402
from hats.strategy import WEIGHTS_M5, WEIGHTS_M15, component_signals, score_series  # noqa: E402


def load(tf: str) -> pd.DataFrame:
    raw = pd.read_parquet(ROOT / "data" / "candles" / f"IMOEXF_{tf}.parquet")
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
    return df[~df.index.duplicated(keep="last")]


def m15_confirmation(m15: pd.DataFrame, index: pd.DatetimeIndex) -> tuple[pd.Series, pd.Series]:
    sig = component_signals(m15)
    long15 = score_series(sig, WEIGHTS_M15, "LONG")
    short15 = score_series(sig, WEIGHTS_M15, "SHORT")
    avail_idx = long15.index + pd.Timedelta(minutes=15)  # score is available only after the M15 bar closes
    tbl = pd.DataFrame({"long": long15.to_numpy(), "short": short15.to_numpy()}, index=avail_idx)
    tbl = tbl[~tbl.index.duplicated()].sort_index()
    return (tbl["long"].reindex(index, method="ffill"), tbl["short"].reindex(index, method="ffill"))


def run(df: pd.DataFrame, conf_long: pd.Series, conf_short: pd.Series, cfg: BacktestConfig) -> dict[str, Any]:
    sig = component_signals(df)
    long_s = score_series(sig, WEIGHTS_M5, "LONG")
    short_s = score_series(sig, WEIGHTS_M5, "SHORT")
    atr_s = atr_indicator(df["high"], df["low"], df["close"], 14)
    t0 = time.time()
    res = run_backtest(df, long_s, short_s, atr_s, cfg,
                       confirm_long_score=conf_long, confirm_short_score=conf_short)
    elapsed = time.time() - t0
    m = compute_metrics(res.trades, cfg.starting_equity)
    eq = res.equity_curve
    max_dd = 0.0
    peak = float(cfg.starting_equity)
    for v in eq.to_numpy():
        peak = max(peak, v)
        max_dd = max(max_dd, (peak - v) / peak * 100 if peak > 0 else 0.0)
    fees = sum((t.fees for t in res.trades), Decimal("0"))
    add_fills = sum(1 for f in res.fills if f.action.value == "ADD")
    return {
        "bars": int(len(df)),
        "period": [str(df.index[0]), str(df.index[-1])],
        "seconds": round(elapsed, 2),
        "trades": len(res.trades),
        "adds": res.adds,
        "add_fills": add_fills,
        "fills": len(res.fills),
        "fees_total": str(fees),
        "final_equity": str(res.final_equity),
        "net_pnl": str(res.final_equity - cfg.starting_equity),
        "profit_factor": str(getattr(m, "profit_factor", "")),
        "win_rate": str(getattr(m, "win_rate", "")),
        "max_drawdown_pct": round(max_dd, 3),
        "halted": res.halted,
        "final_risk_state": res.final_risk_state,
        "stop_reason": ("risk HALT (drawdown/weekly limit)" if res.halted
                        else "risk RESTRICTED (drawdown >= max_dd/2): new entries blocked"
                        if res.final_risk_state == "RESTRICTED" else "end of data"),
        "metrics": {k: str(v) for k, v in m.__dict__.items()},
        "trades_sample": [
            {"side": t.side, "entry": str(t.entry_price), "exit": str(t.exit_price), "qty": t.quantity,
             "pnl": str(t.pnl), "reason": t.reason, "bars": t.bars}
            for t in res.trades[-3:]
        ],
    }


def main() -> int:
    df = load("5m")
    m15 = load("15m")
    conf_long, conf_short = m15_confirmation(m15, df.index)
    cfg = BacktestConfig(confirm_score=75.0)

    short_df = df.iloc[-2940:]
    out = {
        "symbol": "IMOEXF",
        "timeframe": "M5 entry / M15 confirmation",
        "config": {
            "entry_score": cfg.entry_score, "exit_score": cfg.exit_score, "confirm_score": cfg.confirm_score,
            "stop_atr": cfg.stop_atr, "trail_atr": cfg.trail_atr, "risk_pct": cfg.risk_pct,
            "max_drawdown_pct": cfg.max_drawdown_pct, "max_daily_loss_pct": cfg.max_daily_loss_pct,
            "max_weekly_loss_pct": cfg.max_weekly_loss_pct, "commission_rate": str(cfg.commission_rate),
            "slippage_ticks": cfg.slippage_ticks, "add_min_profit_pct": cfg.add_min_profit_pct,
            "go_per_contract": str(cfg.go_per_contract),
        },
        "runs": {
            "last_2940_m5": run(short_df, conf_long.reindex(short_df.index), conf_short.reindex(short_df.index), cfg),
            "full_history": run(df, conf_long, conf_short, cfg),
            "full_history_without_adds": run(df, conf_long, conf_short,
                                             BacktestConfig(confirm_score=None)),
            "full_history_no_risk_gates": run(df, conf_long, conf_short,
                                              BacktestConfig(confirm_score=75.0, max_drawdown_pct=None,
                                                             max_daily_loss_pct=None, max_weekly_loss_pct=None)),
        },
    }
    path = ROOT / "reports" / "PHASE6A1_BACKTEST_RESULTS.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    for k, v in out["runs"].items():
        print(k, v["bars"], "bars", v["trades"], "trades", v["adds"], "adds", v["net_pnl"], "pnl",
              "fees", v["fees_total"], "PF", v["profit_factor"], "DD%", v["max_drawdown_pct"],
              "halted", v["halted"], f'{v["seconds"]}s')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
