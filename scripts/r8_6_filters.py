"""HATS R8.6 — фильтры входа по пробою (B1/B2/B3) с подтверждением закрытием свечи.

B1: пробой экстремума сигнальной свечи M5, подтверждённый закрытием бара; вход — open следующего бара.
B2: то же + направление входа совпадает с EMA9/50 на завершённой M15 (сдвиг +15 мин, ffill).
B3: то же + объём сигнальной свечи > 1.5 × среднего объёма предыдущих 20 завершённых свечей M5.
Ожидание отменяется, если сигнал M5 исчез до пробоя. Сопровождение — R8.3/R8.4 (sim.run, after_add).
Выбор на research, проверка на validation. Holdout не используется, production не меняется.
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
STOPS = (0.0015, 0.0025, 0.0050)
CFGS = {"choppiness_ema": ("long", ["choppiness", "ema9_50"]),
        "choppiness_ema_s": ("short", ["choppiness", "ema9_50"]),
        "momentum10": ("long", ["momentum10"]), "ema9_50": ("long", ["ema9_50"]),
        "adx_di": ("short", ["adx_di"]), "donchian20": ("short", ["donchian20"])}
VARIANTS = ("B1_breakout", "B2_breakout_ema_m15", "B3_breakout_volume_x1.5")


def breakout_events(signals, state, h, lo, c, variant, f_ema, vol_ok, d):
    """Индексы баров-подтверждений пробоя (вход — open следующего бара)."""
    out = []
    n = len(c)
    for s in signals:
        for j in range(s + 1, n):
            if not state[j]:
                break
            lvl = h[s] if d == 1 else lo[s]
            if d * (c[j] - lvl) > 0:
                if variant == "B2_breakout_ema_m15" and not f_ema[j]:
                    continue
                if variant == "B3_breakout_volume_x1.5" and not vol_ok[s]:
                    break
                out.append(j)
                break
    return out


def main() -> int:
    m5 = r61.load("5m")
    m15 = r61.load("15m")
    sig5 = r61.indicators(m5)
    sig15 = r61.indicators(m15)
    o = m5["open"].to_numpy(float)
    h = m5["high"].to_numpy(float)
    lo = m5["low"].to_numpy(float)
    c = m5["close"].to_numpy(float)
    n = len(m5)
    dates = np.asarray(m5.index.tz_convert("Europe/Moscow").date)
    boundary = int(np.searchsorted(dates, sim.SPLIT))
    vol = m5["volume"].to_numpy(float)
    vol_ma = m5["volume"].shift(1).rolling(20).mean().to_numpy(float)
    vol_ok = vol > 1.5 * vol_ma

    def m15_map(arr):
        s = arr.astype(float).copy()
        s.index = s.index + pd.Timedelta(minutes=15)
        return s.reindex(m5.index, method="ffill").fillna(0.0).to_numpy() > 0.5

    ema_m15 = {side: m15_map(sig15["ema9_50"][0 if side == "long" else 1]) for side in ("long", "short")}
    confs = {(k, side): m15_map(sig15[k][0 if side == "long" else 1])
             for k in ("kama", "rsi50", "adx_di") for side in ("long", "short")}
    cache: dict[tuple[str, str, str], tuple[list[int], int]] = {}

    def get_events(cname, side, variant):
        key = (cname, side, variant)
        if key not in cache:
            st_arr = None
            for p in CFGS[cname][1]:
                a = sig5[p][0 if side == "long" else 1]
                st_arr = a if st_arr is None else (st_arr & a)
            sig = [int(x) for x in r61.dedup(st_arr) if x + 1 < n]
            state = np.asarray(st_arr, dtype=bool)
            ev_all = breakout_events(sig, state, h, lo, c, variant, ema_m15[side], vol_ok,
                                     1 if side == "long" else -1)
            cache[key] = (ev_all, len(sig))
        return cache[key]

    def compute(cname, side, ck, variant, stop_pct, trail, part):
        ev_all, n_sig = get_events(cname, side, variant)
        start, end = (0, boundary) if part == "research" else (boundary, n)
        ev = [x - start for x in ev_all if start <= x < end - 1]
        tr, eq = sim.run(ev, side, confs[(ck, side)][start:end], o[start:end], h[start:end], lo[start:end],
                         c[start:end], end - start, dates[start:end], trail, stop_pct=stop_pct,
                         trail_mode="after_add")
        st = sim.stats(tr, eq)
        by = {"stop": 0.0, "be_before_add": 0.0, "stop_after_add": 0.0, "end_of_partition": 0.0}
        for t in tr:
            by[t["reason"]] = by.get(t["reason"], 0.0) + t["net"]
        stops = [t for t in tr if t["reason"] == "stop"]
        avg_loss = float(np.mean([abs(t["net"]) for t in stops])) if stops else None
        return {"m5": cname, "m15": ck, "side": side, "variant": variant, "stop_pct": stop_pct,
                "trail": "none" if trail is None else trail, "part": part,
                "signals": n_sig, "entries": st["trades"], "reached": st["reached"],
                "reached_pct": round(100 * st["reached"] / st["trades"], 2) if st["trades"] else 0.0,
                "initial_stops": len(stops),
                "avg_initial_loss_rub": round(avg_loss, 2) if avg_loss else None,
                "pnl_before_target": round(by["stop"], 2),
                "pnl_after_target": round(by["be_before_add"] + by["stop_after_add"] + by["end_of_partition"], 2),
                "net": st["net"], "fees": st["fees"], "pf": st["pf"], "expectancy": st["expectancy"],
                "maxdd_pct": st["maxdd_pct"], "adds": st["adds"],
                "closed_expectancy": st["closed_expectancy"], "boundary_exits": st["boundary_exits"]}

    rows = []
    for variant in VARIANTS:
        for cname, (side, _) in CFGS.items():
            for ck in ("kama", "rsi50", "adx_di"):
                for stop_pct in STOPS:
                    for trail in sim.TRAILS:
                        x = compute(cname, side, ck, variant, stop_pct, trail, "research")
                        if x["entries"]:
                            rows.append(x)
    r = pd.DataFrame(rows)
    best = r.sort_values("closed_expectancy", ascending=False).groupby(["variant", "m5", "m15"]).head(1)
    vrows = []
    for _, b in best.iterrows():
        trail = None if b["trail"] == "none" else float(b["trail"])
        vrows.append(compute(b["m5"], b["side"], b["m15"], b["variant"], float(b["stop_pct"]), trail,
                             "validation"))
    v = pd.DataFrame(vrows)
    d = pd.concat([r, v], ignore_index=True)
    cols = ["part", "variant", "m5", "m15", "side", "stop_pct", "trail", "signals", "entries", "reached",
            "reached_pct", "initial_stops", "avg_initial_loss_rub", "pnl_before_target", "pnl_after_target",
            "net", "fees", "pf", "expectancy", "maxdd_pct", "adds", "closed_expectancy", "boundary_exits"]
    d[cols].to_csv(OUT / "R8_6_ENTRY_FILTERS.csv", index=False)
    agg = r.groupby("variant").agg(entries=("entries", "sum"), reached_pct=("reached_pct", "mean"),
                                   stops=("initial_stops", "sum"), avg_loss=("avg_initial_loss_rub", "mean"),
                                   net=("net", "sum"), pnl_before=("pnl_before_target", "sum"),
                                   pnl_after=("pnl_after_target", "sum")).round(2)
    aggv = v.groupby("variant").agg(entries=("entries", "sum"), reached_pct=("reached_pct", "mean"),
                                    stops=("initial_stops", "sum"), avg_loss=("avg_initial_loss_rub", "mean"),
                                    net=("net", "sum"), pnl_before=("pnl_before_target", "sum"),
                                    pnl_after=("pnl_after_target", "sum")).round(2)
    print("RESEARCH:\n", agg.to_string())
    print("VALIDATION:\n", aggv.to_string())
    print("positive research:", int((r.net > 0).sum()), "of", len(r), "| validation:",
          int((v.net > 0).sum()), "of", len(v))
    lines = ["# R8.6 — фильтры пробойного входа (B1 / B2 EMA M15 / B3 объём ×1.5)", "",
             "Пробой подтверждается закрытием свечи, вход — open следующего бара (одинаково для B1–B3). "
             "Ожидание отменяется при исчезновении сигнала. Сопровождение и трейлинг — R8.3/R8.4 без изменений, "
             "стопы 0.15/0.25/0.50%.", "",
             "## Research: агрегат по варианту", "",
             "| Вариант | Входов | Достигли 0.25% (ср. %) | Первонач. стопов | Ср. перв. убыток ₽ | PnL до 0.25% | PnL после 0.25% | Net ₽ |",
             "|---|---|---|---|---|---|---|---|"]
    for k, x in agg.iterrows():
        lines.append(f"| {k} | {int(x.entries)} | {x.reached_pct} | {int(x.stops)} | {x.avg_loss} | "
                     f"{x.pnl_before} | {x.pnl_after} | {x.net} |")
    lines += ["", "## Validation: агрегат по варианту (выбранные параметры)", "",
              "| Вариант | Входов | Достигли 0.25% (ср. %) | Первонач. стопов | PnL до 0.25% | PnL после 0.25% | Net ₽ |",
              "|---|---|---|---|---|---|---|"]
    for k, x in aggv.iterrows():
        lines.append(f"| {k} | {int(x.entries)} | {x.reached_pct} | {int(x.stops)} | {x.pnl_before} | "
                     f"{x.pnl_after} | {x.net} |")
    lines += ["", "## Research: лучшая конфигурация на (вариант, M5, M15)", "",
              "| Вариант | M5 | M15 | Сторона | Стоп | Трейлинг | Входов | Достигли % | Стопов | Ср. убыток ₽ | PnL до 0.25% | PnL после | Net ₽ | PF | MaxDD % |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for _, x in best.sort_values("net", ascending=False).head(24).iterrows():
        lines.append(f"| {x['variant']} | {x.m5} | {x.m15} | {x.side} | {x.stop_pct*100:.2f}% | {x.trail} | "
                     f"{x.entries} | {x.reached_pct} | {x.initial_stops} | {x.avg_initial_loss_rub} | "
                     f"{x.pnl_before_target} | {x.pnl_after_target} | {x.net} | {x.pf} | {x.maxdd_pct} |")
    lines += ["", "## Validation выбранных параметров", "",
              "| Вариант | M5 | M15 | Сторона | Стоп | Трейлинг | Входов | Достигли % | Net ₽ | PF | MaxDD % |",
              "|---|---|---|---|---|---|---|---|---|---|---|"]
    for _, x in v.sort_values("net", ascending=False).iterrows():
        lines.append(f"| {x['variant']} | {x.m5} | {x.m15} | {x.side} | {x.stop_pct*100:.2f}% | {x.trail} | "
                     f"{x.entries} | {x.reached_pct} | {x.net} | {x.pf} | {x.maxdd_pct} |")
    lines += ["", f"Всего research-строк: {len(r)}; validation: {len(v)}; положительных research "
              f"{int((r.net>0).sum())}; validation {int((v.net>0).sum())}."]
    (OUT / "R8_6_ENTRY_FILTERS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(best.sort_values("net", ascending=False).head(10)[
        ["variant", "m5", "m15", "side", "stop_pct", "trail", "entries", "reached_pct", "net", "pf"]
    ].to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
