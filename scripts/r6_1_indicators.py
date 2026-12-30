"""HATS Research Lab R6.1 — каждый индикатор отдельно на IMOEXF M5/M15 (2023-12-25..2026-06-30).

Независимый research-скрипт: без Risk State Machine, без накопленной блокировки.
Исполнение — по open следующего бара; look-ahead исключён; повторный активный сигнал
не считается новым входом (событие = первая свеча нового сигнального состояния).
Параметры индикаторов НЕ оптимизируются. Holdout не используется.
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hats.indicators import (  # noqa: E402
    adx, atr, bollinger, choppiness, donchian, ema, kama, macd, momentum, roc, rsi, supertrend, vwap,
)

DATA = ROOT / "data" / "candles"
OUT = ROOT / "reports"
HOLDOUT = pd.Timestamp("2026-07-01").date()
HORIZONS = (1, 3, 6, 12, 24)
SPLIT_TS = pd.Timestamp("2025-04-01", tz="UTC")   # research < SPLIT_TS <= validation
COST_RATE = 0.00025
TICK = 0.5


def load(tf: str) -> pd.DataFrame:
    raw = pd.read_parquet(DATA / f"IMOEXF_{tf}.parquet")
    cols = ("open", "high", "low", "close", "volume")
    df = pd.DataFrame({c: raw[c].astype(float).to_numpy() for c in cols},
                      index=pd.DatetimeIndex(pd.to_datetime(raw["open_time"], utc=True))).sort_index()
    df = df[~df.index.duplicated(keep="last")]
    return df[df.index.tz_convert("Europe/Moscow").date < HOLDOUT]


def indicators(df: pd.DataFrame) -> dict[str, tuple[pd.Series, pd.Series]]:
    c, h, l, v = df["close"], df["high"], df["low"], df["volume"]
    session = pd.Series(df.index.tz_convert("Europe/Moscow").date, index=df.index)
    vw = vwap(c, v, session)
    e9, e50 = ema(c, 9), ema(c, 50)
    k = kama(c, 10, 2, 30)
    a = atr(h, l, c, 14)
    adx_v, pdi, mdi = adx(h, l, c, 14)
    r = rsi(c, 14)
    mac, mac_sig, mac_hist = macd(c)
    mb, ub, lb, _bw = bollinger(c, 20, 2.0)
    hh, ll = donchian(h, l, 20)
    _line, st = supertrend(h, l, c, period=10, multiplier=3.0)
    roc_v = roc(c, 12)
    mom = momentum(c, 10)
    chop = choppiness(h, l, c, 14)

    def up(x):
        return x > 0

    out = {
        "vwap": (c > vw, c < vw),
        "ema9_50": (e9 > e50, e9 < e50),
        "kama": (c > k, c < k),
        "adx_di": ((pdi > mdi) & (adx_v > 20), (mdi > pdi) & (adx_v > 20)),
        "rsi30_70": (r < 30, r > 70),
        "rsi50": (r > 50, r < 50),
        "macd": (mac_hist > 0, mac_hist < 0),
        "bollinger_fade": (c < lb, c > ub),
        "donchian20": (c > hh, c < ll),
        "supertrend": (st > 0, st < 0),
        "roc12": (roc_v > 0, roc_v < 0),
        "momentum10": (mom > 0, mom < 0),
        "choppiness": ((chop < 38) & (e9 > e50), (chop < 38) & (e9 < e50)),
    }
    return {k2: (pd.Series(v2[0], index=df.index).fillna(False), pd.Series(v2[1], index=df.index).fillna(False))
            for k2, v2 in out.items()}


def dedup(state: pd.Series) -> np.ndarray:
    """Первая свеча нового сигнального состояния (повторный активный сигнал — не вход)."""
    s = state.astype(bool)
    return np.flatnonzero((s & ~s.shift(1, fill_value=False)).to_numpy())


def study(tf: str) -> list[dict]:
    df = load(tf)
    o = df["open"].to_numpy(float)
    h = df["high"].to_numpy(float)
    l = df["low"].to_numpy(float)
    c = df["close"].to_numpy(float)
    idx = df.index
    dates = np.asarray(idx.tz_convert("Europe/Moscow").date)
    quarters = pd.PeriodIndex(idx.tz_convert("Europe/Moscow"), freq="Q").astype(str)
    sigs = indicators(df)
    n = len(df)
    rows = []
    for name, (ls, ss) in sigs.items():
        for side, state in (("long", ls), ("short", ss)):
            ev = dedup(state)
            ev = ev[(ev + max(HORIZONS)) < n]
            for hb in HORIZONS:
                entry = o[ev + 1]
                exit_ = c[ev + hb]
                ret = (exit_ / entry - 1.0) * (1 if side == "long" else -1.0)
                fmax = np.array([h[i + 1:i + 1 + hb].max() for i in ev]) / entry - 1.0
                fmin = np.array([l[i + 1:i + 1 + hb].min() for i in ev]) / entry - 1.0
                mfe = fmax if side == "long" else -fmin
                mae = fmin if side == "long" else -fmax
                price = float(np.mean(entry))
                cost = 2 * COST_RATE + 2 * TICK / price
                for part, mask in (("research", dates[ev] < SPLIT_TS.date()),
                                   ("validation", dates[ev] >= SPLIT_TS.date())):
                    r = ret[mask]
                    if len(r) < 20:
                        continue
                    net = r - cost
                    w, ls_ = net[net > 0].sum(), -net[net <= 0].sum()
                    qq = pd.Series(net).groupby(quarters[ev][mask]).mean()
                    rows.append({
                        "tf": tf, "indicator": name, "side": side, "horizon_bars": hb, "part": part,
                        "signals": int(mask.sum()),
                        "mean_pct": round(float(r.mean() * 100), 4),
                        "median_pct": round(float(np.median(r) * 100), 4),
                        "hit": round(float((r > 0).mean()), 4),
                        "mfe_pct": round(float(np.nanmean(mfe[mask]) * 100), 4),
                        "mae_pct": round(float(np.nanmean(mae[mask]) * 100), 4),
                        "cost_pct": round(cost * 100, 4),
                        "exp_net_pct": round(float(net.mean() * 100), 4),
                        "pf": round(float(w / ls_), 3) if ls_ > 0 else None,
                        "quarters": int(qq.size),
                        "quarters_positive_share": round(float((qq > 0).mean()), 3) if qq.size else None,
                    })
    return rows


def main() -> int:
    rows = []
    for tf in ("5m", "15m"):
        rows.extend(study(tf))
    df = pd.DataFrame(rows)
    df.to_csv(OUT / "R6_1_INDICATORS.csv", index=False)

    pivot = df[df["horizon_bars"] == 12].pivot_table(
        index=["tf", "indicator", "side"], columns="part", values="exp_net_pct").reset_index()
    keys = ["tf", "indicator", "side"]
    merged = df[df["horizon_bars"] == 12].merge(pivot, on=keys, suffixes=("", "_p"))
    cand = pivot.dropna()
    cand = cand[(cand["research"] > 0) & (cand["validation"] > 0)].sort_values("research", ascending=False)

    lines = ["# R6.1 — каждый индикатор отдельно (IMOEXF M5/M15, 2023-12-25..2026-06-30)", "",
             "Независимый research-скрипт (без Risk State Machine). Вход — open следующего бара, "
             "повторный активный сигнал не считается новым входом (событие = смена состояния). "
             "Издержки: 0.05% комиссия (0.025%×2) + 2 тика. Хронологический сплит: research < 2025-04-01, "
             "validation >= 2025-04-01. Holdout не использован.", "",
             f"Всего строк: {len(df)}; сигналов (горизонт 12 баров) — {int(df[df.horizon_bars==12].signals.sum())}.", "",
             "## Топ-20 по чистому мат.ожиданию (горизонт 12 баров, research)", "",
             "| ТФ | Индикатор | Сторона | Сигналов | mean % | hit | MFE % | MAE % | exp net % | PF | кварталов + |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    top = df[(df.horizon_bars == 12) & (df.part == "research")].sort_values("exp_net_pct", ascending=False).head(20)
    for _, r in top.iterrows():
        lines.append(f"| {r.tf} | {r.indicator} | {r.side} | {r.signals} | {r.mean_pct} | {r.hit} | {r.mfe_pct} | "
                     f"{r.mae_pct} | {r.exp_net_pct} | {r.pf} | {r.quarters_positive_share} |")
    lines += ["", "## Кандидаты: положительное чистое мат.ожидание на обеих частях (12 баров)", ""]
    if len(cand):
        lines += ["| ТФ | Индикатор | Сторона | research exp % | validation exp % |", "|---|---|---|---|---|"]
        for _, r in cand.iterrows():
            lines.append(f"| {r.tf} | {r.indicator} | {r.side} | {r['research']} | {r['validation']} |")
    else:
        lines.append("Кандидатов нет: ни один индикатор/сторона не даёт положительного чистого ожидания "
                     "одновременно на research и validation.")
    lines += ["", "## Полные данные", "", "`reports/R6_1_INDICATORS.csv`: tf, indicator, side, horizon_bars, part, "
              "signals, mean_pct, median_pct, hit, mfe_pct, mae_pct, cost_pct, exp_net_pct, pf, quarters, "
              "quarters_positive_share."]
    (OUT / "R6_1_INDICATORS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(df[(df.horizon_bars == 12) & (df.part == "research")].sort_values("exp_net_pct", ascending=False)
          .head(12).to_string(index=False))
    print("candidates:", len(cand))
    print("rows:", len(df), "signals12:", int(df[df.horizon_bars == 12].signals.sum()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
