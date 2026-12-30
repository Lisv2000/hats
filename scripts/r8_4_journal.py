"""HATS R8.4 — журнал сделок лучшей LONG и лучшей SHORT конфигурации (без новых бэктестов).

Выбор конфигурации: лучший research-результат R8.4 по closed_expectancy (reports/R8_4_STOPS.csv).
Симулятор — scripts/r8_3_trailing.py; новых оптимизаций нет.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import r6_1_indicators as r61  # noqa: E402
import r8_3_trailing as sim  # noqa: E402

OUT = ROOT / "reports"
CFGS = {"choppiness_ema": ("long", ["choppiness", "ema9_50"]),
        "choppiness_ema_s": ("short", ["choppiness", "ema9_50"]),
        "momentum10": ("long", ["momentum10"]), "ema9_50": ("long", ["ema9_50"]),
        "adx_di": ("short", ["adx_di"]), "donchian20": ("short", ["donchian20"])}
GROUPS = {"stop": "1_initial_stop_before_025",
          "be_before_add": "2_exit_after_025_before_add",
          "stop_after_add": "3_exit_after_add",
          "end_of_partition": "4_boundary"}


def main() -> int:
    src = pd.read_csv(OUT / "R8_4_STOPS.csv")
    r = src[src.part == "research"]
    picks = r.sort_values(["closed_expectancy", "net"], ascending=False).groupby("side").head(1)
    print(picks[["side", "m5", "m15", "stop_pct", "mode", "trail", "net"]].to_string(index=False))

    m5 = r61.load("5m")
    m15 = r61.load("15m")
    sig5 = r61.indicators(m5)
    sig15 = r61.indicators(m15)
    o = m5["open"].to_numpy(float)
    h = m5["high"].to_numpy(float)
    lo = m5["low"].to_numpy(float)
    c = m5["close"].to_numpy(float)
    n = len(m5)
    ts = m5.index.tz_convert("Europe/Moscow")
    dates = np.asarray(ts.date)
    boundary = int(np.searchsorted(dates, sim.SPLIT))

    rows = []
    for _, p in picks.iterrows():
        side, cname, ck = p["side"], p["m5"], p["m15"]
        st_arr = None
        for name in CFGS[cname][1]:
            arr = sig5[name][0 if side == "long" else 1]
            st_arr = arr if st_arr is None else (st_arr & arr)
        events = [int(x) for x in r61.dedup(st_arr) if x + 1 < n]
        s = sig15[ck][0 if side == "long" else 1].astype(float).copy()
        s.index = s.index + pd.Timedelta(minutes=15)
        conf = (s.reindex(m5.index, method="ffill").fillna(0.0).to_numpy() > 0.5)
        trail = None if str(p["trail"]) == "none" else float(p["trail"])
        for part, start, end in (("research", 0, boundary), ("validation", boundary, n)):
            ev = [x - start for x in events if start <= x < end - 1]
            tr, eq = sim.run(ev, side, conf[start:end], o[start:end], h[start:end],
                             lo[start:end], c[start:end], end - start, dates[start:end],
                             trail, stop_pct=float(p["stop_pct"]), trail_mode=p["mode"])
            for t in tr:
                ei, xi = t["entry_i"] + start, t["exit_i"] + start
                ai = t["add_i"] + start if t["add_i"] >= 0 else -1
                ri = t["reached_i"] + start if t["reached_i"] >= 0 else -1
                mfe_pct = t["mfe"] if t["added"] and t["add_px"] > 0 else np.nan
                rows.append({
                    "part": part, "m5": cname, "m15": ck, "side": side,
                    "stop_pct": float(p["stop_pct"]), "mode": p["mode"], "trail": p["trail"],
                    "entry_time": ts[ei].strftime("%Y-%m-%d %H:%M"),
                    "entry_price": t["entry"], "qty": t["qty0"],
                    "init_stop": t["init_stop"],
                    "reached_time": ts[ri].strftime("%Y-%m-%d %H:%M") if ri >= 0 else "",
                    "be_price": t["be_px"] if t["be_px"] else np.nan,
                    "add_time": ts[ai].strftime("%Y-%m-%d %H:%M") if ai >= 0 else "",
                    "add_price": t["add_px"] if t["added"] else np.nan,
                    "mfe_pct_after_add": round(mfe_pct, 4) if np.isfinite(mfe_pct) else np.nan,
                    "mfe_rub_after_add": round(mfe_pct / 100 * t["add_px"] * sim.PV * t["qty0"], 2)
                    if np.isfinite(mfe_pct) else np.nan,
                    "exit_time": ts[xi].strftime("%Y-%m-%d %H:%M"),
                    "exit_price": t["exit_px"], "exit_reason": t["reason"],
                    "gap": bool(t["gap"]),
                    "gross": round(t["gross"], 2), "fees": round(t["fees"], 2), "net": round(t["net"], 2),
                })
    d = pd.DataFrame(rows)
    d["group"] = d["exit_reason"].map(GROUPS).fillna(d["exit_reason"])
    d.to_csv(OUT / "R8_4_TRADES.csv", index=False)

    g = d.groupby(["side", "part", "group"], as_index=False).agg(trades=("net", "size"), net=("net", "sum"),
                                                               gross=("gross", "sum"), fees=("fees", "sum"))
    print(g.to_string(index=False))
    for (side, part), sub in d.groupby(["side", "part"]):
        total = round(float(sub["net"].sum()), 2)
        by_grp = round(float(sub.groupby("group")["net"].sum().sum()), 2)
        print(side, part, "total", total, "by_groups", by_grp, "diff", round(total - by_grp, 6),
              "trades", len(sub), "adds", int((sub.add_time != "").sum()),
              "reached", int((sub.reached_time != "").sum()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
