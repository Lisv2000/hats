#!/usr/bin/env python3
"""Adaptive review on real IMOEXF M5 data: per-side stats, blended weights, param suggestion.

Writes reports/adaptive_review.json and reports/adaptive_review.md.
Nothing is applied to LIVE: the engine only reports suggestions.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hats.adaptive import AdaptiveEngine, ParamSet  # noqa: E402
from hats.backtesting import BacktestConfig, run_backtest  # noqa: E402
from hats.core.config import load_config  # noqa: E402
from hats.indicators import atr as atr_indicator  # noqa: E402
from hats.strategy import WEIGHTS_M5, component_signals, score_series  # noqa: E402


def load_m5() -> pd.DataFrame:
    raw = pd.read_parquet(ROOT / "data" / "candles" / "IMOEXF_5m.parquet")
    df = pd.DataFrame(
        {c: raw[c].astype(float).to_numpy()
         for c in ("open", "high", "low", "close", "volume", "volume_buy", "volume_sell")},
        index=pd.to_datetime(raw["open_time"], utc=True),
    ).sort_index()
    return df[~df.index.duplicated(keep="last")]


def main() -> int:
    m5 = load_m5()
    sig = component_signals(m5)
    lng = score_series(sig, WEIGHTS_M5, "LONG")
    sht = score_series(sig, WEIGHTS_M5, "SHORT")
    atr5 = atr_indicator(m5["high"], m5["low"], m5["close"], 14)
    cfg = load_config(ROOT / "config" / "default.yaml")

    base = run_backtest(m5, lng, sht, atr5, BacktestConfig())
    eng = AdaptiveEngine(cfg.adaptive, weights={"LONG": 0.5, "SHORT": 0.5}, params=ParamSet())
    rep = eng.review(base.trades, key_fn=lambda t: t.side)

    grid = [ParamSet(e, s, tr) for e in (80.0, 85.0) for s in (1.5, 2.5) for tr in (3.0, 4.0)]
    opt = eng.suggest_params(m5, lng, sht, atr5, grid, min_trades=15)

    rows_sorted: list[dict[str, Any]] = sorted(opt.rows, key=lambda r: float(str(r["net"])), reverse=True)
    report = {
        "bars": int(len(m5)),
        "period": [str(m5.index[0]), str(m5.index[-1])],
        "stats": {k: {"n": v.n, "win_rate": v.win_rate, "net": str(v.net_pnl), "pf": v.profit_factor,
                      "sharpe": v.sharpe, "max_dd": str(v.max_drawdown)} for k, v in rep.stats.items()},
        "weights_before": {"LONG": 0.5, "SHORT": 0.5},
        "weights_after": rep.weights,
        "live_applied": rep.live_applied,
        "params_accepted": rep.params_accepted,
        "suggestion": {
            "best": None if opt.best is None else {"entry": opt.best.entry_score, "stop": opt.best.stop_atr,
                                                    "trail": opt.best.trail_atr},
            "best_net": str(opt.best_net), "current_net": None if opt.current_net is None else str(opt.current_net),
            "accepted": opt.accepted, "reason": opt.reason,
        },
        "grid_top5": rows_sorted[:5],
        "note": "suggestions only; live_applied=false; params uncalibrated, see backtest reports",
    }
    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports" / "adaptive_review.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                                            encoding="utf-8")

    lines = ["# Adaptive review (IMOEXF M5, 15.10–29.12.2026)", "",
             "| Сегмент | Сделок | WR % | Net ₽ | PF | Sharpe | MaxDD ₽ |", "|---|---|---|---|---|---|---|"]
    for k, v in rep.stats.items():
        lines.append(f"| {k} | {v.n} | {v.win_rate} | {v.net_pnl} | {v.profit_factor} | {v.sharpe} | {v.max_drawdown} |")
    lines += ["", f"Весов до: LONG 0.5 / SHORT 0.5 → после: {json.dumps(rep.weights, ensure_ascii=False)}",
              "", f"Предложение параметров: {json.dumps(report['suggestion'], ensure_ascii=False)}",
              "", "| entry | stop | trail | Сделок | Net ₽ |", "|---|---|---|---|---|"]
    for r in rows_sorted[:10]:
        lines.append(f"| {r['entry']} | {r['stop']} | {r['trail']} | {r['n']} | {r['net']} |")
    (ROOT / "reports" / "adaptive_review.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(json.dumps({k: report[k] for k in ("stats", "weights_after", "live_applied", "suggestion")},
                     ensure_ascii=False, indent=1))
    print("top5:", rows_sorted[:5])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
