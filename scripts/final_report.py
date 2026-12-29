from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

R = Path(__file__).resolve().parents[1] / "reports"
res = pd.read_parquet(R / "PHASE3_RESULTS.parquet")
sens = pd.read_parquet(R / "PHASE3_COST_SENSITIVITY.parquet")
ml = pd.read_parquet(R / "ML_EDGE_RESULTS.parquet")
dq = json.loads((R / "data_quality.json").read_text(encoding="utf-8"))
reg = json.loads((R / "UPDATED_HYPOTHESIS_REGISTRY.json").read_text(encoding="utf-8"))

cols = ["hypothesis", "side", "horizon", "n", "gross", "net", "t", "p_one_sided", "p_bh", "ci_lo", "ci_hi",
        "net_2024", "net_2025", "net_2026"]


def md(df: pd.DataFrame, cols_: list[str], fl: set[str]) -> str:
    lines = ["| " + " | ".join(cols_) + " |", "|" + "|".join(["---"] * len(cols_)) + "|"]
    for _, r in df.iterrows():
        cells = []
        for c in cols_:
            v = r[c]
            cells.append(f"{v:.4f}" if c in fl and isinstance(v, (float, int)) else str(v))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


top = res.sort_values("net", ascending=False).head(12)
best_per_hyp = res.sort_values("net", ascending=False).groupby("hypothesis", as_index=False).first()
best_per_hyp = best_per_hyp.sort_values("net", ascending=False)
best = res.sort_values("net", ascending=False).iloc[0]
hid, side, hz = str(best["hypothesis"]), str(best["side"]), str(best["horizon"])
sc = sens[(sens["hypothesis"] == hid) & (sens["side"] == side) & (sens["horizon"] == hz)]
sc_pivot = sc.pivot_table(index="slip_ticks", columns="commission", values="net").reset_index()
comm_cols = [c for c in sc_pivot.columns if c != "slip_ticks"]
sc_pivot.columns = ["slip_ticks"] + [f"{c * 100:.3f}%" for c in comm_cols]

h13 = res[res["hypothesis"] == "H13"].sort_values("net", ascending=False).head(4)
h12 = res[(res["hypothesis"] == "H12")].sort_values("net", ascending=False).head(4)
pos_rows = res[res["net"] > 0].sort_values("net", ascending=False)

doc = f"""# HATS 2.0 — FINAL REPORT FOR SENIOR MODEL (Phase 2 + Phase 3)

Дата: 2026-12-29. Режим: RESEARCH / BACKTEST / PAPER, **LIVE_GATE заблокирован**.
Репозиторий: `C:/Users/Vas/hats_opencode`. Данные: IMOEXF M5 — {dq['m5']['bars']} баров
({dq['m5']['from']} … {dq['m5']['to']}), M15 — {dq['m15']['bars']}, H1 — {dq['h1']['bars']}, H4/D1 — resample из H1.

## 1. Главный вывод

**NO EDGE FOUND.** После полных издержек (комиссия 0.025%/сторона + слиппедж 1 тик/сторона ≈ 0.098% на круг)
ни одна из 13 гипотез (H01–H13) на 12 горизонтах (1/3/6/12/24/48 баров, 6/8/12/24 ч, EOS, NSO) не даёт
статистически значимого положительного net EV: из 312 тестов net > 0 у {int((res['net'] > 0).sum())},
минимальный односторонний p = {res['p_one_sided'].min():.3f}, после поправки Benjamini–Hochberg p_bh = 1.0 у всех.
В Phase 2 (132 теста, 12 гипотез) — та же картина: 0 положительных net EV.

Лучший результат Phase 3: **{hid} {side} h={hz}** net **+{best['net']:.4f}%** за сделку
(n={int(best['n'])}, gross {best['gross']:.4f}%, t={best['t']:.2f}, p_one={best['p_one_sided']:.3f}, p_bh={best['p_bh']:.1f})
— статистически не отличим от нуля; по годам: 2024 {best['net_2024']:.4f}, 2025 {best['net_2025']:.4f}, 2026 {best['net_2026']:.4f}.

## 2. Топ-12 по net EV (неперекрывающиеся события, полные издержки)

{md(top, cols, {'gross', 'net', 't', 'p_one_sided', 'p_bh', 'ci_lo', 'ci_hi', 'net_2024', 'net_2025', 'net_2026'})}

Положительный net EV имеют {len(pos_rows)} из {len(res)} тестов (все p_one ≥ 0.15):

{md(pos_rows, ['hypothesis', 'side', 'horizon', 'n', 'gross', 'net', 't', 'p_one_sided', 'p_bh'],
     {'gross', 'net', 't', 'p_one_sided', 'p_bh'})}

## 3. Лучший результат по каждой гипотезе

{md(best_per_hyp, ['hypothesis', 'side', 'horizon', 'n', 'gross', 'net', 't', 'p_one_sided', 'p_bh'],
     {'gross', 'net', 't', 'p_one_sided', 'p_bh'})}

## 4. H12 и H13 (детально)

H12 (Multi-Timeframe Alignment), топ-4:

{md(h12, cols, {'gross', 'net', 't', 'p_one_sided', 'p_bh', 'ci_lo', 'ci_hi', 'net_2024', 'net_2025', 'net_2026'})}

H13 (Multi-Timeframe Volatility Expansion), топ-4:

{md(h13, cols, {'gross', 'net', 't', 'p_one_sided', 'p_bh', 'ci_lo', 'ci_hi', 'net_2024', 'net_2025', 'net_2026'})}

## 5. Чувствительность к издержкам (лучший кандидат {hid} {side} h={hz}, net EV %)

{md(sc_pivot, list(sc_pivot.columns), set(sc_pivot.columns) - {'slip_ticks'})}

Вывод: при комиссии ≤0.015% и слиппедже ≤1 тик кандидат становится положительным (до +0.14%), но t ≈ 0.9 —
статистически это не преимущество; сценарные тарифы не являются утверждением о доступности.

## 6. Исполнение (сценарная оценка, стакана нет)

См. `EXECUTION_MODEL_REPORT.md`: MARKET/base, LIMIT (касание vs проникание ≥1 тик), MARKETABLE_LIMIT,
PARTIAL_FILL (ёмкость ×0.5), CANCEL_REPLACE (лаг 1 бар). Ни один сценарий не трактуется как гарантия исполнения.

## 7. ML Edge Engine (Ridge / Logistic / Quantile; LightGBM не установлен)

Target: forward net return h=24. Train 2024 → validation 2025 → retrospective 2026.

{md(ml, ['model', 'period', 'n', 'ic', 'top_decile_net', 'baseline_net'], {'ic', 'top_decile_net', 'baseline_net'})}

Вывод: IC деградирует 0.154 → 0.059 → 0.044; top-decile net на validation 0.0000, на 2026 −0.0451 → **NO EDGE FOUND**.
volume_imbalance и cvd_slope исключены из признаков: в 2024 объёмы нулевые (см. ниже).

## 8. Качество данных (критично для интерпретации)

- `volume_buy + volume_sell == 0`: **100% баров 2023–2024**, 60.6% 2025, 0% 2026 → объёмные признаки
  (CVD, imbalance, cvd_slope) доступны только с 2026; гипотезы H04–H07 на 2023–2024 не имеют объёмной информации.
- Пропуски не заполнялись нулями: NaN сохраняется, метрики по таким строкам исключаются.
- Спред и фандинг в источнике отсутствуют (N/A); overnight-результаты — сценарные, не полный net EV.

## 9. P0-аудит ядра (подтверждено)

- Просадка >100% при лимите 10%: (1) бэктест-движок не применял портфельный лимит просадки;
  (2) `_size` форсировал min 1 лот, когда риск-бюджет уже не покрывал контракт → equity ниже нуля.
  Исправлено: `max_drawdown_pct=10%` → halt (25 сделок, −10.08%, halted=True); `_size` без минимума 1 лот.
- Размер позиции (0.25% vs 0.5%) вердикт не меняет: с лимитом оба −10%, без лимита оба ~−100%.
- KillSwitch работает (тесты); `TradingMode` += RESEARCH/PORTFOLIO (не LIVE); lookahead-тесты зелёные.
- Parity: комиссии и point_value совпадают; PAPER по-прежнему входит по close сигнального бара, движок — по open следующего;
  трейлинг и структура позиции (50/50 с добором) отличаются — открытый пункт.
- Открыто: ГО-кэп не передаётся в PAPER-цикл; в движке нет дневных/недельных лимитов.

## 10. Что это значит и что просим у старшей модели

1. Согласна ли модель с тем, что при 0.098% издержек и таком наборе признаков edge нет?
   Есть ли гипотезы, которые мы не проверили (микроструктура, стакан, лаг фьючерс↔индекс, опционные уровни, время до экспирации)?
2. Какие данные нужно добавить в первую очередь (объёмный поток с 2026 уже есть; спред/стакан — нет;
   фандинг/дивиденды — нет), чтобы проверка стала полноценной?
3. Как правильно построить OOS-протокол для 2026+, чтобы не повторить in-sample подгонку?
4. Есть ли смысл в ML-подходе при IC 0.044–0.059, или сначала нужна новая экономическая гипотеза?
5. Приоритет из 3 шагов, если продолжать проект.

## 11. Файлы

Отчёты: PHASE2_CORRECTION_REPORT.md, DATA_COVERAGE_REPORT.md, COST_SENSITIVITY_REPORT.md, EXECUTION_MODEL_REPORT.md,
H12_DEEP_ANALYSIS.md, H13_RESEARCH_REPORT.md, LONG_HORIZON_EDGE_REPORT.md, ML_EDGE_REPORT.md, OVERNIGHT_EDGE_REPORT.md,
CORE_AUDIT_REPORT.md, BACKTEST_PAPER_PARITY_REPORT.md, DATA_QUALITY_REPORT.md, HANDOVER_FOR_SENIOR_MODEL.md.
Данные: PHASE3_RESULTS.parquet, PHASE3_COST_SENSITIVITY.parquet, ML_EDGE_RESULTS.parquet, EDGE_DISCOVERY_RESULTS.parquet,
UPDATED_HYPOTHESIS_REGISTRY.json.
Код: `src/hats/research/` (features, events, forward_returns, excursion, barrier_analysis, hypothesis_registry,
statistical_tests, cost_model, validation, reports, ml/), `scripts/edge_discovery.py`, `scripts/phase3.py`, `scripts/ml_edge.py`.
Проверки: 146 passed; ruff clean; mypy strict clean (94 файла).
"""
(R / "FINAL_REPORT_FOR_SENIOR_MODEL.md").write_text(doc, encoding="utf-8")
print("written", len(doc.splitlines()), "lines")
print("top1", hid, side, hz, round(float(best["net"]), 4), "pos rows", len(pos_rows))
