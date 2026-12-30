"""HATS Research R8.1 — цель 0.25% раньше первоначального стопа (IMOEXF M5, dev до 2026-06-30).

Вход — open следующей свечи после сигнала; повторные сигналы при открытой позиции игнорируются.
Если цель и стоп внутри одной свечи — консервативно первым считаем СТОП.
Стопы: фиксированные 0.10/0.15/0.20/0.25/0.35/0.50% и ATR: 0.5/1.0/1.5/2.0.
Подбор стопа только на research, проверка на validation. Holdout не используется.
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

from hats.indicators import atr as atr_fn  # noqa: E402

OUT = ROOT / "reports"
SPLIT = pd.Timestamp("2025-04-01", tz="UTC").date()
TARGET = 0.0025
COST = 0.00085          # 0.025% x2 + 2 тика ~0.035% -> ~0.085% на круг
WINDOW = 2880
FIXED = (0.0010, 0.0015, 0.0020, 0.0025, 0.0035, 0.0050)
ATRK = (0.5, 1.0, 1.5, 2.0)


def simulate(ev, side, o, h, lo, atr, vc, stops, n):
    """ev — индексы сигнальных баров; вход на open[ev+1]."""
    rec = {s: {"t": [], "stop": [], "open": [], "loss": []} for s in stops}
    last_exit = -1
    for e0 in ev:
        e = e0 + 1
        if e <= last_exit or e >= n - 1:
            continue
        entry = o[e]
        if not np.isfinite(entry) or entry <= 0:
            continue
        tgt = entry * (1 + TARGET) if side == "long" else entry * (1 - TARGET)
        end = min(n, e + WINDOW)
        seg_h, seg_l = h[e:end], lo[e:end]
        t_hit = np.flatnonzero(seg_h >= tgt) if side == "long" else np.flatnonzero(seg_l <= tgt)
        tb = int(t_hit[0]) if len(t_hit) else None
        for kind, x in stops:
            dist = x if kind == "fix" else x * vc[e - 1] / entry
            if not np.isfinite(dist) or dist <= 0:
                continue
            sp = entry * (1 - dist) if side == "long" else entry * (1 + dist)
            lim = (end - e) if tb is None else tb + 1
            seg = seg_l[:lim] if side == "long" else seg_h[:lim]
            s_hit = np.flatnonzero(seg <= sp) if side == "long" else np.flatnonzero(seg >= sp)
            if len(s_hit):
                rec[(kind, x)]["stop"].append(int(s_hit[0]))
                rec[(kind, x)]["loss"].append(dist)
            elif tb is None:
                rec[(kind, x)]["open"].append(1)
            else:
                rec[(kind, x)]["t"].append(tb)
        if tb is not None:
            last_exit = max(last_exit, e + tb)
    return rec


def main() -> int:
    df = r61.load("5m")
    o = df["open"].to_numpy(float); h = df["high"].to_numpy(float)
    lo = df["low"].to_numpy(float)
    atr = atr_fn(df["high"], df["low"], df["close"], 14).to_numpy(float)
    dates = np.asarray(df.index.tz_convert("Europe/Moscow").date)
    sigs = r61.indicators(df)
    n = len(df)
    stops = [("fix", x) for x in FIXED] + [("atr", k) for k in ATRK]
    rows = []
    for name, (ls, ss) in sigs.items():
        for side, state in (("long", ls), ("short", ss)):
            ev_all = r61.dedup(state)
            for part, mask in (("research", dates[ev_all] < SPLIT), ("validation", dates[ev_all] >= SPLIT)):
                ev = ev_all[mask & (ev_all + 2 < n)]
                if len(ev) < 30:
                    continue
                rec = simulate(ev, side, o, h, lo, atr, atr, stops, n)
                for kind, x in stops:
                    r = rec[(kind, x)]
                    nt, ns, no = len(r["t"]), len(r["stop"]), len(r["open"])
                    tot = nt + ns + no
                    if tot == 0:
                        continue
                    pt, ps = nt / tot, ns / tot
                    avg_loss = float(np.mean(r["loss"])) if r["loss"] else 0.0
                    exp_net = pt * TARGET - ps * avg_loss - COST
                    rows.append({"indicator": name, "side": side, "stop_kind": kind, "stop": x, "part": part,
                                 "entries": tot, "targets": nt, "target_pct": round(100 * pt, 2),
                                 "stops": ns, "unfinished": no,
                                 "mean_bars_to_target": round(float(np.mean(r["t"])), 1) if r["t"] else None,
                                 "median_bars_to_target": round(float(np.median(r["t"])), 1) if r["t"] else None,
                                 "avg_stop_loss_pct": round(100 * avg_loss, 3),
                                 "expectancy_net_pct": round(100 * exp_net, 3)})
    res = pd.DataFrame(rows)
    res.to_csv(OUT / "R8_1_TARGET_EXPECTANCY.csv", index=False)

    # рейтинг: лучшие комбинации индикатор+стоп по expectancy на research, проверка на validation
    rz = res[res.part == "research"]
    best_per_ind = rz.sort_values("expectancy_net_pct", ascending=False).groupby(["side", "indicator"]).head(1)
    lines = ["# R8.1 — цель 0.25% раньше первоначального стопа (IMOEXF M5, 2023-12-25..2026-06-30)", "",
             "Вход — open следующей свечи; повторные сигналы при открытой позиции игнорируются; "
             "при касании цели и стопа в одной свече первым считается СТОП (консервативно). "
             "Издержки 0.085% на круг; незавершённые наблюдения (окно 2880 баров) вынесены отдельно. "
             "Сплит: research < 2025-04-01 <= validation; подбор стопа по research, проверка по validation.", "",
             f"Строк: {len(res)} (13 индикаторов × 2 стороны × 10 стопов × 2 части).", "",
             "## Лучший стоп на каждый индикатор (research, по expectancy net)", "",
             "| Сторона | Индикатор | Стоп | Входов | Цель % | Стопов | Незаверш. | Медиана баров | Ср. убыток % | Exp net % |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for _, r in best_per_ind.sort_values(["side", "expectancy_net_pct"], ascending=[True, False]).iterrows():
        st = f"{r.stop*100:.2f}%" if r.stop_kind == "fix" else f"{r.stop} ATR"
        lines.append(f"| {r.side} | {r.indicator} | {st} | {r.entries} | {r.target_pct} | {r.stops} | {r.unfinished} | "
                     f"{r.median_bars_to_target} | {r.avg_stop_loss_pct} | {r.expectancy_net_pct} |")
    v = res[res.part == "validation"].merge(
        best_per_ind[["indicator", "side", "stop_kind", "stop"]], on=["indicator", "side", "stop_kind", "stop"], how="inner")
    lines += ["", "## Проверка выбранных на research стопов на validation", "",
              "| Сторона | Индикатор | Стоп | Входов | Цель % | Стопов | Exp net % |", "|---|---|---|---|---|---|---|"]
    for _, r in v.sort_values(["side", "expectancy_net_pct"], ascending=[True, False]).iterrows():
        st = f"{r.stop*100:.2f}%" if r.stop_kind == "fix" else f"{r.stop} ATR"
        lines.append(f"| {r.side} | {r.indicator} | {st} | {r.entries} | {r.target_pct} | {r.stops} | {r.expectancy_net_pct} |")
    pos = res[(res.part == "research") & (res.expectancy_net_pct > 0)]
    lines += ["", "## Итог", "",
              f"Положительное net-ожидание на research: {len(pos)} из {len(rz)} строк; "
              f"на validation: {int((res[(res.part=='validation')].expectancy_net_pct > 0).sum())} из "
              f"{int((res.part=='validation').sum())}.",
              "", "Полная таблица: `reports/R8_1_TARGET_EXPECTANCY.csv`."]
    (OUT / "R8_1_TARGET_EXPECTANCY.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(res[(res.part == "research")].nlargest(12, "expectancy_net_pct").to_string(index=False))
    print("positive research:", int((rz.expectancy_net_pct > 0).sum()), "of", len(rz))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
