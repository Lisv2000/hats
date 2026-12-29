#!/usr/bin/env python3
"""P2 ML Edge Engine: Ridge / Logistic / Quantile / (optional LightGBM) on hand-built features.

Train 2024 -> validate 2025 -> retrospective 2026. Target: forward net return h=24 bars M5.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hats.research import build_features  # noqa: E402
from hats.research.ml import Logistic, QuantileRegressor, Ridge, ic, top_decile_mean  # noqa: E402

SRC = ROOT / "data" / "candles"
R = ROOT / "reports"
FEATURES = ["atr_pct_rank", "vwap_z", "ema_slope_atr", "kama_slope_atr", "efficiency_ratio", "adx",
            "plus_di", "minus_di", "donchian_pos", "rvol", "rsi14",
            "gap_atr", "ret1_atr", "time_min", "weekday", "trend_m15", "trend_h1", "trend_h4",
            "atr_rank_m15", "h4_range_pos", "d1_range_pos"]


def load(name: str) -> pd.DataFrame:
    raw = pd.read_parquet(SRC / name)
    d = pd.DataFrame({c: raw[c].astype(float).to_numpy() for c in
                      ("open", "high", "low", "close", "volume", "volume_buy", "volume_sell")},
                     index=pd.to_datetime(raw["open_time"], utc=True)).sort_index()
    return d[~d.index.duplicated(keep="last")]


def resample_tf(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    return df.resample(rule).agg({"open": "first", "high": "max", "low": "min", "close": "last",
                                  "volume": "sum", "volume_buy": "sum", "volume_sell": "sum"}).dropna()


def main() -> int:
    m5 = load("IMOEXF_5m.parquet")
    m15, h1 = load("IMOEXF_15m.parquet"), load("IMOEXF_1h.parquet")
    h4, d1 = resample_tf(h1, "4h"), resample_tf(h1, "1D")
    f = build_features(m5, m15=m15, h1=h1, h4=h4, d1=d1)

    close = m5["close"].to_numpy(dtype=float)
    entry = np.concatenate([m5["open"].to_numpy(dtype=float)[1:], [np.nan]])
    h = 24
    n = len(m5)
    fwd = np.full(n, np.nan)
    idx = np.arange(n)
    ok = idx + h < n
    fwd[ok] = (close[idx[ok] + h] / entry[ok] - 1.0) * 100.0
    cost = 200.0 * 0.00025 + 100.0 * (2.0 * 0.5 / close)
    y = fwd - cost

    X = f[FEATURES].to_numpy(dtype=float)
    years = np.asarray(m5.index.year)
    valid = np.isfinite(y) & np.isfinite(X).all(axis=1)
    tr = valid & (years == 2024)
    va = valid & (years == 2025)
    re = valid & (years == 2026)

    mu = X[tr].mean(axis=0)
    sd = X[tr].std(axis=0)
    sd[sd == 0] = 1.0
    Xs = (X - mu) / sd

    rows = []
    ridge = Ridge(alpha=10.0).fit(Xs[tr], y[tr])
    for name, mask in (("2024 train", tr), ("2025 validation", va), ("2026 retrospective", re)):
        p = ridge.predict(Xs[mask])
        top_mean, top_n = top_decile_mean(p, y[mask])
        rows.append({"model": "Ridge(alpha=10)", "period": name, "n": int(mask.sum()), "ic": round(ic(p, y[mask]), 4),
                     "top_decile_net": round(top_mean, 4), "top_n": top_n,
                     "baseline_net": round(float(np.mean(y[mask])), 4)})

    y_bin = (y > 0).astype(float)
    log = Logistic(l2=1.0).fit(Xs[tr], y_bin[tr])
    for name, mask in (("2024 train", tr), ("2025 validation", va), ("2026 retrospective", re)):
        p = log.predict_proba(Xs[mask])
        top_mean, top_n = top_decile_mean(p, y[mask])
        rows.append({"model": "Logistic(l2=1)", "period": name, "n": int(mask.sum()), "ic": round(ic(p, y[mask]), 4),
                     "top_decile_net": round(top_mean, 4), "top_n": top_n,
                     "baseline_net": round(float(np.mean(y[mask])), 4)})

    qr = QuantileRegressor(tau=0.5).fit(Xs[tr], y[tr])
    for name, mask in (("2024 train", tr), ("2025 validation", va), ("2026 retrospective", re)):
        p = qr.predict(Xs[mask])
        top_mean, top_n = top_decile_mean(p, y[mask])
        rows.append({"model": "Quantile(tau=0.5)", "period": name, "n": int(mask.sum()), "ic": round(ic(p, y[mask]), 4),
                     "top_decile_net": round(top_mean, 4), "top_n": top_n,
                     "baseline_net": round(float(np.mean(y[mask])), 4)})

    lgb_note = "LightGBM/CatBoost не установлены — не обучались"
    try:
        import lightgbm as lgb  # type: ignore[import-not-found]

        model = lgb.LGBMRegressor(n_estimators=200, learning_rate=0.05, max_depth=4, verbose=-1)
        model.fit(Xs[tr], y[tr])
        for name, mask in (("2024 train", tr), ("2025 validation", va), ("2026 retrospective", re)):
            p = model.predict(Xs[mask])
            top_mean, top_n = top_decile_mean(p, y[mask])
            rows.append({"model": "LightGBM(d=4,200)", "period": name, "n": int(mask.sum()),
                         "ic": round(ic(p, y[mask]), 4), "top_decile_net": round(top_mean, 4), "top_n": top_n,
                         "baseline_net": round(float(np.mean(y[mask])), 4)})
        lgb_note = "LightGBM обучен"
    except Exception as exc:  # noqa: BLE001
        lgb_note = f"LightGBM недоступен: {type(exc).__name__}"

    res = pd.DataFrame(rows)
    res.to_parquet(R / "ML_EDGE_RESULTS.parquet", index=False)
    md = ["# ML EDGE REPORT (target: forward net return h=24, cost 0.098%)", "",
          "Train 2024 → validation 2025 → retrospective 2026. Признаки: 21 стандартизованный признак (M5/M15/H1/H4/D1); "
          "volume_imbalance и cvd_slope исключены: в 2024 году volumeBuy/volumeSell нулевые (см. DATA_COVERAGE_REPORT).",
          f"Примечание: {lgb_note}.", "",
          "| Модель | Период | N | IC | Top-decile net EV % | Baseline net EV % |", "|---|---|---|---|---|---|"]
    for _, r in res.iterrows():
        md.append(f"| {r['model']} | {r['period']} | {int(r['n'])} | {r['ic']:.4f} | {r['top_decile_net']:.4f} | "
                  f"{r['baseline_net']:.4f} |")
    md += ["", "Вывод: " + ("NO EDGE FOUND — ни одна модель не даёт устойчиво положительного top-decile net EV вне train."
                            if float(res[res["period"] != "2024 train"]["top_decile_net"].max()) <= 0 else
                            "есть положительный top-decile на validation/retro — требует независимой проверки.")]
    (R / "ML_EDGE_REPORT.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    (R / "ml_edge.json").write_text(json.dumps({"lightgbm": lgb_note, "rows": rows}, ensure_ascii=False, indent=2),
                                    encoding="utf-8")
    print(res.to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
