"""HATS R8.4 — перебор первоначальных стопов (0.10..0.50%) и двух режимов трейлинга.

Используется существующий симулятор scripts/r8_3_trailing.py (патч: stop_pct, trail_mode).
A: трейлинг после добора (after_add). B: трейлинг сразу после достижения +0.25% (after_reach).
Research — выбор (стоп × режим × трейлинг) для каждой пары M5×M15, validation — проверка выбранных.
Holdout не используется, production не меняется.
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
STOPS = (0.0010, 0.0015, 0.0020, 0.0025, 0.0035, 0.0050)


def reasons_pnl(trades):
    out = {"stop_initial": 0.0, "be_before_add": 0.0, "stop_after_add": 0.0, "end_of_partition": 0.0}
    for t in trades:
        k = t["reason"]
        out[k] = out.get(k, 0.0) + float(t["net"])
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
    cfgs = {"choppiness_ema": ("long", ["choppiness", "ema9_50"]),
            "choppiness_ema_s": ("short", ["choppiness", "ema9_50"]),
            "momentum10": ("long", ["momentum10"]), "ema9_50": ("long", ["ema9_50"]),
            "adx_di": ("short", ["adx_di"]), "donchian20": ("short", ["donchian20"])}
    confs = {}
    for k in ("kama", "rsi50", "adx_di"):
        for side, arr in (("long", sig15[k][0]), ("short", sig15[k][1])):
            s = arr.astype(float).copy()
            s.index = s.index + pd.Timedelta(minutes=15)
            confs[(k, side)] = (s.reindex(m5.index, method="ffill").fillna(0.0).to_numpy() > 0.5)

    def one(part_start, part_end, events, side, conf, stop_pct, mode, trail):
        ev = [x - part_start for x in events if part_start <= x < part_end - 1]
        tr, eq = sim.run(ev, side, conf[part_start:part_end], o[part_start:part_end], h[part_start:part_end],
                         lo[part_start:part_end], c[part_start:part_end], part_end - part_start,
                         dates[part_start:part_end], trail, stop_pct=stop_pct, trail_mode=mode)
        st = sim.stats(tr, eq)
        st.update({"stop_pct": stop_pct, "mode": mode, "trail": "none" if trail is None else trail})
        st["by_reason"] = reasons_pnl(tr)
        return st

    rows = []
    for cname, (side, parts) in cfgs.items():
        state = None
        for p in parts:
            st_ = sig5[p][0 if side == "long" else 1]
            state = st_ if state is None else (state & st_)
        events = [int(x) for x in r61.dedup(state) if x + 1 < n]
        for ck in ("kama", "rsi50", "adx_di"):
            conf = confs[(ck, side)]
            for stop_pct in STOPS:
                for mode in ("after_add", "after_reach"):
                    for trail in sim.TRAILS:
                        st = one(0, boundary, events, side, conf, stop_pct, mode, trail)
                        if st["trades"]:
                            rows.append({"m5": cname, "m15": ck, "side": side, "part": "research", **st})
    r = pd.DataFrame(rows)
    best = r.sort_values("closed_expectancy", ascending=False).groupby(["m5", "m15"]).head(1)
    vrows = []
    for _, b in best.iterrows():
        side, cname, ck = b["side"], b["m5"], b["m15"]
        state = None
        for p in cfgs[cname][1]:
            st_ = sig5[p][0 if side == "long" else 1]
            state = st_ if state is None else (state & st_)
        events = [int(x) for x in r61.dedup(state) if x + 1 < n]
        st = one(boundary, n, events, side, confs[(ck, side)], float(b["stop_pct"]), b["mode"],
                 None if b["trail"] == "none" else float(b["trail"]))
        vrows.append({"m5": cname, "m15": ck, "side": side, "part": "validation",
                      "stop_pct": float(b["stop_pct"]), "mode": b["mode"], "trail": b["trail"], **st})
    v = pd.DataFrame(vrows)
    allr = pd.concat([r, v], ignore_index=True) if len(v) else r
    flat = allr.drop(columns=["by_reason"]).copy()
    for k in ("stop_initial", "be_before_add", "stop_after_add", "end_of_partition"):
        flat[k] = allr["by_reason"].map(lambda d, k=k: round(d.get(k, 0.0), 2))
    flat.to_csv(OUT / "R8_4_STOPS.csv", index=False)

    cols = ["m5", "m15", "side", "stop_pct", "mode", "trail", "trades", "reached", "adds", "net", "fees", "pf",
            "expectancy", "maxdd_pct"]
    lines = ["# R8.4 — первоначальные стопы 0.10..0.50% и два режима трейлинга (A: после добора, B: после +0.25%)", "",
             "Симулятор R8.3 без переписывания (добавлены параметры stop_pct и trail_mode). Комиссия 0.025%/сторона, "
             "проскальзывание 1 тик однократно, ГО-кэп, безубыток с издержками, гэпы по open. "
             "Research — выбор (стоп×режим×трейлинг) для каждого M5×M15; validation — только выбранные.", "",
             "## Research: лучший вариант на каждую пару M5×M15", "",
             "| M5 | M15 | Сторона | Стоп | Режим | Трейлинг | Сделок | Доборов | Net ₽ | Комиссии ₽ | PF | Exp ₽ | MaxDD % | PnL стопов | PnL до добора | PnL после добора |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for _, x in best.sort_values("net", ascending=False).iterrows():
        lines.append(f"| {x.m5} | {x.m15} | {x.side} | {x.stop_pct*100:.2f}% | {x['mode']} | {x.trail} | {x.trades} | "
                     f"{x.adds} | {x.net} | {x.fees} | {x.pf} | {x.expectancy} | {x.maxdd_pct} | "
                     f"{x['by_reason'].get('stop_initial', 0):.0f} | {x['by_reason'].get('be_before_add', 0):.0f} | "
                     f"{x['by_reason'].get('stop_after_add', 0):.0f} |")
    lines += ["", "## Validation выбранных параметров", "",
              "| M5 | M15 | Сторона | Стоп | Режим | Трейлинг | Сделок | Доборов | Net ₽ | PF | Exp ₽ | MaxDD % |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for _, x in v.sort_values("net", ascending=False).iterrows():
        lines.append(f"| {x.m5} | {x.m15} | {x.side} | {x.stop_pct*100:.2f}% | {x['mode']} | {x.trail} | {x.trades} | "
                     f"{x.adds} | {x.net} | {x.pf} | {x.expectancy} | {x.maxdd_pct} |")
    lines += ["", f"Всего research-строк: {len(r)}; validation: {len(v)}; положительных research: {int((r.net>0).sum())}; "
              f"положительных validation: {int((v.net>0).sum()) if len(v) else 0}."]
    (OUT / "R8_4_STOPS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(best.sort_values("net", ascending=False).head(10)[cols].to_string(index=False))
    print("research rows", len(r), "positive", int((r.net > 0).sum()))
    if len(v):
        print(v.sort_values("net", ascending=False)[cols].to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
