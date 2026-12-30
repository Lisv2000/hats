"""HATS R8.3 — 126 конфигураций: 6 M5 x 3 M15 (KAMA, RSI50, ADX+DI) x 7 вариантов трейлинга.

Вход 50% (8 контр.) по open следующей свечи; стоп 0.50%; +0.25% -> безубыток первой половины;
добор 50% по подтверждению завершённой M15 при сохранении +0.25% по фактической цене добора;
после добора — безубыток всей позиции и трейлинг (обновление по экстремуму предыдущей свечи,
активация со следующего бара — без look-ahead). Комиссия 0.025%/сторона, проскальзывание 1 тик
на сторону (однократно), гэпы — исполнение по open, округление цены стопа до тика 0.5.
Holdout не используется. Production не меняется.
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

OUT = ROOT / "reports"
SPLIT = pd.Timestamp("2025-04-01", tz="UTC").date()
PV = 10.0
TICK = 0.5
RATE = 0.00025
STOP = 0.0050
TGT = 0.0025
GO = 20_000.0
BUFFER = 1.25
QTY_HALF = 8
CAPITAL = 400_000.0
TRAILS = (0.0010, 0.0015, 0.0020, 0.0025, 0.0035, 0.0050, None)


def rnd(x: float) -> float:
    return round(x / TICK) * TICK


def protective_round(x: float, side: str) -> float:
    # Round towards protection, never towards a loss.
    return (math.ceil(x / TICK) if side == "long" else math.floor(x / TICK)) * TICK


def breakeven(avg: float, qty: int, paid: float, side: str) -> float:
    """Stop trigger, including already paid fees, exit fee and adverse exit tick."""
    d = 1 if side == "long" else -1
    fill = (avg + d * paid / (PV * qty)) / (1 - d * RATE)
    return protective_round(fill + d * TICK, side)


def run(events, side, conf, o, h, lo, c, n, dates, trail, stop_pct=STOP, trail_mode="after_add"):
    """Independent partition, mark equity every bar; no trading after its boundary."""
    d = 1 if side == "long" else -1
    events = set(events)
    trades = []
    equity = [CAPITAL]
    cash = CAPITAL
    qty = 0
    avg = paid = stop = peak = entry = 0.0
    reached = added = False
    entry_i = add_i = reached_i = -1
    add_px = mfe = 0.0
    init_stop = be_px = 0.0
    qty0 = 0
    for j in range(1, n):
        if not qty and j - 1 in events:
            entry = rnd(o[j] + d * TICK)
            if not np.isfinite(entry) or entry <= 0:
                equity.append(cash)
                continue
            qty = min(QTY_HALF, max(0, math.floor(cash / (GO * BUFFER))) // 2)
            if qty:
                qty0 = qty
                avg = entry
                paid = RATE * entry * PV * qty
                stop = protective_round(entry * (1 - d * stop_pct), side)
                reached = added = False
                entry_i = j
                add_i = reached_i = -1
                add_px = mfe = 0.0
                peak = entry
                init_stop = stop
                be_px = 0.0
        if not qty:
            equity.append(cash)
            continue
        # All existing protection is live at the open, before any add.
        trail_on = (added and j > add_i) if trail_mode == "after_add" else (reached and j > reached_i)
        if trail is not None and trail_on:
            candidate = protective_round(peak * (1 - d * trail), side)
            stop = max(stop, candidate) if d == 1 else min(stop, candidate)
        gap = d * (o[j] - stop) <= 0
        if not gap and reached and not added and j > reached_i and conf[j]:
            candidate = rnd(o[j] + d * TICK)
            new_qty = 2 * qty
            new_avg = (avg + candidate) / 2
            new_paid = paid + RATE * candidate * PV * qty
            new_stop = breakeven(new_avg, new_qty, new_paid, side)
            new_stop = max(stop, new_stop) if d == 1 else min(stop, new_stop)
            available = cash + d * (o[j] - avg) * PV * qty - new_paid
            if (d * (candidate - entry) >= entry * TGT
                    and d * (o[j] - new_stop) > 0
                    and new_qty * GO * BUFFER <= available):
                qty, avg, paid, stop = new_qty, new_avg, new_paid, new_stop
                added, add_i, add_px, peak = True, j, candidate, candidate
        hit = gap or (lo[j] <= stop if d == 1 else h[j] >= stop)
        exit_px = None
        reason = ""
        if hit:
            exit_px = rnd((o[j] if gap else stop) - d * TICK)
            reason = "stop_after_add" if added else ("be_before_add" if reached else "stop")
        else:
            favorable = h[j] if d == 1 else lo[j]
            if added and add_px > 0:
                mfe = max(mfe, d * (favorable - add_px) / add_px * 100)
            if added or (trail_mode == "after_reach" and reached):
                peak = max(peak, favorable) if d == 1 else min(peak, favorable)
            if not reached and d * (favorable - entry) >= entry * TGT:
                reached, reached_i = True, j
                # OHLC cannot resolve the sequence of target and new stop.
                # Activate the new protection next bar, not retroactively.
                be = breakeven(avg, qty, paid, side)
                stop = max(stop, be) if d == 1 else min(stop, be)
                be_px = stop
            if j == n - 1:
                exit_px = rnd(c[j] - d * TICK)
                reason = "end_of_partition"
        if exit_px is not None:
            fees = paid + RATE * exit_px * PV * qty
            gross = d * (exit_px - avg) * PV * qty
            net = gross - fees
            cash += net
            trades.append({"entry_i": entry_i, "exit_i": j, "reason": reason,
                           "qty": qty, "qty0": qty0, "added": added, "reached": reached, "add_i": add_i,
                           "reached_i": reached_i, "be_px": be_px, "init_stop": init_stop,
                           "entry": entry, "add_px": add_px, "exit_px": exit_px,
                           "net": net, "fees": fees, "gross": gross, "mfe": mfe,
                           "gap": gap, "stop": stop})
            qty = 0
            equity.append(cash)
        else:
            # Close mark includes paid commissions, not a hypothetical exit fee.
            equity.append(cash + d * (c[j] - avg) * PV * qty - paid)
    return trades, np.asarray(equity)


def stats(trades, equity):
    net = np.array([t["net"] for t in trades])
    peak = np.maximum.accumulate(equity)
    dd = float(((equity - peak) / peak).min() * 100)
    w, losses = net[net > 0], net[net < 0]
    closed = [t for t in trades if t["reason"] != "end_of_partition"]
    assert math.isclose(float(equity[-1]), CAPITAL + float(net.sum()), abs_tol=1e-6)
    return {"trades": len(trades), "adds": sum(t["added"] for t in trades),
            "reached": sum(t["reached"] for t in trades),
            "net": round(float(net.sum()), 2),
            "gross": round(float(sum(t["gross"] for t in trades)), 2),
            "fees": round(float(sum(t["fees"] for t in trades)), 2),
            "pf": round(float(w.sum() / -losses.sum()), 3) if len(losses) else (float("inf") if len(w) else None),
            "expectancy": round(float(net.mean()), 2) if len(net) else None,
            "maxdd_pct": round(dd, 2),
            "avg_win": round(float(w.mean()), 2) if len(w) else 0.0,
            "avg_loss": round(float(losses.mean()), 2) if len(losses) else 0.0,
            "wins": len(w), "losses": len(losses),
            "boundary_exits": len(trades) - len(closed),
            "closed_net": round(sum(t["net"] for t in closed), 2),
            "closed_expectancy": round(sum(t["net"] for t in closed) / len(closed), 2) if closed else None,
            "be_before_add": sum(t["reason"] == "be_before_add" for t in trades),
            "be_gap_losses": sum(t["reason"] == "be_before_add" and t["gap"] and t["net"] < 0 for t in trades),
            "mfe_after_add": round(float(np.mean([t["mfe"] for t in trades if t["added"]])), 3)
            if any(t["added"] for t in trades) else None}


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
                boundary = int(np.searchsorted(dates, SPLIT))
                for part, start, end in (("research", 0, boundary), ("validation", boundary, n)):
                    ev = [x - start for x in events if start <= x < end - 1]
                    tr, eq = run(ev, side, conf[start:end], o[start:end], h[start:end],
                                 lo[start:end], c[start:end], end - start, dates[start:end], trail)
                    st = stats(tr, eq)
                    rows.append({"m5": cname, "m15": ck, "side": side, "trail": "none" if trail is None else trail,
                                 "part": part, **st})
    d = pd.DataFrame(rows)
    d.to_csv(OUT / "R8_3_TRAILING.csv", index=False)
    r = d[d.part == "research"]
    best = r.sort_values("closed_expectancy", ascending=False).groupby(["m5", "m15"]).head(1)
    v = d[d.part == "validation"].merge(best[["m5", "m15", "trail"]], on=["m5", "m15", "trail"], how="inner")
    lines = ["# R8.3 — 126 конфигураций: 50/50, безубыток, добор по M15, трейлинг после добора", "",
             "Вход 50% по open следующей свечи, стоп 0.50%, +0.25% → безубыток первой половины, "
             "добор 50% по подтверждению завершённой M15 при сохранении +0.25% по фактической цене добора, "
             "после добора — безубыток всей позиции и трейлинг (по экстремуму предыдущей свечи). "
             "Комиссия 0.025%/сторона, проскальзывание 1 тик на сторону однократно, гэпы — по open, тик 0.5.",
             "Каждая часть стартует независимо с 400000 ₽. На границе открытая позиция оценочно закрывается "
             "с издержками; boundary_exits и closed_net/closed_expectancy выделены отдельно. "
             "Отбор по closed_expectancy, MaxDD по закрытиям M5 с переоценкой позиции.", "",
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
