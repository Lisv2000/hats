#!/usr/bin/env python3
"""Does the score carry any information at all? Forward-return study (non-overlapping samples).

For LONG signals with score >= threshold: mean forward return over H bars (gross),
the same net of a round-trip cost, hit rate, and a t-stat on non-overlapping trades.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hats.strategy import WEIGHTS_M5, component_signals, score_series  # noqa: E402

THRESHOLDS = (65, 70, 75, 80, 85, 90)
HORIZONS = (3, 6, 12, 24)
ROUND_TRIP_COST_PCT = 0.05  # 0.025% per side commission, slippage in ticks excluded


def load_m5() -> pd.DataFrame:
    raw = pd.read_parquet(ROOT / "data" / "candles" / "IMOEXF_5m.parquet")
    df = pd.DataFrame(
        {c: raw[c].astype(float).to_numpy()
         for c in ("open", "high", "low", "close", "volume", "volume_buy", "volume_sell")},
        index=pd.to_datetime(raw["open_time"], utc=True),
    ).sort_index()
    return df[~df.index.duplicated(keep="last")]


def non_overlapping(mask: np.ndarray, horizon: int) -> list[int]:
    out: list[int] = []
    i = 0
    n = len(mask)
    while i < n - horizon:
        if mask[i]:
            out.append(i)
            i += horizon
        else:
            i += 1
    return out


def study(df: pd.DataFrame, score: pd.Series, side: str) -> list[dict[str, object]]:
    res = []
    close = df["close"].to_numpy(dtype=float)
    s = score.to_numpy(dtype=float)
    sign = 1.0 if side == "LONG" else -1.0
    for h in HORIZONS:
        fwd = (close[h:] / close[:-h] - 1.0) * 100.0 * sign
        for thr in THRESHOLDS:
            mask = np.nan_to_num(s, nan=-1.0) >= thr
            picks = non_overlapping(mask, h)
            r = np.array([fwd[i] for i in picks if i < len(fwd)])
            if len(r) < 5:
                continue
            net = r - ROUND_TRIP_COST_PCT
            res.append({
                "side": side, "horizon_bars": h, "threshold": thr, "n": int(len(r)),
                "gross_pct": round(float(r.mean()), 4), "net_pct": round(float(net.mean()), 4),
                "hit_rate_pct": round(float((net > 0).mean() * 100), 1),
                "t_stat": round(float(r.mean() / (r.std(ddof=1) / np.sqrt(len(r)))), 2) if len(r) > 2 else 0.0,
            })
    return res


def main() -> int:
    m5 = load_m5()
    sig = component_signals(m5)
    lng = score_series(sig, WEIGHTS_M5, "LONG")
    sht = score_series(sig, WEIGHTS_M5, "SHORT")
    rows = study(m5, lng, "LONG") + study(m5, sht, "SHORT")

    base = []
    close = m5["close"].to_numpy(dtype=float)
    for h in HORIZONS:
        fwd = (close[h:] / close[:-h] - 1.0) * 100.0
        base.append({"horizon_bars": h, "n": int(len(fwd)), "mean_pct": round(float(fwd.mean()), 4),
                     "hit_rate_pct": round(float((fwd > 0).mean() * 100), 1)})

    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports" / "signal_edge.json").write_text(
        json.dumps({"rows": rows, "baseline_all_bars": base}, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = ["# Есть ли информация в score (IMOEXF M5, 15.10–29.12.2026)", "",
             "Неперекрывающиеся сделки; издержки 0.05% на круг. Baseline — все бары.", "",
             "| Сторона | Горизонт | Порог | N | Gross % | Net % | Hit net % | t |", "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        lines.append(f"| {r['side']} | {r['horizon_bars']} | {r['threshold']} | {r['n']} | {r['gross_pct']} | "
                     f"{r['net_pct']} | {r['hit_rate_pct']} | {r['t_stat']} |")
    (ROOT / "reports" / "signal_edge.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    good = [r for r in rows if float(str(r["net_pct"])) > 0]
    print("rows:", len(rows), "positive net rows:", len(good))
    for r in sorted(rows, key=lambda x: -float(str(x["net_pct"])))[:10]:
        print(r)
    print("baseline:", base)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
