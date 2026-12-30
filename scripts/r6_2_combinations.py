"""HATS Research Lab R6.2 — комбинации индикаторов (IMOEXF M5/M15, dev до 2026-06-30).

Отличия от R6.1: индивидуальные издержки на каждое исполнение, исключение пересечения
горизонта с границами выборок, все 5 горизонтов, gross/net hit-rate, ДИ ожидания (бутстрэп),
квартальная стабильность, чувствительность к x2 издержкам, разложение по составляющим.
M15-условия берутся только по завершённым свечам (сдвиг индекса на +15 мин, ffill).
Holdout не используется, production-код не меняется.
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

from hats.strategy import WEIGHTS_M5, WEIGHTS_M15, component_signals, score_series  # noqa: E402

OUT = ROOT / "reports"
SPLIT = pd.Timestamp("2025-04-01", tz="UTC")
HORIZONS = (1, 3, 6, 12, 24)
RATE = 0.00025
TICK = 0.5


def m15_to_m5(m15: pd.DataFrame, state: pd.Series) -> pd.Series:
    s = state.astype(float).copy()
    s.index = s.index + pd.Timedelta(minutes=15)
    return s.reindex(m15_index := pd.DatetimeIndex([])) if False else s


def main() -> int:
    m5 = r61.load("5m")
    m15 = r61.load("15m")
    sig5 = r61.indicators(m5)
    sig15_raw = r61.indicators(m15)

    def up(series: pd.Series) -> pd.Series:
        s = series.astype(float).copy()
        s.index = s.index + pd.Timedelta(minutes=15)
        return s.reindex(m5.index, method="ffill").fillna(0.0).astype(bool)

    sig15 = {k: (up(v[0]), up(v[1])) for k, v in sig15_raw.items()}

    # HATS control: original weighted scoring
    cs5 = component_signals(m5)
    l5 = score_series(cs5, WEIGHTS_M5, "LONG")
    s5 = score_series(cs5, WEIGHTS_M5, "SHORT")
    cs15 = component_signals(m15)
    cl15 = score_series(cs15, WEIGHTS_M15, "LONG")
    cs15s = score_series(cs15, WEIGHTS_M15, "SHORT")
    cl15 = cl15.copy(); cl15.index = cl15.index + pd.Timedelta(minutes=15)
    cs15s = cs15s.copy(); cs15s.index = cs15s.index + pd.Timedelta(minutes=15)
    conf_l = cl15.reindex(m5.index, method="ffill")
    conf_s = cs15s.reindex(m5.index, method="ffill")

    def hat_l() -> pd.Series:
        return (l5 >= 65) & (conf_l >= 75)

    def hat_s() -> pd.Series:
        return (s5 >= 65) & (conf_s >= 75)

    combos: dict[str, tuple[pd.Series, pd.Series]] = {
        "A_ema15_vwap5": (sig15["ema9_50"][0] & sig5["vwap"][0], sig15["ema9_50"][1] & sig5["vwap"][1]),
        "B_st15_adx15_don5": (sig15["supertrend"][0] & sig15["adx_di"][0] & sig5["donchian20"][0],
                              sig15["supertrend"][1] & sig15["adx_di"][1] & sig5["donchian20"][1]),
        "C_kama15_rsi5": (sig15["kama"][0] & sig5["rsi50"][0], sig15["kama"][1] & sig5["rsi50"][1]),
        "D_ema15_chop15_don5": (sig15["ema9_50"][0] & sig15["choppiness"][0] & sig5["donchian20"][0],
                                sig15["ema9_50"][1] & sig15["choppiness"][1] & sig5["donchian20"][1]),
        "E_vwap5_bbfade_range": (sig5["vwap"][0] & sig5["bollinger_fade"][0] & (sig5["choppiness"][0] | sig5["choppiness"][1]),
                                 sig5["vwap"][1] & sig5["bollinger_fade"][1] & (sig5["choppiness"][0] | sig5["choppiness"][1])),
        "F_st15_mom5": (sig15["supertrend"][0] & sig5["momentum10"][0], sig15["supertrend"][1] & sig5["momentum10"][1]),
        "G_adx5_macd5_roc5": (sig5["adx_di"][0] & sig5["macd"][0] & sig5["roc12"][0],
                              sig5["adx_di"][1] & sig5["macd"][1] & sig5["roc12"][1]),
        "H_HATS_control": (hat_l(), hat_s()),
    }
    components = {
        "ema9_50_15": sig15["ema9_50"], "vwap_5": sig5["vwap"], "supertrend_15": sig15["supertrend"],
        "adx_di_15": sig15["adx_di"], "donchian20_5": sig5["donchian20"], "kama_15": sig15["kama"],
        "rsi50_5": sig5["rsi50"], "choppiness_15": sig15["choppiness"], "bollinger_fade_5": sig5["bollinger_fade"],
        "choppiness_5": sig5["choppiness"], "momentum10_5": sig5["momentum10"], "macd_5": sig5["macd"],
        "roc12_5": sig5["roc12"], "HATS_score_5": (pd.Series(l5 >= 65, index=m5.index), pd.Series(s5 >= 65, index=m5.index)),
    }
    study_set = {**combos, **components}

    o = m5["open"].to_numpy(float); h = m5["high"].to_numpy(float)
    lo = m5["low"].to_numpy(float); c = m5["close"].to_numpy(float)
    idx = m5.index
    dates = np.asarray(idx.tz_convert("Europe/Moscow").date)
    quarters = pd.PeriodIndex(idx.tz_convert("Europe/Moscow"), freq="Q").astype(str)
    split_pos = int(np.searchsorted(dates.astype("datetime64[D]"), np.datetime64(SPLIT.date())))
    n = len(m5)
    rows = []
    for name, (ls, ss) in study_set.items():
        for side, state in (("long", ls), ("short", ss)):
            ev = r61.dedup(state)
            for hb in HORIZONS:
                ev_h = ev[(ev + hb) < n]
                entry = o[ev_h + 1]
                ret = (c[ev_h + hb] / entry - 1.0) * (1.0 if side == "long" else -1.0)
                fmax = np.array([h[i + 1:i + 1 + hb].max() for i in ev_h]) / entry - 1.0
                fmin = np.array([lo[i + 1:i + 1 + hb].min() for i in ev_h]) / entry - 1.0
                mfe = fmax if side == "long" else -fmin
                mae = fmin if side == "long" else -fmax
                cost = 2 * RATE + 2 * TICK / entry   # per execution
                for part, lo_i, hi_i in (("research", 0, split_pos - hb), ("validation", split_pos, n - hb)):
                    m = (ev_h >= lo_i) & (ev_h < hi_i)
                    if m.sum() < 20:
                        continue
                    r = ret[m]
                    net = r - cost[m]
                    dbl = r - 2 * cost[m]
                    w, ls_ = net[net > 0].sum(), -net[net <= 0].sum()
                    rng = np.random.default_rng(17)
                    bs = np.array([net[rng.integers(0, len(net), len(net))].mean() for _ in range(600)])
                    qq = pd.Series(net).groupby(quarters[ev_h][m]).mean()
                    rows.append({
                        "set": "combo" if name in combos else "component",
                        "strategy": name, "side": side, "horizon_bars": hb, "part": part,
                        "signals": int(m.sum()),
                        "gross_mean_pct": round(float(r.mean() * 100), 4),
                        "net_mean_pct": round(float(net.mean() * 100), 4),
                        "net_double_cost_pct": round(float(dbl.mean() * 100), 4),
                        "pf": round(float(w / ls_), 3) if ls_ > 0 else None,
                        "gross_hit": round(float((r > 0).mean()), 4),
                        "net_hit": round(float((net > 0).mean()), 4),
                        "mfe_pct": round(float(np.nanmean(mfe[m]) * 100), 4),
                        "mae_pct": round(float(np.nanmean(mae[m]) * 100), 4),
                        "ci_low_pct": round(float(np.quantile(bs, 0.025)) * 100, 4),
                        "ci_high_pct": round(float(np.quantile(bs, 0.975)) * 100, 4),
                        "quarters_positive_share": round(float((qq > 0).mean()), 3) if qq.size else None,
                    })
    df = pd.DataFrame(rows)
    df.to_csv(OUT / "R6_2_COMBINATIONS.csv", index=False)

    r12 = df[(df.horizon_bars == 12) & (df.part == "research")].sort_values("net_mean_pct", ascending=False)
    sel = r12[(r12.net_mean_pct > 0) & (r12.ci_low_pct > 0)]
    val = df[(df.horizon_bars == 12) & (df.part == "validation")]
    v = val.merge(sel[["strategy", "side"]], on=["strategy", "side"], how="inner") if len(sel) else pd.DataFrame()

    lines = ["# R6.2 — комбинации индикаторов (IMOEXF M5, решения по завершённым M15)", "",
             "Издержки индивидуальны на каждое исполнение (0.025%/сторона + 2 тика). Горизонт не пересекает "
             "границу частей (research < 2025-04-01 <= validation). Вход — open следующего бара. "
             "Событие = первая свеча нового состояния. ДИ ожидания — бутстрэп (600 ресэмплов). "
             "M15-условия применяются со сдвигом +15 мин (только закрытые свечи).", "",
             f"Строк: {len(df)}; комбинации и компоненты, 2 стороны, 5 горизонтов, 2 части.", "",
             "## Research, горизонт 12 баров (топ-15)", "",
             "| Стратегия | Сторона | Сигналов | gross % | net % | x2 издержки % | PF | gross hit | net hit | ДИ net % | кварталы + |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for _, r in r12.head(15).iterrows():
        lines.append(f"| {r.strategy} | {r.side} | {r.signals} | {r.gross_mean_pct} | {r.net_mean_pct} | "
                     f"{r.net_double_cost_pct} | {r.pf} | {r.gross_hit} | {r.net_hit} | "
                     f"{r.ci_low_pct} … {r.ci_high_pct} | {r.quarters_positive_share} |")
    lines += ["", "## Кандидаты research (net>0 и ДИ>0) и их проверка на validation", ""]
    if len(v):
        lines += ["| Стратегия | Сторона | research net % | validation net % | PF val | net hit val |",
                  "|---|---|---|---|---|---|"]
        for _, r in v.iterrows():
            lines.append(f"| {r.strategy} | {r.side} | {r.net_mean_pct} | {r.net_mean_pct} | {r.pf} | {r.net_hit} |")
    else:
        lines.append("Кандидатов нет: ни одна комбинация/компонент на research не имеет положительного net-ожидания "
                     "с ДИ>0 при горизонте 12 баров.")
    lines += ["", "## Validation, горизонт 12 (топ-10 по net)", "",
              "| Стратегия | Сторона | Сигналов | gross % | net % | PF | net hit | ДИ net % |", "|---|---|---|---|---|---|---|---|"]
    for _, r in val.sort_values("net_mean_pct", ascending=False).head(10).iterrows():
        lines.append(f"| {r.strategy} | {r.side} | {r.signals} | {r.gross_mean_pct} | {r.net_mean_pct} | {r.pf} | "
                     f"{r.net_hit} | {r.ci_low_pct} … {r.ci_high_pct} |")
    (OUT / "R6_2_COMBINATIONS.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(r12.head(12).to_string(index=False))
    print("candidates:", len(sel), "rows:", len(df))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
