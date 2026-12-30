"""HATS Research R8.1 (fixed) — цель 0.25% раньше первоначального стопа (IMOEXF M5, dev до 2026-06-30).

Исправления: независимый last_exit для каждого варианта стопа; новый вход только после фактического
закрытия предыдущей позиции; исключение наблюдений, пересекающих границу research/validation;
без ограничения окна (до конца данных); гэпы исполняются по open (хуже стопа); издержки на сделку
индивидуальны (0.025%/сторона + 2 тика). При касании цели и стопа в одной свече — стоп первым.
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
TICK = 0.5
RATE = 0.00025
FIXED = (0.0010, 0.0015, 0.0020, 0.0025, 0.0035, 0.0050)
ATRK = (0.5, 1.0, 1.5, 2.0)


def run_config(events: list[int], side: str, kind: str, x: float, o, h, lo, atr, dates, n: int) -> list[dict]:
    """Один проход по барам: одна позиция, вход на open следующего бара после сигнала."""
    out: list[dict] = []
    ei, m = 0, len(events)
    open_pos = False
    entry = tgt = sp = 0.0
    entry_i = 0
    is_long = side == "long"
    for i in range(1, n):
        if open_pos:
            # проверяем выход на баре i (включая бар входа)
            gap_stop = (o[i] <= sp) if is_long else (o[i] >= sp)
            hit_stop = gap_stop or ((lo[i] <= sp) if is_long else (h[i] >= sp))
            hit_tgt = (h[i] >= tgt) if is_long else (lo[i] <= tgt)
            if hit_stop:  # стоп первым (консервативно) и при гэпе — по open
                px = o[i] if gap_stop else sp
                loss = (entry - px) / entry if is_long else (px - entry) / entry
                out.append({"entry_i": entry_i, "exit_i": i, "outcome": "stop", "bars": i - entry_i,
                            "loss": max(loss, 0.0), "entry": entry})
                open_pos = False
            elif hit_tgt:
                out.append({"entry_i": entry_i, "exit_i": i, "outcome": "target", "bars": i - entry_i,
                            "loss": 0.0, "entry": entry})
                open_pos = False
            continue
        # flat: ищем сигнал на баре i-1
        if ei < m and events[ei] < i - 1:
            ei += 1
            continue
        if ei < m and events[ei] == i - 1:
            entry = o[i]
            ei += 1
            if not np.isfinite(entry) or entry <= 0:
                continue
            dist = x if kind == "fix" else x * atr[i - 2 if i >= 2 else 0] / entry
            if not np.isfinite(dist) or dist <= 0:
                continue
            is_long = side == "long"
            tgt = entry * (1 + TARGET) if is_long else entry * (1 - TARGET)
            sp = entry * (1 - dist) if is_long else entry * (1 + dist)
            entry_i, open_pos = i, True
            # проверка на самом баре входа (стоп первым)
            gap_stop = (o[i] <= sp) if is_long else (o[i] >= sp)
            hit_stop = gap_stop or ((lo[i] <= sp) if is_long else (h[i] >= sp))
            hit_tgt = (h[i] >= tgt) if is_long else (lo[i] <= tgt)
            if hit_stop:
                px = o[i] if gap_stop else sp
                loss = (entry - px) / entry if is_long else (px - entry) / entry
                out.append({"entry_i": entry_i, "exit_i": i, "outcome": "stop", "bars": 0,
                            "loss": max(loss, 0.0), "entry": entry})
                open_pos = False
            elif hit_tgt:
                out.append({"entry_i": entry_i, "exit_i": i, "outcome": "target", "bars": 0,
                            "loss": 0.0, "entry": entry})
                open_pos = False
    if open_pos:
        out.append({"entry_i": entry_i, "exit_i": n - 1, "outcome": "unfinished",
                    "bars": n - 1 - entry_i, "loss": 0.0, "entry": entry})
    return out


def main() -> int:
    df = r61.load("5m")
    o = df["open"].to_numpy(float); h = df["high"].to_numpy(float); lo = df["low"].to_numpy(float)
    atr = atr_fn(df["high"], df["low"], df["close"], 14).to_numpy(float)
    dates = np.asarray(df.index.tz_convert("Europe/Moscow").date)
    sigs = r61.indicators(df)
    n = len(df)
    stops = [("fix", x) for x in FIXED] + [("atr", k) for k in ATRK]
    rows = []
    for name, (ls, ss) in sigs.items():
        for side, state in (("long", ls), ("short", ss)):
            ev = [int(i) for i in r61.dedup(state) if i + 1 < n]
            for kind, x in stops:
                trades = run_config(ev, side, kind, x, o, h, lo, atr, dates, n)
                for part, sel in (
                    ("research", [t for t in trades if dates[t["entry_i"]] < SPLIT and dates[t["exit_i"]] < SPLIT]),
                    ("validation", [t for t in trades if dates[t["entry_i"]] >= SPLIT]),
                    ("crossing", [t for t in trades if dates[t["entry_i"]] < SPLIT <= dates[t["exit_i"]]]),
                ):
                    if part == "crossing":
                        continue
                    if not sel:
                        continue
                    nt = sum(1 for t in sel if t["outcome"] == "target")
                    ns = sum(1 for t in sel if t["outcome"] == "stop")
                    nu = sum(1 for t in sel if t["outcome"] == "unfinished")
                    fin = nt + ns
                    bars = [t["bars"] for t in sel if t["outcome"] == "target"]
                    loss = [t["loss"] for t in sel if t["outcome"] == "stop"]
                    avg_loss = float(np.mean(loss)) if loss else 0.0
                    rows.append({"indicator": name, "side": side, "stop_kind": kind, "stop": x, "part": part,
                                 "entries": len(sel), "targets": nt, "target_pct": round(100 * nt / fin, 2) if fin else 0.0,
                                 "stops": ns, "unfinished": nu,
                                 "median_bars_to_target": round(float(np.median(bars)), 1) if bars else None,
                                 "avg_stop_loss_pct": round(100 * avg_loss, 3),
                                 "expectancy_net_pct": round(100 * ((nt / fin) * TARGET - (ns / fin) * avg_loss - (2 * RATE + 2 * TICK / float(np.mean([t["entry"] for t in sel])))) , 3) if fin else None})
    res = pd.DataFrame(rows)
    res.to_csv(OUT / "R8_1_TARGET_EXPECTANCY.csv", index=False)

    def best(dfp: pd.DataFrame) -> pd.DataFrame:
        # отбор по вероятности цели при минимальном среднем убытке: score = target_pct - 2*avg_loss_pct
        d = dfp.copy()
        d["score"] = d["target_pct"] - 2 * d["avg_stop_loss_pct"]
        return d.sort_values("score", ascending=False).groupby("side").head(3)

    r = res[res.part == "research"]
    pick = best(r)
    v = res[res.part == "validation"].merge(pick[["indicator", "side", "stop_kind", "stop"]],
                                            on=["indicator", "side", "stop_kind", "stop"], how="inner")
    lines = ["# R8.1 (fixed) — цель 0.25% раньше первоначального стопа, IMOEXF M5", "",
             "Вход — open следующей свечи; один вариант стопа = независимый счётчик last_exit; новый вход только после "
             "фактического закрытия; наблюдения, пересекающие 2025-04-01, исключены; окно не ограничено; "
             "гэпы исполняются по open; цель+стоп в одной свече — стоп первым; издержки 0.025%×2 + 2 тика на сделку.", "",
             "Отбор кандидатов (research): score = target_pct − 2·avg_stop_loss_pct (компромисс вероятность цели / убыток).", "",
             "## Research: 3 лучших индикатора LONG и 3 SHORT", "",
             "| Сторона | Индикатор | Стоп | Сигналов | Цель % | Стопов | Незаверш. | Медиана баров | Ср. перв. убыток % |",
             "|---|---|---|---|---|---|---|---|---|"]
    for _, x in pick.sort_values(["side", "score"], ascending=[True, False]).iterrows():
        st = f"{x.stop*100:.2f}%" if x.stop_kind == "fix" else f"{x.stop} ATR"
        lines.append(f"| {x.side} | {x.indicator} | {st} | {x.entries} | {x.target_pct} | {x.stops} | {x.unfinished} | "
                     f"{x.median_bars_to_target} | {x.avg_stop_loss_pct} |")
    lines += ["", "## Те же конфигурации на validation", "",
              "| Сторона | Индикатор | Стоп | Сигналов | Цель % | Стопов | Медиана баров | Ср. перв. убыток % |",
              "|---|---|---|---|---|---|---|---|"]
    for _, x in v.sort_values(["side", "indicator"]).iterrows():
        st = f"{x.stop*100:.2f}%" if x.stop_kind == "fix" else f"{x.stop} ATR"
        lines.append(f"| {x.side} | {x.indicator} | {st} | {x.entries} | {x.target_pct} | {x.stops} | "
                     f"{x.median_bars_to_target} | {x.avg_stop_loss_pct} |")
    lines += ["", "Показатель `expectancy_net_pct` в CSV — условный (принудительное закрытие на 0.25%), "
              "оставлен для справки; в стратегии позиция на 0.25% не закрывается.", "",
              f"Всего строк: {len(res)}."]
    (OUT / "R8_1_TARGET_EXPECTANCY.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(pick.sort_values(["side", "score"], ascending=[True, False]).to_string(index=False))
    print(v[["side", "indicator", "stop_kind", "stop", "entries", "target_pct", "avg_stop_loss_pct"]].to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
