#!/usr/bin/env python3
"""HATS 2.0 Phase 2 — Edge Discovery over 12 hypotheses on 3 years of IMOEXF M5.

Produces:
  reports/EDGE_DISCOVERY_RESULTS.parquet, reports/HYPOTHESIS_REGISTRY.json,
  reports/EDGE_DISCOVERY_REPORT.md, reports/MFE_MAE_REPORT.md,
  reports/REGIME_ANALYSIS_REPORT.md, reports/WALK_FORWARD_REPORT.md
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hats.research import (  # noqa: E402
    HORIZONS,
    ResearchCostModel,
    benjamini_hochberg,
    block_bootstrap_ci,
    build_events,
    build_features,
    excursion_windows,
    forward_returns,
    markdown_table,
    mean_ci,
    registry_json,
    t_stat_pvalue,
    verdict,
    volume_field_quality,
)
from hats.research.validation import rolling_windows  # noqa: E402

SIDES = ("LONG", "SHORT")


def load_tf(tf: str) -> pd.DataFrame:
    raw = pd.read_parquet(ROOT / "data" / "candles" / f"IMOEXF_{tf}.parquet")
    df = pd.DataFrame(
        {c: raw[c].astype(float).to_numpy()
         for c in ("open", "high", "low", "close", "volume", "volume_buy", "volume_sell")},
        index=pd.to_datetime(raw["open_time"], utc=True),
    ).sort_index()
    return df[~df.index.duplicated(keep="last")]


def _mean(x: np.ndarray) -> float:
    return float(np.nanmean(x)) if len(x) else float("nan")


def main() -> int:
    m5 = load_tf("5m")
    m15 = load_tf("15m")
    h1 = load_tf("1h")
    print("data:", len(m5), len(m15), len(h1))

    f = build_features(m5, m15=m15, h1=h1)
    events = build_events(f)
    fwd = forward_returns(m5, HORIZONS)
    cost_model = ResearchCostModel()
    rt_cost = cost_model.round_trip_pct_series(m5["close"]).to_numpy(dtype=float)

    high = m5["high"].to_numpy(dtype=float)
    low = m5["low"].to_numpy(dtype=float)
    entry = m5["open"].astype(float).shift(-1).to_numpy(dtype=float)
    atr_arr = f["atr"].to_numpy(dtype=float)
    atr_rank = f["atr_pct_rank"].to_numpy(dtype=float)
    hours = m5.index.hour.to_numpy()
    years = m5.index.year.to_numpy()

    rows: list[dict[str, Any]] = []
    for h in HORIZONS:
        maxv, argmax, minv, argmin = excursion_windows(high, low, h)
        vals_all = fwd[h].to_numpy(dtype=float)
        for hid, sides in events.items():
            for side in SIDES:
                mask = sides[side]
                positions = np.flatnonzero(mask.fillna(False).to_numpy())
                if len(positions) == 0:
                    continue
                sign = 1.0 if side == "LONG" else -1.0
                pos = positions[positions + h < len(m5)]
                gross = vals_all[pos] * sign
                keep = np.isfinite(gross)
                pos, gross = pos[keep], gross[keep]
                if len(pos) < 10:
                    continue
                cost = rt_cost[pos]
                net = gross - cost
                t_val, p_val = t_stat_pvalue(net)
                ci_lo, ci_hi = mean_ci(net)
                b_lo, b_hi = block_bootstrap_ci(net, block=min(12, max(1, h)), n_boot=300, seed=42 + h)
                baseline_side = float(np.nanmean(vals_all * sign))

                # excursion within the same horizon window
                pp = pos + 1
                okp = pp < len(maxv)
                if okp.any():
                    q = pp[okp]
                    e = entry[pos[okp]]
                    if side == "LONG":
                        mfe = (maxv[q] - e) / e * 100.0
                        mae = (minv[q] - e) / e * 100.0
                        t_mfe = argmax[q] + 1.0
                        hit_up = maxv[q] >= e + atr_arr[pos[okp]]
                        hit_dn = minv[q] <= e - atr_arr[pos[okp]]
                        big = np.iinfo(np.int64).max
                        t_up = np.where(hit_up, argmax[q], big)
                        t_dn = np.where(hit_dn, argmin[q], big)
                        up_first = hit_up & (t_up < t_dn)
                        dn_first = hit_dn & ~up_first
                    else:
                        mfe = (e - minv[q]) / e * 100.0
                        mae = (e - maxv[q]) / e * 100.0
                        t_mfe = argmin[q] + 1.0
                        up_first = np.zeros(len(q), dtype=bool)
                        dn_first = np.zeros(len(q), dtype=bool)
                    mfe_m, mae_m, t_mfe_m = _mean(mfe), _mean(mae), _mean(t_mfe)
                    p_up = _mean(up_first.astype(float)) * 100.0
                    p_dn = _mean(dn_first.astype(float)) * 100.0
                else:
                    mfe_m = mae_m = t_mfe_m = p_up = p_dn = float("nan")

                y_arr = years[pos]
                hr = hours[pos]
                rk = atr_rank[pos]
                rows.append({
                    "hypothesis": hid, "side": side, "horizon": h, "n": int(len(net)),
                    "gross": float(gross.mean()), "cost": float(cost.mean()), "net": float(net.mean()),
                    "t": float(t_val), "p": float(p_val), "ci_lo": float(ci_lo), "ci_hi": float(ci_hi),
                    "boot_lo": float(b_lo), "boot_hi": float(b_hi),
                    "baseline_gross": baseline_side, "excess": float(net.mean() - baseline_side + float(cost.mean())),
                    "mfe": mfe_m, "mae": mae_m, "t_mfe": t_mfe_m,
                    "p_up_first": p_up, "p_down_first": p_dn,
                    "net_2024": _mean(net[y_arr == 2024]), "net_2025": _mean(net[y_arr == 2025]),
                    "net_2026": _mean(net[y_arr == 2026]),
                    "n_2024": int((y_arr == 2024).sum()), "n_2025": int((y_arr == 2025).sum()),
                    "n_2026": int((y_arr == 2026).sum()),
                    "net_vol_low": _mean(net[rk < 0.33]), "net_vol_mid": _mean(net[(rk >= 0.33) & (rk <= 0.67)]),
                    "net_vol_high": _mean(net[rk > 0.67]),
                    "net_morning": _mean(net[hr < 10]), "net_midday": _mean(net[(hr >= 10) & (hr < 13)]),
                    "net_afternoon": _mean(net[(hr >= 13) & (hr < 16)]), "net_evening": _mean(net[hr >= 16]),
                })
        print(f"horizon {h} done, rows={len(rows)}")

    results = pd.DataFrame(rows)
    results["p_bh"] = benjamini_hochberg(results["p"].to_numpy())
    results = results.sort_values(["hypothesis", "side", "horizon"]).reset_index(drop=True)

    (ROOT / "reports").mkdir(exist_ok=True)
    results.to_parquet(ROOT / "reports" / "EDGE_DISCOVERY_RESULTS.parquet", index=False)
    reg_payload = {"registry": registry_json(),
                   "cost_model": {"commission_rate": cost_model.commission_rate,
                                  "slippage_ticks": cost_model.slippage_ticks,
                                  "tick_size": cost_model.tick_size,
                                  "spread_ticks": cost_model.spread_ticks},
                   "results_summary": results.groupby(["hypothesis", "side"], as_index=False)
                   .agg(n=("n", "max"), best_net=("net", "max"), best_horizon=("horizon", "max"))[
                       ["hypothesis", "side", "n", "best_net", "best_horizon"]].to_dict(orient="records")}
    (ROOT / "reports" / "HYPOTHESIS_REGISTRY.json").write_text(
        json.dumps(reg_payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    # ---------------- reports
    v = verdict(results, alpha=0.05, min_obs=100)
    print("VERDICT:", v)

    h24 = results[results["horizon"] == 24].sort_values("net", ascending=False)
    h24_disp = h24[["hypothesis", "side", "n", "gross", "net", "t", "p_bh", "ci_lo", "ci_hi",
                    "baseline_gross", "mfe", "mae", "net_2024", "net_2025", "net_2026"]]
    edge = ["# EDGE DISCOVERY REPORT — IMOEXF M5 (2024–2026)", "",
            f"Данные: {len(m5)} баров M5, {m5.index[0]} … {m5.index[-1]}. "
            f"Издержки: комиссия {cost_model.commission_rate*100:.3f}%/сторона + слиппедж "
            f"{cost_model.slippage_ticks} тик/сторона (спред недоступен). Вход — open следующего бара.",
            "", f"**Вердикт: {v}**", "",
            "## Гипотезы, горизонт 24 бара (сортировка по net EV в % на сделку)", "",
            markdown_table(h24_disp, list(h24_disp.columns),
                           {"gross", "net", "t", "p_bh", "ci_lo", "ci_hi", "baseline_gross", "mfe", "mae",
                            "net_2024", "net_2025", "net_2026"}, "{:.4f}"),
            "", "## Все прогоны (лучший горизонт по net на гипотезу/сторону)", ""]

    best_rows = results.sort_values("net", ascending=False).groupby(["hypothesis", "side"], as_index=False).first()
    edge.append(markdown_table(best_rows.sort_values("net", ascending=False),
                               ["hypothesis", "side", "horizon", "n", "gross", "net", "t", "p", "p_bh", "ci_lo", "ci_hi"],
                               {"gross", "net", "t", "p", "p_bh", "ci_lo", "ci_hi"}, "{:.4f}"))
    h24_year = h24[["hypothesis", "side", "n_2024", "net_2024", "n_2025", "net_2025",
                    "n_2026", "net_2026"]].sort_values(["hypothesis", "side"])
    edge += ["", "## Разбивка по годам (net EV %, h=24)", "",
             markdown_table(h24_year, list(h24_year.columns),
                            {"net_2024", "net_2025", "net_2026"}),
             "", "## Множественное тестирование", "",
             f"Всего тестов: {len(results)}; поправка Benjamini–Hochberg (FDR 5%). "
             f"Число значимых (p_bh<0.05 и net>0): {int(((results['p_bh'] < 0.05) & (results['net'] > 0)).sum())}.",
             "", "## Вывод", "",
             ("Устойчивого преимущества не обнаружено (NO EDGE FOUND). "
              "Ни одна гипотеза не даёт положительного net EV с учётом полных издержек и поправки на множественность."
              if v == "NO EDGE FOUND" else v)]
    (ROOT / "reports" / "EDGE_DISCOVERY_REPORT.md").write_text("\n".join(edge) + "\n", encoding="utf-8")

    # MFE/MAE report (h=12, 24)
    mm = results[results["horizon"].isin([3, 12, 24, 48])][
        ["hypothesis", "side", "horizon", "n", "mfe", "mae", "t_mfe", "p_up_first", "p_down_first"]]
    (ROOT / "reports" / "MFE_MAE_REPORT.md").write_text(
        "# MFE / MAE REPORT\n\n"
        "MFE/MAE в % от цены входа за окно горизонта (вход — open следующего бара). "
        "t_mfe — среднее число баров до максимума благоприятного хода. "
        "p_up_first / p_down_first — вероятность первого касания барьера ±1×ATR(сигнала) (только для LONG-стороны "
        "считается направленно; для SHORT колонки не заполнены).\n\n"
        + markdown_table(mm, list(mm.columns), {"mfe", "mae", "t_mfe", "p_up_first", "p_down_first"})
        + "\n", encoding="utf-8")

    # regime report
    reg = results[results["horizon"] == 24][
        ["hypothesis", "side", "net_vol_low", "net_vol_mid", "net_vol_high", "net_morning", "net_midday",
         "net_afternoon", "net_evening"]]
    (ROOT / "reports" / "REGIME_ANALYSIS_REPORT.md").write_text(
        "# REGIME ANALYSIS (h=24, net EV %)\n\n"
        "Волатильность: терцили ATR-перцентиля (low <0.33, mid 0.33–0.67, high >0.67). "
        "Сессии (UTC): morning <10, midday 10–13, afternoon 13–16, evening ≥16.\n\n"
        + markdown_table(reg.sort_values(["hypothesis", "side"]), list(reg.columns),
                         {"net_vol_low", "net_vol_mid", "net_vol_high", "net_morning", "net_midday",
                          "net_afternoon", "net_evening"})
        + "\n", encoding="utf-8")

    # walk-forward selection (6/12-month train -> 1-month test, horizon 24)
    h = 24
    cand_net: dict[tuple[str, str], pd.Series] = {}
    for hid, sides in events.items():
        for side in SIDES:
            positions = np.flatnonzero(sides[side].fillna(False).to_numpy())
            sign = 1.0 if side == "LONG" else -1.0
            pos = positions[positions + h < len(m5)]
            vals = fwd[h].to_numpy(dtype=float)[pos] * sign - rt_cost[pos]
            cand_net[(hid, side)] = pd.Series(vals, index=m5.index[pos])
    wf_lines = ["# WALK-FORWARD REPORT (h=24, net EV % на сделку)", ""]
    monthly_rows: list[dict[str, Any]] = []
    for train_months in (6, 12):
        wf = rolling_windows(m5.index, train_months=train_months, test_months=1)
        month_sel: list[dict[str, Any]] = []
        for ts, te, t0, t1 in wf:
            train_scores = {k: float(s[(s.index >= ts) & (s.index < te)].mean()) for k, s in cand_net.items()}
            # window_positions already excludes exits crossing the window end -> apply via mask on time
            best_key = max(train_scores, key=lambda k: train_scores[k])
            s = cand_net[best_key]
            test = s[(s.index >= t0) & (s.index < t1)]
            # exit-boundary: drop trades whose exit bar crosses t1
            if len(test) > 0:
                last_ok = m5.index[m5.index < t1]
                if len(last_ok) > h:
                    cutoff = last_ok[-h]
                    test = test[test.index < cutoff]
            month_sel.append({"month": str(test.index.max())[:7] if len(test) else str(t0)[:7],
                              "chosen": f"{best_key[0]} {best_key[1]}",
                              "train_net": round(train_scores[best_key], 4),
                              "n_test": int(len(test)), "test_net": round(float(test.mean()), 4) if len(test) else float("nan")})
        ms = pd.DataFrame(month_sel)
        monthly_rows.append({"train_months": train_months, "months": int(len(ms)),
                             "positive_share": round(float((ms["test_net"] > 0).mean() * 100.0), 1) if len(ms) else 0.0,
                             "mean_test_net": round(float(ms["test_net"].mean()), 4) if len(ms) else float("nan"),
                             "sum_test_net": round(float(ms["test_net"].sum()), 4) if len(ms) else float("nan")})
        wf_lines += [f"## Train {train_months} мес → Test 1 мес (h=24)", "",
                     markdown_table(ms, ["month", "chosen", "train_net", "n_test", "test_net"],
                                    {"train_net", "test_net"}, "{:.4f}"), ""]
    wf_summary = pd.DataFrame(monthly_rows)
    (ROOT / "reports" / "WALK_FORWARD_REPORT.md").write_text(
        "\n".join(wf_lines[:2]) + "\n\n" + markdown_table(wf_summary, list(wf_summary.columns),
                                                           {"positive_share", "mean_test_net", "sum_test_net"},
                                                           "{:.4f}")
        + "\n\n" + "\n".join(wf_lines[2:]) + "\n", encoding="utf-8")

    # data quality numbers (appended to a json for the report)
    q = volume_field_quality(m5)
    (ROOT / "reports" / "data_quality.json").write_text(json.dumps({
        "m5": {"bars": int(len(m5)), "from": str(m5.index[0]), "to": str(m5.index[-1])},
        "m15": {"bars": int(len(m15))}, "h1": {"bars": int(len(h1))},
        "volume_quality": q,
        "years": {int(y): int((m5.index.year == y).sum()) for y in sorted(set(m5.index.year))},
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({"verdict": v, "tests": int(len(results)),
                      "positive_net": int((results["net"] > 0).sum()),
                      "sig_after_bh": int(((results["p_bh"] < 0.05) & (results["net"] > 0)).sum()),
                      "wf": monthly_rows}, ensure_ascii=False, indent=1)[:2000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
