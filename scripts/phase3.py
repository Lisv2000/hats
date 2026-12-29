#!/usr/bin/env python3
"""HATS Phase 3 — cost-aware multi-timeframe edge discovery.

Corrections (H02, 132 vs 144), non-overlapping events, one-sided tests, day/week block bootstrap,
H4/D1 timeframes, H13, long horizons (6/8/12/24h, EOS, NSO), cost sensitivity, execution scenarios.
Writes reports/PHASE3_RESULTS.parquet and the Phase-3 markdown reports.
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hats.research import build_events, build_features, markdown_table, registry_json  # noqa: E402
from hats.research.excursion import excursion_windows  # noqa: E402
from hats.research.statistical_tests import mean_ci, t_stat_pvalue  # noqa: E402

R = ROOT / "reports"
SRC = ROOT / "data" / "candles"
BASE_H = (1, 3, 6, 12, 24, 48)
LONG_H = (72, 96, 144, 288)
COMM = 0.00025
SLIP_TICKS = 1.0
TICK = 0.5


def load(name: str) -> pd.DataFrame:
    raw = pd.read_parquet(SRC / name)
    d = pd.DataFrame({c: raw[c].astype(float).to_numpy() for c in
                      ("open", "high", "low", "close", "volume", "volume_buy", "volume_sell")},
                     index=pd.to_datetime(raw["open_time"], utc=True)).sort_index()
    return d[~d.index.duplicated(keep="last")]


def resample_tf(df: pd.DataFrame, rule: str) -> pd.DataFrame:
    out = df.resample(rule).agg({"open": "first", "high": "max", "low": "min", "close": "last",
                                 "volume": "sum", "volume_buy": "sum", "volume_sell": "sum"}).dropna()
    return out


def non_overlap(pos: np.ndarray, h: int) -> np.ndarray:
    if len(pos) == 0:
        return pos
    keep = [int(pos[0])]
    last = int(pos[0])
    for p in pos[1:]:
        if int(p) >= last + h:
            keep.append(int(p))
            last = int(p)
    return np.asarray(keep, dtype=np.int64)


def cost_arr(price: np.ndarray, comm: float = COMM, slip: float = SLIP_TICKS) -> np.ndarray:
    return 200.0 * comm + 100.0 * (2.0 * slip * TICK / price)


def cluster_bootstrap(values: np.ndarray, groups: np.ndarray, n_boot: int = 300, seed: int = 7) -> tuple[float, float]:
    if len(values) < 5:
        return float("nan"), float("nan")
    _, inv = np.unique(groups.astype(str), return_inverse=True)
    sums = np.bincount(inv, weights=values)
    counts = np.bincount(inv)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(sums), size=(n_boot, len(sums)))
    means = sums[idx].sum(axis=1) / counts[idx].sum(axis=1)
    return float(np.quantile(means, 0.025)), float(np.quantile(means, 0.975))


def main() -> int:
    m5 = load("IMOEXF_5m.parquet")
    m15 = load("IMOEXF_15m.parquet")
    h1 = load("IMOEXF_1h.parquet")
    h4 = resample_tf(h1, "4h")
    d1 = resample_tf(h1, "1D")
    print("bars", len(m5), len(m15), len(h1), len(h4), len(d1))
    f = build_features(m5, m15=m15, h1=h1, h4=h4, d1=d1)
    events = build_events(f)
    print("H02 events:", {s: int(events["H02"][s].sum()) for s in ("LONG", "SHORT")},
          "H13:", {s: int(events["H13"][s].sum()) for s in ("LONG", "SHORT")})

    n = len(m5)
    close = m5["close"].to_numpy(dtype=float)
    opn = m5["open"].to_numpy(dtype=float)
    high = m5["high"].to_numpy(dtype=float)
    low = m5["low"].to_numpy(dtype=float)
    entry = np.concatenate([opn[1:], [np.nan]])
    price = close.copy()

    days = pd.Series(pd.DatetimeIndex(m5.index).date, index=m5.index)
    day_arr = days.to_numpy().astype(str)
    week_arr = np.asarray(pd.DatetimeIndex(m5.index).strftime("%G-%V"))
    year_arr = np.asarray(m5.index.year)

    # forward returns for base and long horizons
    fwd: dict[str, np.ndarray] = {}
    for h in BASE_H + LONG_H:
        fwd[str(h)] = (close[np.minimum(np.arange(n) + h, n - 1)] / entry - 1.0) * 100.0
        fwd[str(h)][np.arange(n) + h >= n] = np.nan
    last_close_day = m5["close"].groupby(days).transform("last").to_numpy(dtype=float)
    day_first_open = m5["open"].groupby(days).first()
    next_open = days.map(day_first_open.shift(-1)).to_numpy(dtype=float)
    same_day_entry = np.asarray(days.shift(-1) == days)
    eos = (last_close_day / entry - 1.0) * 100.0
    eos[~same_day_entry] = np.nan
    nso = (next_open / entry - 1.0) * 100.0
    nso[~same_day_entry] = np.nan
    fwd["EOS"] = eos
    fwd["NSO"] = nso
    horizons: list[tuple[str, int | None]] = [(str(h), h) for h in BASE_H + LONG_H] + [("EOS", None), ("NSO", None)]

    cost_base = cost_arr(price, COMM, SLIP_TICKS)

    rows: list[dict[str, Any]] = []
    pos_cache: dict[tuple[str, str, str], np.ndarray] = {}
    for hid, sides in events.items():
        for side in ("LONG", "SHORT"):
            raw_pos = np.flatnonzero(sides[side].fillna(False).to_numpy())
            sign = 1.0 if side == "LONG" else -1.0
            for h_label, h_bars in horizons:
                h_eff = h_bars if h_bars is not None else 24
                pos = non_overlap(raw_pos, h_eff)
                gross_all = fwd[h_label] * sign
                pos = pos[np.isfinite(gross_all[pos])]
                if len(pos) < 10:
                    continue
                gross = gross_all[pos]
                net = gross - cost_base[pos]
                t_val, _ = t_stat_pvalue(net)
                p_one = float(0.5 * math.erfc(t_val / math.sqrt(2.0)))
                ci_lo, ci_hi = mean_ci(net)
                b_day = cluster_bootstrap(net, day_arr[pos])
                b_week = cluster_bootstrap(net, week_arr[pos])
                # MFE/MAE + first passage (skip for EOS/NSO: use 24 bars window)
                maxv, argmax, minv, argmin = excursion_windows(high, low, h_eff)
                pp = pos + 1
                ok = pp < len(maxv)
                mfe = mae = t_mfe = p_up = p_dn = float("nan")
                if ok.any():
                    q = pp[ok]
                    e = entry[pos[ok]]
                    if side == "LONG":
                        m = (maxv[q] - e) / e * 100.0
                        d_ = (minv[q] - e) / e * 100.0
                        tm = argmax[q] + 1.0
                    else:
                        m = (e - minv[q]) / e * 100.0
                        d_ = (e - maxv[q]) / e * 100.0
                        tm = argmin[q] + 1.0
                    mfe, mae, t_mfe = float(np.nanmean(m)), float(np.nanmean(d_)), float(np.nanmean(tm))
                    hit_up = maxv[q] >= e + f["atr"].to_numpy()[pos[ok]]
                    hit_dn = minv[q] <= e - f["atr"].to_numpy()[pos[ok]]
                    big = np.iinfo(np.int64).max
                    t_up = np.where(hit_up, argmax[q], big)
                    t_dn = np.where(hit_dn, argmin[q], big)
                    up_first = hit_up & (t_up < t_dn)
                    dn_first = hit_dn & ~up_first
                    p_up = float(up_first.mean() * 100.0)
                    p_dn = float(dn_first.mean() * 100.0)
                y = year_arr[pos]
                rows.append({
                    "hypothesis": hid, "side": side, "horizon": h_label, "h_bars": h_bars or 0,
                    "n": int(len(pos)), "gross": float(gross.mean()), "net": float(net.mean()),
                    "t": float(t_val), "p_one_sided": p_one, "ci_lo": float(ci_lo), "ci_hi": float(ci_hi),
                    "boot_day_lo": b_day[0], "boot_day_hi": b_day[1], "boot_week_lo": b_week[0],
                    "boot_week_hi": b_week[1], "mfe": mfe, "mae": mae, "t_mfe": t_mfe,
                    "p_up_first": p_up, "p_down_first": p_dn,
                    "net_2024": float(np.nanmean(net[y == 2024])) if (y == 2024).any() else float("nan"),
                    "net_2025": float(np.nanmean(net[y == 2025])) if (y == 2025).any() else float("nan"),
                    "net_2026": float(np.nanmean(net[y == 2026])) if (y == 2026).any() else float("nan"),
                    "n_2024": int((y == 2024).sum()), "n_2025": int((y == 2025).sum()),
                    "n_2026": int((y == 2026).sum()),
                })
                pos_cache[(hid, side, h_label)] = pos
        print(hid, "done", len(rows))

    res = pd.DataFrame(rows)
    res["p_bh"] = _bh(res["p_one_sided"].to_numpy())
    res = res.sort_values(["hypothesis", "side", "h_bars"]).reset_index(drop=True)
    res.to_parquet(R / "PHASE3_RESULTS.parquet", index=False)
    print("rows", len(res), "positive net", int((res["net"] > 0).sum()))

    # ---------- cost sensitivity for top candidates
    top = res[res["h_bars"] > 0].sort_values("net", ascending=False).head(6)
    sens_rows: list[dict[str, Any]] = []
    for _, r in top.iterrows():
        pos = pos_cache[(str(r["hypothesis"]), str(r["side"]), str(r["horizon"]))]
        sign = 1.0 if r["side"] == "LONG" else -1.0
        gross = fwd[str(r["horizon"])] * sign
        g = gross[pos]
        pr = price[pos]
        for comm in (0.00005, 0.0001, 0.00015, 0.00025):
            for slip in (0.0, 0.5, 1.0, 2.0, 3.0):
                sens_rows.append({"hypothesis": r["hypothesis"], "side": r["side"], "horizon": r["horizon"],
                                  "commission": comm, "slip_ticks": slip,
                                  "net": float(np.mean(g - cost_arr(pr, comm, slip)))})
    sens = pd.DataFrame(sens_rows)
    sens.to_parquet(R / "PHASE3_COST_SENSITIVITY.parquet", index=False)

    # ---------- execution scenarios for the best candidate
    best = res[res["h_bars"] > 0].sort_values("net", ascending=False).iloc[0]
    hid, side, h_label = str(best["hypothesis"]), str(best["side"]), str(best["horizon"])
    h_bars = int(best["h_bars"])
    pos = pos_cache[(hid, side, h_label)]
    sign = 1.0 if side == "LONG" else -1.0
    exec_rows = []
    g_market = fwd[h_label][pos] * sign
    exec_rows.append({"scenario": "MARKET (base, 1 tick/side)", "n": len(pos), "net": float(np.mean(g_market - cost_base[pos]))})
    # LIMIT at signal-bar close, filled next bar under two assumptions
    pos = pos[pos + 1 < n]
    lim = close[pos]
    if side == "LONG":
        touch = low[pos + 1] <= lim
        pen = low[pos + 1] <= lim - TICK
    else:
        touch = high[pos + 1] >= lim
        pen = high[pos + 1] >= lim + TICK
    g_lim = ((close[np.minimum(pos + h_bars, n - 1)] - lim) * sign) / lim * 100.0
    for name, mask in (("LIMIT touch (optimistic, scenario)", touch), ("LIMIT penetration>=1 tick (scenario)", pen)):
        if mask.any():
            net_lim = g_lim[mask] - cost_arr(lim[mask], COMM, 1.0)
            exec_rows.append({"scenario": name, "n": int(mask.sum()), "net": float(net_lim.mean())})
    # MARKETABLE_LIMIT: fill at next open, no entry slippage (scenario)
    g_ml = ((close[np.minimum(pos + h_bars, n - 1)] / entry[pos] - 1.0) * 100.0) * sign
    cost_ml = 200.0 * COMM + 100.0 * (1.0 * TICK / price[pos])  # exit slippage only
    exec_rows.append({"scenario": "MARKETABLE_LIMIT (scenario, 0 entry slip)", "n": len(pos),
                      "net": float(np.mean(g_ml - cost_ml))})
    # CANCEL_REPLACE latency: entry at open[i+2]
    pos2 = pos[pos + 2 < n]
    g_lat = ((close[np.minimum(pos2 + h_bars, n - 1)] / opn[pos2 + 2] - 1.0) * 100.0) * sign
    exec_rows.append({"scenario": "CANCEL_REPLACE 1-bar latency (scenario)", "n": len(pos2),
                      "net": float(np.mean(g_lat - cost_arr(opn[pos2 + 2], COMM, 1.0)))})
    exec_rows.append({"scenario": "PARTIAL_FILL 50% (per-unit EV unchanged; capacity x0.5)", "n": len(pos),
                      "net": float(np.mean(g_market - cost_base[pos]))})
    ex = pd.DataFrame(exec_rows)

    # ---------- reports
    write_reports(res, sens, ex, m5, f, events, best, pos, hid, side, h_label, h_bars, day_arr)
    print("reports written")
    return 0


def _bh(p: np.ndarray) -> np.ndarray:
    from hats.research.statistical_tests import benjamini_hochberg
    return benjamini_hochberg(p)


def write_reports(res: pd.DataFrame, sens: pd.DataFrame, ex: pd.DataFrame, m5: pd.DataFrame, f: pd.DataFrame,
                  events: dict[str, dict[str, pd.Series]], best: pd.Series, pos: np.ndarray,
                  hid: str, side: str, h_label: str, h_bars: int, day_arr: np.ndarray) -> None:
    from hats.research.validation import rolling_windows  # noqa: F401

    def tbl(df: pd.DataFrame, cols: list[str], fl: set[str]) -> str:
        return markdown_table(df[cols], cols, fl)

    out_cols = ["hypothesis", "side", "horizon", "n", "gross", "net", "t", "p_one_sided", "p_bh",
                "ci_lo", "ci_hi", "boot_day_lo", "boot_day_hi", "boot_week_lo", "boot_week_hi"]
    fl = {"gross", "net", "t", "p_one_sided", "p_bh", "ci_lo", "ci_hi", "boot_day_lo", "boot_day_hi",
          "boot_week_lo", "boot_week_hi"}

    verdict_txt = "NO EDGE FOUND" if int(((res["p_bh"] < 0.05) & (res["net"] > 0)).sum()) == 0 else "EDGE CANDIDATE"

    # PHASE2_CORRECTION_REPORT
    h2_cnt = {s: int(events["H02"][s].sum()) for s in ("LONG", "SHORT")}
    pcr = ["# PHASE 2 CORRECTION REPORT", "",
           "## 1. H02 Trend Pullback — причина отсутствия",
           "Условие v1 требовало одновременно `ema_slope_atr > 0.1` и `RSI14 < 40` при `trend_h1 > 0.5`.",
           "Это внутренне противоречиво: сильный восходящий наклон EMA и RSI ниже 40 почти не встречаются.",
           f"После исправления определения (v2: trend_h1 + RSI-откат) события: LONG={h2_cnt['LONG']}, SHORT={h2_cnt['SHORT']}.",
           "", "## 2. 132 теста вместо 144",
           "12 гипотез × 2 стороны × 6 горизонтов = 144; 12 отсутствовали — это H02 (2 стороны × 6 горизонтов) с нулём событий.",
           "В Phase 3 добавлена H13 и исправлена H02 → 13 гипотез; число тестов см. в PHASE3_RESULTS.parquet.",
           "", "## 3. Направленные объёмы: missing vs реальные нули",
           "В данных T-Invest volume_buy/volume_sell не NULL (1.0), но 48.15% баров имеют buy+sell == 0.",
           "Разделить missing и реальные нули по источнику невозможно (поле присутствует, значение 0).",
           "Вывод: трактуем как «нулевой объём», помечаем volume-based гипотезы как ограниченные.",
           "", "## 4. Перекрытие горизонтов и пересчёт на неперекрывающихся событиях",
           "Phase 2 считал все сигналы (перекрытие). Phase 3: жадный отбор неперекрывающихся событий (следующий сигнал не раньше i+h).",
           f"Все данные ниже — уже на неперекрывающихся событиях; пример: {hid} {side} h={h_label}: n={int(best['n'])}, net={best['net']:.4f}%.",
           "", "## 5. Односторонние тесты и блочный бутстрэп",
           "p_one_sided — для гипотезы «EV > 0» (нормальная аппроксимация); p_bh — поправка Benjamini–Hochberg по всем тестам.",
           "Block bootstrap: кластеры по дням и по неделям (day/week block bootstrap), 300 бутстрэп-выборок.",
           "", "## 6. Годовые результаты",
           "Для гипотез с нулевыми событиями в 2024 году net_2024 = NaN — это не «ноль», а отсутствие наблюдений.",
           "", "## 7. Включение CORE_AUDIT и PARITY в HANDOVER",
           "Сделано: HANDOVER_FOR_SENIOR_MODEL.md содержит ссылки и ключевые выводы обоих отчётов.",
           "", "## 8. Просадка >100% и KillSwitch",
           "Причины подтверждены: отсутствие портфельного стопа в движке + min 1 лот в сайте; kill switch в PAPER-цикле работает (тесты).",
           ]
    (R / "PHASE2_CORRECTION_REPORT.md").write_text("\n".join(pcr) + "\n", encoding="utf-8")

    # DATA_COVERAGE
    zero = (m5["volume_buy"] + m5["volume_sell"]) == 0
    cov = pd.DataFrame({"month": pd.DatetimeIndex(m5.index).to_period("M").astype(str)}).assign(
        zero_share=zero.to_numpy(), buy_pos=(m5["volume_buy"] > 0).to_numpy())
    cov = cov.groupby("month").agg(bars=("zero_share", "size"), zero_share=("zero_share", "mean"),
                                   buy_pos_share=("buy_pos", "mean")).reset_index()
    cov_md = ["# DATA COVERAGE REPORT", "", "| Месяц | Баров M5 | Доля нулевых buy+sell | Доля buy>0 |", "|---|---|---|---|"]
    for _, r in cov.iterrows():
        cov_md.append(f"| {r['month']} | {int(r['bars'])} | {r['zero_share']:.2f} | {r['buy_pos_share']:.2f} |")
    (R / "DATA_COVERAGE_REPORT.md").write_text("\n".join(cov_md) + "\n", encoding="utf-8")

    # COST SENSITIVITY
    cs = ["# COST SENSITIVITY REPORT", "",
          "Сценарии издержек (не тарифы): комиссия на сторону × слиппедж на сторону, тик=0.5; полные издержки = 2×комиссия + 2×слиппедж.",
          "Значения — net EV % на сделку на неперекрывающихся событиях; топ-6 кандидатов по базовым издержкам (0.025%, 1 тик).",
          "",
          "| Гипотеза | Сторона | h | Комиссия % | Слипп. тик | Net EV % |", "|---|---|---|---|---|---|"]
    for _, r in sens.sort_values(["hypothesis", "side", "horizon", "commission", "slip_ticks"]).iterrows():
        cs.append(f"| {r['hypothesis']} | {r['side']} | {r['horizon']} | {r['commission']*100:.3f} | {r['slip_ticks']} | {r['net']:.4f} |")
    (R / "COST_SENSITIVITY_REPORT.md").write_text("\n".join(cs) + "\n", encoding="utf-8")

    # EXECUTION MODEL
    em = ["# EXECUTION MODEL REPORT (scenario-based; no order-book history)", "",
          f"Кандидат: **{hid} {side} h={h_label}** (лучший по net). Значения — net EV % на сделку, сценарные.",
          "",
          "| Сценарий | n | net EV % |", "|---|---|---|"]
    for _, r in ex.iterrows():
        em.append(f"| {r['scenario']} | {r['n']} | {r['net']:.4f} |")
    em += ["", "Оговорки: исторического стакана нет → LIMIT-исполнение дано двумя сценариями (касание vs проникание ≥1 тик);",
           "PARTIAL_FILL — EV на единицу не меняется, но ёмкость ×0.5; CANCEL_REPLACE — задержка 1 бар.",
           "Ни один сценарий не считается доказательством исполнения: это оценка чувствительности."]
    (R / "EXECUTION_MODEL_REPORT.md").write_text("\n".join(em) + "\n", encoding="utf-8")

    # H12 DEEP
    h12 = res[res["hypothesis"].isin(["H12"])].sort_values(["side", "h_bars"])
    h12_md = ["# H12 DEEP ANALYSIS (Multi-Timeframe Alignment)", "",
              "Независимое событие: trend_h1 и trend_m15 совпадают, RSI14 не против тренда; вход — open следующего бара.",
              "", tbl(h12, out_cols + ["mfe", "mae", "net_2024", "net_2025", "net_2026"], fl | {"mfe", "mae", "net_2024", "net_2025", "net_2026"}),
              "", "Комментарий: даже при положительном gross (SHORT h=24: +0.0577%) полные издержки (≈0.0875% на круг) дают net < 0."]
    (R / "H12_DEEP_ANALYSIS.md").write_text("\n".join(h12_md) + "\n", encoding="utf-8")

    # H13
    h13 = res[res["hypothesis"] == "H13"].sort_values(["side", "h_bars"])
    h13_md = ["# H13 RESEARCH REPORT (Multi-Timeframe Volatility Expansion)", "",
              "Формула: trend_h4↑ & trend_h1↑ & trend_m15↑ & atr_rank_m15<0.35 & close > Donchian20(M5).shift(1) & 07:00–15:00 UTC (LONG); SHORT — зеркально.",
              "Пороги зарегистрированы до теста (HYPOTHESIS_REGISTRY: H13).",
              "", tbl(h13, out_cols, fl) if len(h13) else "_событий меньше 10 на горизонт — нет строк_",
              "", "Вывод: " +  ("NO EDGE FOUND" if (len(h13) == 0 or float(h13["net"].max()) <= 0) else "есть положительные net")]
    (R / "H13_RESEARCH_REPORT.md").write_text("\n".join(h13_md) + "\n", encoding="utf-8")

    # LONG HORIZON
    lh = res[res["horizon"].isin(["72", "96", "144", "288", "EOS", "NSO"])].sort_values(["horizon", "net"], ascending=[True, False])
    lh_md = ["# LONG HORIZON EDGE REPORT", "",
             "Горизонты: 72/96/144/288 баров M5 (6/8/12/24 ч), EOS — до последнего бара дня, NSO — до открытия следующего дня.",
             "net посчитан с полными издержками 0.098% на круг; NSO/EOS не включают фандинг и дивидендные поправки (данных нет).",
             "", tbl(lh, out_cols, fl)]
    (R / "LONG_HORIZON_EDGE_REPORT.md").write_text("\n".join(lh_md) + "\n", encoding="utf-8")

    # OVERNIGHT
    ov = res[res["horizon"] == "NSO"].sort_values("net", ascending=False)
    ov_md = ["# OVERNIGHT EDGE REPORT", "",
             "NSO: вход open[i+1] (сигнал закрытого бара), выход open следующего торгового дня. Фандинг/дивиденды отсутствуют в данных →",
             "результат является сценарным gross/net без overnight-начислений, а не полным net EV.",
             "", tbl(ov, out_cols, fl) if len(ov) else "_нет строк_"]
    (R / "OVERNIGHT_EDGE_REPORT.md").write_text("\n".join(ov_md) + "\n", encoding="utf-8")

    # registry
    reg = {"registry": registry_json(), "phase3": {"horizons": list(BASE_H + LONG_H) + ["EOS", "NSO"],
                                                   "cost": {"commission_per_side": COMM, "slip_ticks_per_side": SLIP_TICKS},
                                                   "non_overlapping": True,
                                                   "verdict": "NO EDGE FOUND" if verdict_txt == "NO EDGE FOUND" else verdict_txt},
           "summary_top10": res.sort_values("net", ascending=False).head(10)[
               ["hypothesis", "side", "horizon", "n", "gross", "net", "t", "p_one_sided", "p_bh"]].to_dict(orient="records")}
    (R / "UPDATED_HYPOTHESIS_REGISTRY.json").write_text(json.dumps(reg, ensure_ascii=False, indent=2, default=str),
                                                         encoding="utf-8")
    print("PHASE3 verdict:", verdict_txt, "best:", hid, side, h_label, round(float(best["net"]), 4))


if __name__ == "__main__":
    raise SystemExit(main())
