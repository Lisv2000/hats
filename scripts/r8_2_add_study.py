"""HATS Research R8.2 — 50/50: вход 50% на M5, добор 50% по подтверждению M15 после +0.25%.

M5-конфигурации (стоп 0.50%): LONG choppiness, momentum10, ema9_50; SHORT choppiness, adx_di, donchian20.
M15-подтверждения: 13 индикаторов по отдельности. 6 x 13 = 78 конфигураций.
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

OUT = ROOT / "reports"
SPLIT = pd.Timestamp("2025-04-01", tz="UTC").date()
TARGET = 0.0025
STOP = 0.0050
RATE = 0.00025
TICK = 0.5
GO = 20000.0
BUF = 1.25
CAP = 400_000.0 / (GO * BUF)     # 16 контрактов
HALF = int(CAP // 2)             # 8


def m15_state_to_m5(m15: pd.DataFrame, state: pd.Series, m5_index: pd.DatetimeIndex) -> np.ndarray:
    s = state.astype(float).copy()
    s.index = s.index + pd.Timedelta(minutes=15)
    return s.reindex(m5_index, method="ffill").fillna(0.0).to_numpy() > 0.5


def simulate(events, side, m15_conf, o, h, lo, c, n):
    """Одна позиция; 50% на входе, добор 50% после +0.25% и подтверждения M15."""
    res = []
    is_long = side == "long"
    ei = 0
    m = len(events)
    i = 1
    while i < n:
        if ei >= m:
            break
        if events[ei] < i - 1:
            ei += 1
            continue
        if events[ei] > i - 1:
            i += 1
            continue
        # вход на open[i]
        entry = o[i]
        entry_i = i
        ei += 1
        if not np.isfinite(entry) or entry <= 0:
            i += 1
            continue
        stop = entry * (1 - STOP) if is_long else entry * (1 + STOP)
        tgt = entry * (1 + TARGET) if is_long else entry * (1 - TARGET)
        reached = False
        reached_i = None
        added = False
        avg = entry
        mfe_after = 0.0
        post = {0.25: False, 0.50: False, 1.00: False}
        wait = None
        outcome = "open"
        j = i
        while j < n:
            gap = (o[j] <= stop) if is_long else (o[j] >= stop)
            hit_stop = gap or ((lo[j] <= stop) if is_long else (h[j] >= stop))
            hit_tgt = (h[j] >= tgt) if is_long else (lo[j] <= tgt)
            if hit_stop and not (reached and not added and abs(stop - entry * (1 + (2 * RATE + 2 * TICK / entry)) if is_long else stop - entry * (1 - (2 * RATE + 2 * TICK / entry))) < 1e-9 and j == reached_i):
                outcome = "stop" if not reached else ("be_before_add" if not added else "stop_after_add")
                if hit_stop and j > i:
                    outcome = "be_exit" if reached and not added else outcome
                break
            if not reached and hit_tgt:
                reached = True
                reached_i = j
                be = entry * (1 + (2 * RATE + 2 * TICK / entry)) if is_long else entry * (1 - (2 * RATE + 2 * TICK / entry))
                stop = max(stop, be) if is_long else min(stop, be)
            if reached and not added and j > reached_i:
                if m15_conf[j] and ((c[j] >= tgt) if is_long else (c[j] <= tgt)) and HALF * 2 <= CAP:
                    added = True
                    avg = (entry + o[min(j + 1, n - 1)]) / 2.0
                    be2 = avg * (1 + (2 * RATE + 2 * TICK / avg)) if is_long else avg * (1 - (2 * RATE + 2 * TICK / avg))
                    stop = max(stop, be2) if is_long else min(stop, be2)
                    wait = j - reached_i
                    j += 1
                    break
            j += 1
        # после добора: MFE и доли дополнительных движений до защитного стопа
        if added and outcome == "open":
            k = j
            add_px = avg
            base = add_px
            worst = base
            while k < n:
                gap = (o[k] <= stop) if is_long else (o[k] >= stop)
                hit_stop = gap or ((lo[k] <= stop) if is_long else (h[k] >= stop))
                fav = ((h[k] / base - 1) if is_long else (1 - lo[k] / base)) * 100
                if np.isfinite(fav):
                    mfe_after = max(mfe_after, float(fav))
                    for lvl in (0.25, 0.50, 1.00):
                        if fav >= lvl:
                            post[lvl] = True
                if hit_stop:
                    outcome = "stop_after_add"
                    break
                k += 1
            i = k
        else:
            i = max(j, i + 1)
        res.append({"entry_i": entry_i, "exit_i": j, "outcome": outcome, "reached": reached, "added": added,
                    "mfe_after_add": round(mfe_after, 3), "post_025": post[0.25], "post_050": post[0.50],
                    "post_100": post[1.00], "wait": wait})
    return res


def main() -> int:
    m5 = r61.load("5m")
    m15 = r61.load("15m")
    sig5 = r61.indicators(m5)
    sig15 = r61.indicators(m15)
    o5 = m5["open"].to_numpy(float); h5 = m5["high"].to_numpy(float); lo5 = m5["low"].to_numpy(float)
    c5 = m5["close"].to_numpy(float)
    n = len(m5)
    dates = np.asarray(m5.index.tz_convert("Europe/Moscow").date)
    cfgs = {"choppiness_ema_long": ("long", ["choppiness", "ema9_50"]), "momentum10_long": ("long", ["momentum10"]),
            "ema9_50_long": ("long", ["ema9_50"]), "choppiness_ema_short": ("short", ["choppiness", "ema9_50"]),
            "adx_di_short": ("short", ["adx_di"]), "donchian20_short": ("short", ["donchian20"])}
    rows = []
    for cname, (side, parts) in cfgs.items():
        state = None
        for p in parts:
            s = sig5[p][0 if side == "long" else 1]
            state = s if state is None else (state & s)
        events = [int(i) for i in r61.dedup(state) if i + 1 < n]
        for ind15, (l15, s15) in sig15.items():
            conf = m15_state_to_m5(m15, l15 if side == "long" else s15, m5.index)
            trades = simulate(events, side, conf, o5, h5, lo5, c5, n)
            for part in ("research", "validation"):
                sel = [t for t in trades
                       if (dates[t["entry_i"]] < SPLIT) == (part == "research")
                       and ((dates[t["entry_i"]] < SPLIT) == (dates[t["exit_i"]] < SPLIT))]
                if not sel:
                    continue
                rows.append({"part": part, "m5": cname, "m15": ind15, "side": side, "entries": len(sel),
                         "reached": sum(1 for t in sel if t["reached"]),
                         "be_before_add": sum(1 for t in sel if t["outcome"] == "be_exit"),
                         "adds": sum(1 for t in sel if t["added"]),
                         "add_pct": round(100 * sum(1 for t in sel if t["added"]) / max(1, sum(1 for t in sel if t["reached"])), 1),
                         "mean_wait_bars": round(float(np.mean([t["wait"] for t in sel if t["added"]] or [0])), 2),
                         "mfe_after_add": round(float(np.mean([t["mfe_after_add"] for t in sel if t["added"]] or [0])), 3),
                         "post_025": round(float(np.mean([t["post_025"] for t in sel if t["added"]] or [0])) * 100, 1),
                         "post_050": round(float(np.mean([t["post_050"] for t in sel if t["added"]] or [0])) * 100, 1),
                         "post_100": round(float(np.mean([t["post_100"] for t in sel if t["added"]] or [0])) * 100, 1)})
    out = pd.DataFrame(rows)
    out.to_csv(OUT / "R8_2_ADD_STUDY.csv", index=False)
    print(out.head(12).to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
