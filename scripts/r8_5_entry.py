"""HATS R8.5 — три способа первоначального входа (A контроль, B пробой, C откат+возобновление).

Симулятор — копия цикла R8.3 (scripts/r8_3_trailing.py) с добавленной логикой входа:
A: вход по open следующей свечи после сигнала (как в R8.3/R8.4);
B: после сигнала ждём пробоя максимума (LONG) / минимума (SHORT) сигнальной свечи, вход по
   max(open, уровень) + тик; ожидание отменяется при исчезновении сигнала;
C: после сигнала ждём откат >=0.25% от экстремума сигнальной свечи, затем подтверждение
   возобновления (close выше максимума свечи отката для LONG / ниже минимума для SHORT),
   вход по open следующей свечи; ожидание отменяется при исчезновении сигнала.
Сопровождение (безубыток, добор по M15 после +0.25%, трейлинг, ГО-кэп, издержки, гэпы) — R8.3/R8.4.
Holdout не используется, production не меняется.
"""
from __future__ import annotations

import math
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
PV, TICK, RATE, TGT, GO, BUFFER = sim.PV, sim.TICK, sim.RATE, sim.TGT, sim.GO, sim.BUFFER
QTY_HALF, CAPITAL = sim.QTY_HALF, sim.CAPITAL
STOPS = (0.0010, 0.0015, 0.0025, 0.0050)
CFGS = {"choppiness_ema": ("long", ["choppiness", "ema9_50"]),
        "choppiness_ema_s": ("short", ["choppiness", "ema9_50"]),
        "momentum10": ("long", ["momentum10"]), "ema9_50": ("long", ["ema9_50"]),
        "adx_di": ("short", ["adx_di"]), "donchian20": ("short", ["donchian20"])}
MODES = ("A_control", "B_breakout", "C_pullback")


def run5(events, state_arr, side, conf, o, h, lo, c, n, trail, stop_pct, trail_mode, entry_mode):
    d = 1 if side == "long" else -1
    ev = set(events)
    trades, equity = [], [CAPITAL]
    cash = CAPITAL
    qty = 0
    avg = paid = stop = peak = entry = 0.0
    reached = added = False
    entry_i = add_i = reached_i = -1
    add_px = mfe = 0.0
    init_stop = be_px = 0.0
    qty0 = 0
    pend = -1
    stage = 0
    ref = 0.0
    for j in range(1, n):
        if not qty:
            px = None
            if entry_mode == "A_control":
                if j - 1 in ev:
                    px = o[j]
            else:
                if j - 1 in ev and pend < 0 and (entry_mode != "B_breakout" or stage == 0):
                    pend, stage = j - 1, 0
                    ref = (h[j - 1] if d == 1 else lo[j - 1]) if entry_mode == "B_breakout" else 0.0
                if pend >= 0 and not state_arr[j - 1]:
                    pend, stage = -1, 0
                elif pend >= 0:
                    if entry_mode == "B_breakout":
                        lvl = h[pend] if d == 1 else lo[pend]
                        if d * (h[j] - lvl) > 0 if d == 1 else d * (lo[j] - lvl) > 0:
                            px = max(o[j], lvl) if d == 1 else min(o[j], lvl)
                    else:
                        if stage == 0:
                            trig = h[pend] * (1 - TGT) if d == 1 else lo[pend] * (1 + TGT)
                            if (lo[j] <= trig) if d == 1 else (h[j] >= trig):
                                stage, ref = 1, (h[j] if d == 1 else lo[j])
                        elif d * (c[j - 1] - ref) > 0:
                            px = o[j]
            if px is not None:
                entry = sim.rnd(px + d * TICK)
                if np.isfinite(entry) and entry > 0:
                    qty = min(QTY_HALF, max(0, math.floor(cash / (GO * BUFFER))) // 2)
                    if qty:
                        qty0 = qty
                        avg = entry
                        paid = RATE * entry * PV * qty
                        stop = sim.protective_round(entry * (1 - d * stop_pct), side)
                        init_stop = stop
                        reached = added = False
                        entry_i = j
                        add_i = reached_i = -1
                        add_px = mfe = 0.0
                        peak = entry
                        be_px = 0.0
                        pend, stage = -1, 0
        if not qty:
            equity.append(cash)
            continue
        trail_on = (added and j > add_i) if trail_mode == "after_add" else (reached and j > reached_i)
        if trail is not None and trail_on:
            cand = sim.protective_round(peak * (1 - d * trail), side)
            stop = max(stop, cand) if d == 1 else min(stop, cand)
        gap = d * (o[j] - stop) <= 0
        if not gap and reached and not added and j > reached_i and conf[j]:
            cand = sim.rnd(o[j] + d * TICK)
            new_qty = 2 * qty
            new_avg = (avg + cand) / 2
            new_paid = paid + RATE * cand * PV * qty
            new_stop = sim.breakeven(new_avg, new_qty, new_paid, side)
            new_stop = max(stop, new_stop) if d == 1 else min(stop, new_stop)
            available = cash + d * (o[j] - avg) * PV * qty - new_paid
            if (d * (cand - entry) >= entry * TGT and d * (o[j] - new_stop) > 0
                    and new_qty * GO * BUFFER <= available):
                qty, avg, paid, stop = new_qty, new_avg, new_paid, new_stop
                added, add_i, add_px, peak = True, j, cand, cand
        hit = gap or (lo[j] <= stop if d == 1 else h[j] >= stop)
        exit_px, reason = None, ""
        if hit:
            exit_px = sim.rnd((o[j] if gap else stop) - d * TICK)
            reason = "stop_after_add" if added else ("be_before_add" if reached else "stop")
        else:
            fav = h[j] if d == 1 else lo[j]
            if added and add_px > 0:
                mfe = max(mfe, d * (fav - add_px) / add_px * 100)
            if added or (trail_mode == "after_reach" and reached):
                peak = max(peak, fav) if d == 1 else min(peak, fav)
            if not reached and d * (fav - entry) >= entry * TGT:
                reached, reached_i = True, j
                be = sim.breakeven(avg, qty, paid, side)
                stop = max(stop, be) if d == 1 else min(stop, be)
                be_px = stop
            if j == n - 1:
                exit_px = sim.rnd(c[j] - d * TICK)
                reason = "end_of_partition"
        if exit_px is not None:
            fees = paid + RATE * exit_px * PV * qty
            gross = d * (exit_px - avg) * PV * qty
            net = gross - fees
            cash += net
            trades.append({"entry_i": entry_i, "exit_i": j, "reason": reason, "qty": qty, "qty0": qty0,
                           "added": added, "reached": reached, "add_i": add_i, "reached_i": reached_i,
                           "be_px": be_px, "init_stop": init_stop, "entry": entry, "add_px": add_px,
                           "exit_px": exit_px, "net": net, "fees": fees, "gross": gross, "mfe": mfe,
                           "gap": gap, "stop": stop})
            qty = 0
            equity.append(cash)
        else:
            equity.append(cash + d * (c[j] - avg) * PV * qty - paid)
    return trades, np.asarray(equity)


def stats5(trades, equity, n_signals):
    net = np.array([t["net"] for t in trades]) if trades else np.array([0.0])
    peak = np.maximum.accumulate(equity)
    dd = float(((equity - peak) / peak).min() * 100)
    w, ls = net[net > 0], net[net < 0]
    closed = [t for t in trades if t["reason"] != "end_of_partition"]
    stops = [t for t in trades if t["reason"] == "stop"]
    bars = [t["reached_i"] - t["entry_i"] for t in trades if t["reached"] and t["reached_i"] >= 0]
    losses = [(t["entry"] - t["exit_px"]) * (1 if t["entry"] > t["exit_px"] else -1) / t["entry"] * 100
              for t in stops]
    by = {"stop": 0.0, "be_before_add": 0.0, "stop_after_add": 0.0, "end_of_partition": 0.0}
    for t in trades:
        by[t["reason"]] = by.get(t["reason"], 0.0) + t["net"]
    return {"signals": n_signals, "trades": len(trades),
            "entries": len(trades),
            "reached": sum(t["reached"] for t in trades),
            "reached_pct": round(100 * sum(t["reached"] for t in trades) / len(trades), 2) if trades else 0.0,
            "initial_stops": len(stops),
            "avg_initial_loss_pct": round(float(np.mean(losses)), 4) if losses else None,
            "median_bars_to_target": float(np.median(bars)) if bars else None,
            "adds": sum(t["added"] for t in trades),
            "net": round(float(net.sum()), 2),
            "gross": round(float(sum(t["gross"] for t in trades)), 2),
            "fees": round(float(sum(t["fees"] for t in trades)), 2),
            "pf": round(float(w.sum() / -ls.sum()), 3) if len(ls) else None,
            "expectancy": round(float(net.mean()), 2) if trades else None,
            "maxdd_pct": round(dd, 2),
            "pnl_stop_initial": round(by["stop"], 2),
            "pnl_before_add": round(by["be_before_add"], 2),
            "pnl_after_add": round(by["stop_after_add"], 2),
            "pnl_boundary": round(by["end_of_partition"], 2),
            "closed_expectancy": round(sum(t["net"] for t in closed) / len(closed), 2) if closed else None,
            "boundary_exits": len(trades) - len(closed),
            "min_qty": int(min([t["qty0"] for t in trades])) if trades else None}


def main() -> int:
    m5 = r61.load("5m")
    m15 = r61.load("15m")
    bad = {"nan": int(m5[["open", "high", "low", "close"]].isna().any(axis=1).sum()),
           "nonpositive": int((m5[["open", "high", "low", "close"]] <= 0).any(axis=1).sum()),
           "zero_open": int((m5["open"] == 0).sum()),
           "high_lt_low": int((m5["high"] < m5["low"]).sum())}
    print("OHLC quality:", bad)
    sig5 = r61.indicators(m5)
    sig15 = r61.indicators(m15)
    o = m5["open"].to_numpy(float)
    h = m5["high"].to_numpy(float)
    lo = m5["low"].to_numpy(float)
    c = m5["close"].to_numpy(float)
    n = len(m5)
    dates = np.asarray(m5.index.tz_convert("Europe/Moscow").date)
    boundary = int(np.searchsorted(dates, sim.SPLIT))
    confs = {}
    for k in ("kama", "rsi50", "adx_di"):
        for side, arr in (("long", sig15[k][0]), ("short", sig15[k][1])):
            s = arr.astype(float).copy()
            s.index = s.index + pd.Timedelta(minutes=15)
            confs[(k, side)] = (s.reindex(m5.index, method="ffill").fillna(0.0).to_numpy() > 0.5)

    def run_part(cname, side, ck, mode, stop_pct, trail, part):
        st_arr = None
        for p in CFGS[cname][1]:
            a = sig5[p][0 if side == "long" else 1]
            st_arr = a if st_arr is None else (st_arr & a)
        events = [int(x) for x in r61.dedup(st_arr) if x + 1 < n]
        st_arr = np.asarray(st_arr, dtype=bool)
        start, end = (0, boundary) if part == "research" else (boundary, n)
        ev = [x - start for x in events if start <= x < end - 1]
        tr, eq = run5(ev, st_arr[start:end], side, confs[(ck, side)][start:end], o[start:end], h[start:end],
                      lo[start:end], c[start:end], end - start, trail, stop_pct, "after_add", mode)
        s = stats5(tr, eq, len(ev))
        s.update({"m5": cname, "m15": ck, "side": side, "entry_mode": mode, "stop_pct": stop_pct,
                  "trail": "none" if trail is None else trail, "part": part})
        return s

    rows = []
    for mode in MODES:
        for cname, (side, _) in CFGS.items():
            for ck in ("kama", "rsi50", "adx_di"):
                for stop_pct in STOPS:
                    for trail in sim.TRAILS:
                        s = run_part(cname, side, ck, mode, stop_pct, trail, "research")
                        if s["trades"]:
                            rows.append(s)
    r = pd.DataFrame(rows)
    best = r.sort_values("closed_expectancy", ascending=False).groupby(["entry_mode", "m5", "m15"]).head(1)
    vrows = []
    for _, b in best.iterrows():
        trail = None if b["trail"] == "none" else float(b["trail"])
        vrows.append(run_part(b["m5"], b["side"], b["m15"], b["entry_mode"], float(b["stop_pct"]), trail,
                              "validation"))
    v = pd.DataFrame(vrows)
    d = pd.concat([r, v], ignore_index=True)
    cols = ["part", "entry_mode", "m5", "m15", "side", "stop_pct", "trail", "signals", "trades", "reached",
            "reached_pct", "initial_stops", "avg_initial_loss_pct", "median_bars_to_target", "adds", "net",
            "gross", "fees", "pf", "expectancy", "maxdd_pct", "pnl_stop_initial", "pnl_before_add",
            "pnl_after_add", "pnl_boundary", "closed_expectancy", "boundary_exits", "min_qty"]
    d[cols].to_csv(OUT / "R8_5_ENTRY.csv", index=False)

    agg = r.groupby("entry_mode").agg(trades=("trades", "sum"), reached_pct=("reached_pct", "mean"),
                                      net=("net", "sum"), stops=("initial_stops", "sum")).round(2)
    aggv = v.groupby("entry_mode").agg(trades=("trades", "sum"), reached_pct=("reached_pct", "mean"),
                                       net=("net", "sum"), stops=("initial_stops", "sum")).round(2)
    print("RESEARCH agg by mode:\n", agg.to_string())
    print("VALIDATION agg by mode:\n", aggv.to_string())
    print("positive research:", int((r.net > 0).sum()), "of", len(r), "positive validation:",
          int((v.net > 0).sum()), "of", len(v))
    show = ["entry_mode", "m5", "m15", "side", "stop_pct", "trail", "trades", "reached_pct", "net", "pf",
            "expectancy", "maxdd_pct", "pnl_stop_initial", "pnl_before_add", "pnl_after_add"]
    lines = ["# R8.5 — способы первоначального входа (A контроль / B пробой / C откат+возобновление)", "",
             f"Проверка качества OHLC: {bad}. Издержки: комиссия 0.025%/сторона, проскальзывание 1 тик однократно, "
             "гэп — исполнение по open, ГО-кэп 20000×1.25, стоп приоритетен при неоднозначности внутри свечи, "
             "безубыток с издержками, добор по M15 только после +0.25%, трейлинг — как в R8.4 (после добора).", "",
             "## Агрегат по способам входа (research)", "",
             "| Способ | Сделок | Достигли 0.25% (ср. %) | Суммарный Net ₽ | Первоначальных стопов |", "|---|---|---|---|---|"]
    for k, x in agg.iterrows():
        lines.append(f"| {k} | {int(x.trades)} | {x.reached_pct} | {x.net} | {int(x.stops)} |")
    lines += ["", "## Агрегат по способам входа (validation, выбранные параметры)", "",
              "| Способ | Сделок | Достигли 0.25% (ср. %) | Суммарный Net ₽ | Первоначальных стопов |", "|---|---|---|---|---|"]
    for k, x in aggv.iterrows():
        lines.append(f"| {k} | {int(x.trades)} | {x.reached_pct} | {x.net} | {int(x.stops)} |")
    lines += ["", "## Research: лучшая конфигурация на каждый (способ, M5, M15)", "",
              "| Способ | M5 | M15 | Сторона | Стоп | Трейлинг | Сделок | Достигли % | Net ₽ | PF | Exp ₽ | MaxDD % | PnL стопов | PnL до добора | PnL после добора |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for _, x in best.sort_values("net", ascending=False).head(20).iterrows():
        lines.append(f"| {x.entry_mode} | {x.m5} | {x.m15} | {x.side} | {x.stop_pct*100:.2f}% | {x.trail} | {x.trades} | "
                     f"{x.reached_pct} | {x.net} | {x.pf} | {x.expectancy} | {x.maxdd_pct} | {x.pnl_stop_initial} | "
                     f"{x.pnl_before_add} | {x.pnl_after_add} |")
    lines += ["", "## Validation выбранных параметров", "",
              "| Способ | M5 | M15 | Сторона | Стоп | Трейлинг | Сделок | Достигли % | Net ₽ | PF | Exp ₽ | MaxDD % |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for _, x in v.sort_values("net", ascending=False).iterrows():
        lines.append(f"| {x.entry_mode} | {x.m5} | {x.m15} | {x.side} | {x.stop_pct*100:.2f}% | {x.trail} | {x.trades} | "
                     f"{x.reached_pct} | {x.net} | {x.pf} | {x.expectancy} | {x.maxdd_pct} |")
    lines += ["", f"Всего research-строк: {len(r)}, validation: {len(v)}; положительных research "
              f"{int((r.net>0).sum())}, validation {int((v.net>0).sum())}. Полная таблица: reports/R8_5_ENTRY.csv."]
    (OUT / "R8_5_ENTRY.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(best.sort_values("net", ascending=False).head(12)[show].to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
