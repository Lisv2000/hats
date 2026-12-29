#!/usr/bin/env python3
"""Stage 7 comparisons: M5/M15 score mixes, walk-forward folds, ablation, LONG/SHORT split.

All parameters are uncalibrated hypotheses; results are in-sample diagnostics only.
Writes reports/backtest_variants.json and reports/backtest_variants.md.
"""

from __future__ import annotations

import json
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hats.backtesting import (  # noqa: E402
    BacktestConfig,
    align_higher_tf_series,
    combine_scores,
    compute_metrics,
    make_walk_forward_windows,
    run_backtest,
)
from hats.indicators import atr as atr_indicator  # noqa: E402
from hats.strategy import MANDATORY, WEIGHTS_M5, WEIGHTS_M15, component_signals, score_series  # noqa: E402


def load_tf(tf: str) -> pd.DataFrame:
    raw = pd.read_parquet(ROOT / "data" / "candles" / f"IMOEXF_{tf}.parquet")
    df = pd.DataFrame(
        {
            c: raw[c].astype(float).to_numpy()
            for c in ("open", "high", "low", "close", "volume", "volume_buy", "volume_sell")
        },
        index=pd.to_datetime(raw["open_time"], utc=True),
    ).sort_index()
    return df[~df.index.duplicated(keep="last")]


def mdict(m: Any) -> dict[str, Any]:
    return {k: (str(round(float(v), 2)) if isinstance(v, Decimal) else v) for k, v in m.__dict__.items()}


def main() -> int:
    m5 = load_tf("5m")
    m15 = load_tf("15m")
    cfg = BacktestConfig()
    atr5 = atr_indicator(m5["high"], m5["low"], m5["close"], 14)

    sig5 = component_signals(m5)
    l5 = score_series(sig5, WEIGHTS_M5, "LONG")
    s5 = score_series(sig5, WEIGHTS_M5, "SHORT")

    sig15 = component_signals(m15)
    l15 = align_higher_tf_series(score_series(sig15, WEIGHTS_M15, "LONG"), pd.Timedelta(minutes=15), m5.index)
    s15 = align_higher_tf_series(score_series(sig15, WEIGHTS_M15, "SHORT"), pd.Timedelta(minutes=15), m5.index)

    report: dict[str, Any] = {
        "symbol": "IMOEXF",
        "period": [str(m5.index[0]), str(m5.index[-1])],
        "bars_m5": int(len(m5)),
        "bars_m15": int(len(m15)),
        "note": "uncalibrated hypothesis parameters; in-sample diagnostics only",
        "variants": {},
        "by_side_100_0": {},
        "walk_forward": [],
        "ablation": [],
    }

    variants = {"100/0": (100, 0), "0/100": (0, 100), "50/50": (50, 50), "70/30": (70, 30), "30/70": (30, 70)}
    results: dict[str, Any] = {}
    for label, (w5, w15) in variants.items():
        lng = combine_scores({"m5": l5, "m15": l15}, {"m5": w5, "m15": w15})
        sht = combine_scores({"m5": s5, "m15": s15}, {"m5": w5, "m15": w15})
        res = run_backtest(m5, lng, sht, atr5, cfg)
        m = compute_metrics(res.trades, cfg.starting_equity)
        results[label] = res
        fees_total = sum((t.fees for t in res.trades), Decimal("0"))
        pre_fee = sum((t.pnl + t.fees for t in res.trades), Decimal("0"))
        report["variants"][label] = {"metrics": mdict(m), "signals_long": int((lng >= cfg.entry_score).sum()),
                                     "signals_short": int((sht >= cfg.entry_score).sum()),
                                     "fees_total": str(round(float(fees_total), 2)),
                                     "pre_fee_pnl": str(round(float(pre_fee), 2))}
        print(label, mdict(m)["n_trades"], mdict(m)["win_rate"], mdict(m)["net_pnl"])

    base = results["100/0"]
    for side in ("LONG", "SHORT"):
        sub = [t for t in base.trades if t.side == side]
        report["by_side_100_0"][side] = mdict(compute_metrics(sub, cfg.starting_equity))

    # walk-forward on the M5-only variant: ~20 days train / 10 days test (169 bars per day)
    bars_per_day = max(int(len(m5) / 75), 1)
    train_bars = bars_per_day * 20
    test_bars = bars_per_day * 10
    for w in make_walk_forward_windows(len(m5), train_bars=train_bars, test_bars=test_bars):
        df_w = m5.iloc[w.test_start:w.test_end]
        res_w = run_backtest(df_w, l5.iloc[w.test_start:w.test_end], s5.iloc[w.test_start:w.test_end],
                              atr5.iloc[w.test_start:w.test_end], cfg)
        m = compute_metrics(res_w.trades, cfg.starting_equity)
        report["walk_forward"].append({
            "test_start": str(df_w.index[0]), "test_end": str(df_w.index[-1]), "bars": int(len(df_w)),
            "n_trades": m.n_trades, "win_rate": m.win_rate, "net_pnl": str(m.net_pnl),
            "profit_factor": m.profit_factor, "max_drawdown": str(m.max_drawdown),
        })
        print("WF", report["walk_forward"][-1]["test_start"][:10], report["walk_forward"][-1]["n_trades"],
              report["walk_forward"][-1]["net_pnl"])

    # ablation: drop one score component at a time (M5-only)
    for comp in list(WEIGHTS_M5):
        w = {k: v for k, v in WEIGHTS_M5.items() if k != comp}
        mand = [m for m in MANDATORY if m != comp]
        l_ab = score_series(sig5, w, "LONG", mandatory=mand)
        s_ab = score_series(sig5, w, "SHORT", mandatory=mand)
        res = run_backtest(m5, l_ab, s_ab, atr5, cfg)
        m = compute_metrics(res.trades, cfg.starting_equity)
        report["ablation"].append({"dropped": comp, "n_trades": m.n_trades, "win_rate": m.win_rate,
                                   "net_pnl": str(m.net_pnl), "profit_factor": m.profit_factor})
        print("ABL drop", comp, m.n_trades, m.net_pnl)

    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports" / "backtest_variants.json").write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                                             encoding="utf-8")

    lines = ["# Варианты бэктеста IMOEXF (M5/M15), " + report["period"][0][:10] + " — " + report["period"][1][:10], "",
             "Параметры — некалиброванные гипотезы; in-sample диагностика, не ожидаемая доходность.", "",
             "| Вариант | Сделок | WR % | Net ₽ | Комиссии ₽ | PnL до комиссий ₽ | PF | MaxDD ₽ |",
             "|---|---|---|---|---|---|---|---|"]
    for label, v in report["variants"].items():
        m = v["metrics"]
        lines.append(f"| {label} | {m['n_trades']} | {m['win_rate']} | {m['net_pnl']} | "
                     f"{v['fees_total']} | {v['pre_fee_pnl']} | {m['profit_factor']} | {m['max_drawdown']} |")
    lines += ["", "## По сторонам (100/0)", "", "| Сторона | Сделок | WR % | Net ₽ | PF |", "|---|---|---|---|---|"]
    for side, m in report["by_side_100_0"].items():
        lines.append(f"| {side} | {m['n_trades']} | {m['win_rate']} | {m['net_pnl']} | {m['profit_factor']} |")
    lines += ["", "## Walk-forward (тест-окна, M5 100/0)", "", "| Тест | Сделок | WR % | Net ₽ | PF |", "|---|---|---|---|---|"]
    for w in report["walk_forward"]:
        lines.append(f"| {w['test_start'][:10]} — {w['test_end'][:10]} | {w['n_trades']} | {w['win_rate']} | "
                     f"{w['net_pnl']} | {w['profit_factor']} |")
    lines += ["", "## Ablation (исключён компонент, M5 100/0)", "", "| Исключён | Сделок | WR % | Net ₽ |",
              "|---|---|---|---|"]
    for a in report["ablation"]:
        lines.append(f"| {a['dropped']} | {a['n_trades']} | {a['win_rate']} | {a['net_pnl']} |")
    (ROOT / "reports" / "backtest_variants.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("report written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
