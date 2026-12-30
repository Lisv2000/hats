"""HATS R8.3 — 126 конфигураций: 6 M5 x 3 M15 (KAMA, RSI50, ADX+DI) x 7 вариантов трейлинга.

Вход 50% (8 контр.) по open следующей свечи; стоп 0.50%; +0.25% -> безубыток первой половины;
добор 50% по подтверждению завершённой M15 при сохранении +0.25% по фактической цене добора;
после добора — безубыток всей позиции и трейлинг (обновление по экстремуму предыдущей свечи,
активация со следующего бара — без look-ahead). Комиссия 0.025%/сторона, проскальзывание 1 тик
на сторону (однократно), гэпы — исполнение по open, округление цены стопа до тика 0.5.
Holdout не используется. Production не меняется.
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

OUT = ROOT / "reports"
SPLIT = pd.Timestamp("2025-04-01", tz="UTC").date()
PV = 10.0
TICK = 0.5
RATE = 0.00025
STOP = 0.0050
TGT = 0.0025
QTY_HALF = 8
CAPITAL = 400_000.0
TRAILS = (0.0010, 0.0015, 0.0020, 0.0025, 0.0035, 0.0050, None)


def rnd(x: float) -> float:
    return round(x / TICK) * TICK


def run(events, side, conf, o, h, lo, c, n, dates, trail):
    is_long = side == "long"
    trades = []
    ei, m = 0, len(events)
    i = 1
    while i < n:
        if ei >= m:
            break
        if events[ei] < i - 1:
            ei += 1
            continue
        if events[ei] != i - 1:
            i += 1
            continue
        ei += 1
        entry = rnd(o[i] + (TICK if is_long else -TICK))          # slippage once on entry
        if entry <= 0:
            i += 1
            continue
        qty = QTY_HALF
        avg = entry
        fees = RATE * entry * PV * qty
        stop = rnd(entry * (1 - STOP) if is_long else entry * (1 + STOP))
        be = rnd(entry * (1 + (2 * RATE)) if is_long else entry * (1 - (2 * RATE)))
        reached = added = False
        peak = entry
        entry_i = i
        j = i
        exit_px = None
        reason = ""
        while j < n:
            if j > entry_i:
                cand = peak
                if added and trail is not None:
                    t = cand * (1 - trail) if is_long else cand * (1 + trail)
                    t = rnd(t)
                    stop = max(stop, t) if is_long else min(stop, t)
            gap = (o[j] <= stop) if is_long else (o[j] >= stop)
            hit_stop = gap or ((lo[j] <= stop) if is_long else (h[j] >= stop))
            if hit_stop:                                           # стоп первым (в т.ч. при одновременном максимуме)
                exit_px = rnd((o[j] if gap else stop) - (TICK if is_long else -TICK))
                reason = "be_before_add" if (reached and not added) else ("stop_after_add" if added else "stop")
                break
            if not reached and ((h[j] >= entry * (1 + TGT)) if is_long else (lo[j] <= entry * (1 - TGT))):
                reached = True
                stop = max(stop, be) if is_long else min(stop, be)
            if reached and not added and j >= entry_i:
                px_next = o[min(j + 1, n - 1)]
                keep = (px_next >= entry * (1 + TGT)) if is_long else (px_next <= entry * (1 - TGT))
                if conf[j] and keep:
                    add_px = rnd(px_next + (TICK if is_long else -TICK))
                    avg = (avg * qty + add_px * QTY_HALF) / (qty + QTY_HALF)
                    qty += QTY_HALF
                    fees += RATE * add_px * PV * QTY_HALF
                    be2 = rnd(avg * (1 + 2 * RATE) if is_long else avg * (1 - 2 * RATE))
                    stop = max(stop, be2) if is_long else min(stop, be2)
                    peak = max(peak, add_px) if is_long else min(peak, add_px)
                    added = True
                    j += 1
                    continue
            peak = max(peak, h[j]) if is_long else min(peak, lo[j])
            j += 1
        if exit_px is None:
            exit_px = rnd(c[n - 1])
            reason = "end_of_data"
            j = n - 1
        fees += RATE * exit_px * PV * qty
        gross = (exit_px - avg) * (1 if is_long else -1) * PV * qty
        trades.append({"entry_i": entry_i, "exit_i": j, "reason": reason, "qty": qty, "added": added,
                       "net": gross - fees, "fees": fees, "gross": gross})
        i = j + 1
    return trades


def stats(trades):
    if not trades:
        return None
    net = np.array([t["net"] for t in trades])
    eq = CAPITAL + np.cumsum(net)
    peak = np.maximum.accumulate(np.concatenate([[CAPITAL], eq]))
    dd = float(((np.concatenate([[CAPITAL], eq]) - peak) / peak).min() * 100)
    w, l = net[net > 0], net[net <= 0]
    return {"trades": len(trades), "adds": sum(1 for t in trades if t["added"]), "net": round(float(net.sum()), 2),
            "fees": round(float(sum(t["fees"] for t in trades)), 2),
            "pf": round(float(w.sum() / -l.sum()), 3) if len(l) and w.sum() > 0 else None,
            "expectancy": round(float(net.mean()), 2), "maxdd_pct": round(dd, 2),
            "avg_win": round(float(w.mean()), 2) if len(w) else 0.0,
            "avg_loss": round(float(l.mean()), 2) if len(l) else 0.0}


def main() -> int:
    m5 = r61.load("5m")
    m15 = r61.load("15m")
    sig5 = r61.indicators(m5)
    sig15 = r61.indicators(m15)
    o = m5["open"].to_numpy(float); h = m5["high"].to_numpy(float)
    lo = m5["low"].to_numpy(float); c = m5["close"].to_numpy(float)
    n = len(m5)
    dates = np.asarray(m5.index.tz_convert("Europe/Moscow").date)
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
    rows = []
    for cname, (side, parts) in cfgs.items():
        state = None
        for p in parts:
            st = sig5[p][0 if side == "long" else 1]
            state = st if state is None else (state & st)
        events = [int(x) for x in r61.dedup(state) if x + 1 < n]
        for ck in ("kama", "rsi50", "adx_di"):
            conf = confs[(ck, side)]
            for trail in TRAILS:
                tr = run(events, side, conf, o, h, lo, c, n, dates, trail)
                for part in ("research", "validation"):
                    sel = [t for t in tr if (dates[t["entry_i"]] < SPLIT) == (part == "research")
                           and ((dates[t["entry_i"]] < SPLIT) == (dates[t["exit_i"]] < SPLIT))]
                    st = stats(sel)
                    if st is None:
                        continue
                    rows.append({"m5": cname, "m15": ck, "side": side, "trail": "none" if trail is None else trail,
                                 "part": part, **st})
    d = pd.DataFrame(rows)
    d.to_csv(OUT / "R8_3_TRAILING.csv", index=False)
    r = d[d.part == "research"]
    best = r.sort_values("net", ascending=False).groupby(["m5", "m15"]).head(1)
    v = d[d.part == "validation"].merge(best[["m5", "m15", "trail"]], on=["m5", "m15", "trail"], how="inner")
    lines = ["# R8.3 — 126 конфигураций: 50/50, безубыток, добор по M15, трейлинг после добора", "",
             "Вход 50% по open следующей свечи, стоп 0.50%, +0.25% → безубыток первой половины, "
             "добор 50% по подтверждению завершённой M15 при сохранении +0.25% по фактической цене добора, "
             "после добора — безубыток всей позиции и трейлинг (по экстремуму предыдущей свечи). "
             "Комиссия 0.025%/сторона, проскальзывание 1 тик на сторону однократно, гэпы — по open, тик 0.5.", "",
             "## Research: лучший вариант трейлинга на каждую пару M5×M15", "",
             "| M5 | M15 | Сторона | Трейлинг | Сделок | Доборов | Net ₽ | Комиссии ₽ | PF | Exp ₽ | MaxDD % | Avg win | Avg loss |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for _, x in best.sort_values("net", ascending=False).iterrows():
        lines.append(f"| {x.m5} | {x.m15} | {x.side} | {x.trail} | {x.trades} | {x.adds} | {x.net} | {x.fees} | {x.pf} | "
                     f"{x.expectancy} | {x.maxdd_pct} | {x.avg_win} | {x.avg_loss} |")
    lines += ["", "## Validation: те же параметры, без изменений", "",
              "| M5 | M15 | Сторона | Трейлинг | Сделок | Доборов | Net ₽ | PF | Exp ₽ | MaxDD % |", "|---|---|---|---|---|---|---|---|---|---|"]
    for _, x in v.sort_values("net", ascending=False).iterrows():
        lines.append(f"| {x.m5} | {x.m15} | {x.side} | {x.trail} | {x.trades} | {x.adds} | {x.net} | {x.pf} | {x.expectancy} | {x.maxdd_pct} |")
    lines += ["", f"Всего строк: {len(d)}. Полная таблица: reports/R8_3_TRAILING.csv."]
    (OUT / "R8_3_TRAILING.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(best.sort_values("net", ascending=False).head(12).to_string(index=False))
    print("rows", len(d), "positive research:", int((r.net > 0).sum()), "of", len(r))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
