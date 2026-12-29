#!/usr/bin/env python3
"""Threshold calibration for the M5-only variant + walk-forward parameter selection.

Grid: entry_score x stop_atr x trail_atr. In-sample grid is diagnostic only;
the honest test is the walk-forward: choose the best config on each train window,
apply it to the next (unseen) test window.

Writes reports/calibration.md and reports/calibration.json.
"""

from __future__ import annotations

import json
import sys
from itertools import product
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hats.backtesting import (  # noqa: E402
    BacktestConfig,
    compute_metrics,
    make_walk_forward_windows,
    run_backtest,
)
from hats.indicators import atr as atr_indicator  # noqa: E402
from hats.strategy import WEIGHTS_M5, component_signals, score_series  # noqa: E402

GRID_ENTRY = (65.0, 70.0, 75.0, 80.0, 85.0)
GRID_STOP = (1.5, 2.5)
GRID_TRAIL = (2.0, 3.0, 4.0)
MIN_TRADES_TRAIN = 15


def load_m5() -> pd.DataFrame:
    raw = pd.read_parquet(ROOT / "data" / "candles" / "IMOEXF_5m.parquet")
    df = pd.DataFrame(
        {c: raw[c].astype(float).to_numpy()
         for c in ("open", "high", "low", "close", "volume", "volume_buy", "volume_sell")},
        index=pd.to_datetime(raw["open_time"], utc=True),
    ).sort_index()
    return df[~df.index.duplicated(keep="last")]


def run_cfg(df: pd.DataFrame, lng: pd.Series, sht: pd.Series, atr_s: pd.Series,
            entry: float, stop: float, trail: float) -> tuple[int, float, str, float]:
    cfg = BacktestConfig(entry_score=entry, stop_atr=stop, trail_atr=trail)
    res = run_backtest(df, lng, sht, atr_s, cfg)
    m = compute_metrics(res.trades, cfg.starting_equity)
    return m.n_trades, m.win_rate, str(m.net_pnl), m.profit_factor


def main() -> int:
    m5 = load_m5()
    atr5 = atr_indicator(m5["high"], m5["low"], m5["close"], 14)
    sig5 = component_signals(m5)
    lng = score_series(sig5, WEIGHTS_M5, "LONG")
    sht = score_series(sig5, WEIGHTS_M5, "SHORT")

    rows: list[dict[str, Any]] = []
    for entry, stop, trail in product(GRID_ENTRY, GRID_STOP, GRID_TRAIL):
        n, wr, net, pf = run_cfg(m5, lng, sht, atr5, entry, stop, trail)
        rows.append({"entry": entry, "stop": stop, "trail": trail, "n": n, "wr": wr,
                     "net": float(net), "pf": pf})
    grid = pd.DataFrame(rows).sort_values("net", ascending=False)
    best = grid.iloc[0].to_dict()
    print("best in-sample:", best)
    print(grid.head(8).to_string(index=False))

    # walk-forward parameter selection
    bars_per_day = max(int(len(m5) / 75), 1)
    windows = make_walk_forward_windows(len(m5), train_bars=bars_per_day * 25, test_bars=bars_per_day * 10)
    wf_rows: list[dict[str, Any]] = []
    for w in windows:
        tr = m5.iloc[w.train_start:w.train_end]
        te = m5.iloc[w.test_start:w.test_end]
        tr_l, tr_s = lng.iloc[w.train_start:w.train_end], sht.iloc[w.train_start:w.train_end]
        te_l, te_s = lng.iloc[w.test_start:w.test_end], sht.iloc[w.test_start:w.test_end]
        tr_a, te_a = atr5.iloc[w.train_start:w.train_end], atr5.iloc[w.test_start:w.test_end]
        best_tr = None
        for entry, stop, trail in product(GRID_ENTRY, GRID_STOP, GRID_TRAIL):
            n, wr, net, pf = run_cfg(tr, tr_l, tr_s, tr_a, entry, stop, trail)
            if n < MIN_TRADES_TRAIN:
                continue
            row = {"entry": entry, "stop": stop, "trail": trail, "n": n, "net": float(net)}
            if best_tr is None or row["net"] > best_tr["net"]:
                best_tr = row
        if best_tr is None:
            best_tr = {"entry": 65.0, "stop": 1.5, "trail": 2.0}
        n, wr, net, pf = run_cfg(te, te_l, te_s, te_a, best_tr["entry"], best_tr["stop"], best_tr["trail"])
        wf_rows.append({
            "train": f"{tr.index[0].date()}..{tr.index[-1].date()}",
            "test": f"{te.index[0].date()}..{te.index[-1].date()}",
            "chosen": f"entry={best_tr['entry']} stop={best_tr['stop']} trail={best_tr['trail']}",
            "train_net": round(best_tr["net"], 2),
            "test_trades": n, "test_wr": wr, "test_net": float(net), "test_pf": pf,
        })
        print("WF", wf_rows[-1])

    total_test = sum(r["test_net"] for r in wf_rows)
    report = {
        "grid_best": best,
        "grid_top10": grid.head(10).to_dict(orient="records"),
        "walk_forward": wf_rows,
        "walk_forward_total_test_net": round(total_test, 2),
        "note": "in-sample grid is diagnostic; walk-forward is the honest estimate",
    }
    (ROOT / "reports" / "calibration.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str),
                                                        encoding="utf-8")

    lines = ["# Калибровка порогов M5 (IMOEXF, 15.10–29.12.2026)", "",
             "Сетка entry_score × stop_atr × trail_atr; in-sample — диагностика, walk-forward — честная оценка.", "",
             "## Топ-8 сетки (in-sample)", "", "| entry | stop ATR | trail ATR | Сделок | WR % | Net ₽ | PF |",
             "|---|---|---|---|---|---|---|"]
    for r in grid.head(8).to_dict(orient="records"):
        lines.append(f"| {r['entry']} | {r['stop']} | {r['trail']} | {r['n']} | {r['wr']} | {r['net']:.0f} | {r['pf']} |")
    lines += ["", "## Walk-forward с подбором параметров (train 25 дн → test 10 дн)", "",
              "| Train | Test | Выбрано | Net train ₽ | Сделок test | WR % | Net test ₽ | PF test |",
              "|---|---|---|---|---|---|---|---|"]
    for r in wf_rows:
        lines.append(f"| {r['train']} | {r['test']} | {r['chosen']} | {r['train_net']:.0f} | {r['test_trades']} | "
                     f"{r['test_wr']} | {r['test_net']:.0f} | {r['test_pf']} |")
    lines += ["", f"Сумма по тест-окнам: **{total_test:.0f} ₽**."]
    (ROOT / "reports" / "calibration.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("total test net:", round(total_test, 2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
