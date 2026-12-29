from __future__ import annotations

import hashlib
import json
import math
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
R = ROOT / "reports"


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def git_commit() -> str:
    try:
        return subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True,
                              timeout=10).stdout.strip() or "n/a"
    except Exception:  # noqa: BLE001
        return "n/a"


commit = git_commit()
cq = json.loads((R / "cross_market.json").read_text(encoding="utf-8"))
acq = json.loads((R / "data_acquisition.json").read_text(encoding="utf-8")) if (R / "data_acquisition.json").exists() else {}
res = pd.read_parquet(R / "CROSS_MARKET_RESULTS.parquet") if (R / "CROSS_MARKET_RESULTS.parquet").exists() else pd.DataFrame()
ph4 = pd.read_parquet(R / "PHASE4_RESULTS.parquet")

# H10/H11 excess significance (excess = net - directional baseline; same sd as net)
hh = ph4[ph4["hypothesis"].isin(["H10", "H11"])].copy()
hh["t_excess"] = (hh["net"] - hh["baseline_net_dir"]) * hh["t"] / hh["net"]
hh["p_excess_one"] = 0.5 * np.vectorize(math.erfc)(hh["t_excess"].to_numpy() / math.sqrt(2.0))
hh.to_parquet(R / "H10_H11_EXCESS_CONTROL.parquet", index=False)

hashes = {p.name: sha(p) for p in sorted((ROOT / "data" / "candles").glob("*.parquet"))}

# ---------- DATA ACQUISITION REPORT
rows = []
for r in acq.get("results", []):
    if "timeframes" in r:
        for tf, v in r["timeframes"].items():
            rows.append({"symbol": r.get("symbol"), "figi": r.get("figi"), "tf": tf, "rows": v.get("rows"),
                         "first": v.get("first"), "last": v.get("last"), "error": v.get("error")})
    else:
        rows.append({"symbol": r.get("symbol"), "status": r.get("status")})
acq_md = ["# DATA ACQUISITION REPORT (Phase 5)", "", f"Время: {datetime.now(UTC).isoformat()}", "",
          "| Символ | FIGI | TF | Строк | Первая | Последняя | Ошибка |", "|---|---|---|---|---|---|---|"]
for x in rows:
    acq_md.append(f"| {x.get('symbol')} | {x.get('figi','')} | {x.get('tf','')} | {x.get('rows','')} | "
                  f"{x.get('first','')} | {x.get('last','')} | {x.get('error','') or x.get('status','')} |")
(R / "DATA_ACQUISITION_REPORT.md").write_text("\n".join(acq_md) + "\n", encoding="utf-8")

# ---------- DATA SOURCE REGISTRY V2
src = {
    "version": "2.0", "date": "2026-12-29",
    "sources": [
        {"id": "IMOEXF_candles", "status": "AVAILABLE", "rows_m5": 145387, "from": "2023-12-25", "to": "2026-12-29"},
        {"id": "IMOEX_index_candles", "status": "AVAILABLE", "figi": "BBG00KDWPPW2",
         "rows_m5": 87985, "rows_m15": 29953, "rows_h1": 7921, "from": "2024-02-13", "to": "2026-12-29"},
        {"id": "MIX", "status": "NOT_FETCHED_OR_NOT_FOUND"},
        {"id": "IMOEXDIV", "status": "NOT_FETCHED_OR_NOT_FOUND"},
        {"id": "SBER/GAZP/LKOH", "status": "SEE_DATA_ACQUISITION_REPORT"},
        {"id": "Si/CNY/BR/RTS", "status": "SEE_DATA_ACQUISITION_REPORT"},
        {"id": "funding_history", "status": "UNAVAILABLE"},
        {"id": "dividend_adjustments", "status": "UNAVAILABLE"},
        {"id": "orderbook_history", "status": "UNAVAILABLE"},
        {"id": "trades_stream", "status": "LIVE_ONLY"},
        {"id": "index_constituents_history", "status": "UNAVAILABLE"},
        {"id": "marketdata_stream_grpc", "status": "NOT_CONNECTED"},
    ],
}
(R / "DATA_SOURCE_REGISTRY_V2.json").write_text(json.dumps(src, ensure_ascii=False, indent=2), encoding="utf-8")

# ---------- CROSS MARKET EDGE REPORT
top = res.sort_values("net", ascending=False).head(12) if len(res) else pd.DataFrame()
cmd = ["# CROSS_MARKET_EDGE_REPORT (H14, H15)", "",
       f"Данные: IMOEXF M5 {len(pd.read_parquet(ROOT / 'data/candles/IMOEXF_5m.parquet'))} баров, "
       f"IMOEX M5 87985 баров (2024-02-13..2026-12-29), as-of join с задержкой 5 мин (только закрытые бары), "
       f"доля валидных строк {cq['aligned_share']:.3f}.",
       "Издержки: 0.098% на круг; вход open следующего бара; неперекрывающиеся события; p односторонний; BH FDR 5%.", "",
       "| Гипотеза | h баров | n | Gross % | Net % | t | p_one | p_bh |", "|---|---|---|---|---|---|---|---|"]
for _, r in top.iterrows():
    cmd.append(f"| {r['hypothesis']} | {int(r['h_bars'])} | {int(r['n'])} | {r['gross']:.4f} | {r['net']:.4f} | "
               f"{r['t']:.2f} | {r['p_one']:.3f} | {r['p_bh']:.2f} |")
cmd += ["", f"Положительных net EV: {int((res['net'] > 0).sum())} из {len(res)}; min p_bh = {res['p_bh'].min():.3f}." if len(res) else "нет строк.",
        "", "Lead-lag (корреляции доходностей M5, сдвиг в барах):", "```", json.dumps(cq["lead_lag"], indent=1), "```",
        "", "Примечание: corr(fut_t, idx_{t+1}) ≈ 0.64 — это contemporaneous-связь после сдвига as-of (idx-бар закрывается на 5 мин позже),",
        "а не предсказательный лид-лаг: на сдвигах ±1 бар без этого соответствия корреляции ~0.",
        "", "**Вывод: NO EDGE FOUND** (H14, H15 — net EV отрицателен после издержек на всех горизонтах)."]
(R / "CROSS_MARKET_EDGE_REPORT.md").write_text("\n".join(cmd) + "\n", encoding="utf-8")

for hid, name in (("H14", "Futures/Index Lead-Lag"), ("H15", "Fair Basis Deviation")):
    sub = res[res["hypothesis"].str.startswith(hid)] if len(res) else pd.DataFrame()
    lines = [f"# {hid} RESEARCH REPORT — {name}", "",
             "Экономическое обоснование: " + ("фьючерс реагирует на движение индекса с задержкой (арбитражеры снимают премию)"
                                                 if hid == "H14" else "отклонение базиса от среднего возвращается (стоимость переноса/арбитраж)"),
             "", "| Сторона | h | n | Gross % | Net % | t | p_one | p_bh |", "|---|---|---|---|---|---|---|---|"]
    for _, r in sub.sort_values(["hypothesis", "h_bars"]).iterrows():
        lines.append(f"| {r['hypothesis'].split()[-1]} | {int(r['h_bars'])} | {int(r['n'])} | {r['gross']:.4f} | {r['net']:.4f} | "
                     f"{r['t']:.2f} | {r['p_one']:.3f} | {r['p_bh']:.2f} |")
    lines += ["", "Итог: " + ("NO EDGE FOUND" if len(sub) == 0 or float(sub["net"].max()) <= 0 else "есть положительные net — требует проверки")]
    (R / f"{hid}_RESEARCH_REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

h19 = (R / "H19_RESEARCH_REPORT.md")
h19.write_text("""# H19 RESEARCH REPORT — Cross-Asset Momentum

Статус: **DATA UNAVAILABLE (в этой сессии)** — ряды Si / CNY / BR / RTS не загружены (см. DATA_ACQUISITION_REPORT и
DATA_SOURCE_REGISTRY_V2: часть тикеров не резолвится через T-Invest Futures/Shares, часть не скачана в лимите времени).
Гипотеза зарегистрирована; проверка невозможна без данных. Синтетика не использовалась.
""", encoding="utf-8")

# ---------- UNIFIED CORE + GOLDEN REPLAY (честно: что сделано / что нет)
(R / "UNIFIED_CORE_REPORT.md").write_text("""# UNIFIED CORE REPORT (Phase 5)

## Сделано в Phase 4–5
- BACKTEST: дневной/недельный лимиты, DD-холт, ГО-кэп (`go_per_contract`, buffer 1.25), mark-to-market equity.
- PAPER: `free_margin=equity`, `go_per_contract=instrument.initial_margin_buy`, восстановление состояния (state JSON).
- Стопы: обе стороны — триггер по low/high, исполнение по стопу (гэп → open), слиппедж 1 тик; тесты паритета комиссий.
- Идемпотентность заявок: `client_order_id` (PaperBroker), тест.
- Cross-market sync: `hats.market_data.cross_market` — as-of join по времени доступности (без future join), staleness-контроль,
  выбор фронт-контракта; тесты `tests/test_cross_market.py`.

## НЕ сделано (открытые пункты)
- Единый `TradeDecisionEngine` и `PortfolioLedger` — НЕ выделены; логика по-прежнему в `PaperLoop` и `run_backtest`.
- Унификация цены входа: движок — open[i+1], PAPER — close сигнального бара; `pending_entry` не реализован.
- Трейлинг: движок — high/low, PAPER — close.
- Масштабирование: движок 100% сразу, PAPER 50/50 с добором — как разные конструкции.
- Состояния RiskManager NORMAL/RESTRICTED/HALT/EMERGENCY — не реализованы (есть бин. kill switch + лимиты).
- Свободная маржа с учётом открытых позиций и зарезервированного ГО — приближение `free_margin=equity`.
- Частичные исполнения — только сценарно (PARTIAL_FILL 50% в отчёте исполнения).
- Golden replay test (одинаковые события → одинаковые решения/финансы) — **не реализован**.
""", encoding="utf-8")
(R / "GOLDEN_REPLAY_REPORT.md").write_text("""# GOLDEN REPLAY REPORT

Статус: **НЕ РЕАЛИЗОВАНО** (в лимите Phase 5 не успели).
Что есть вместо: детерминизм бэктеста обеспечивается детерминированными входами (seed не используется), тесты паритета издержек и
стопов (`tests/test_core_audit.py`), тест восстановления состояния PAPER (`tests/test_phase4.py::test_state_recovers_after_restart`).
Что нужно: зафиксировать сценарий (события + модель исполнения) и сравнить выход TradeDecisionEngine/PortfolioLedger для
BACKTEST и PAPER — после выделения общего ядра (см. UNIFIED_CORE_REPORT, открытые пункты).
""", encoding="utf-8")

# ---------- MARKET STREAM (NOT CONNECTED) + RUNBOOK
(R / "MARKET_STREAM_REPORT.md").write_text("""# MARKET STREAM REPORT

Статус: **NOT CONNECTED**.

Причина: T-Invest MarketDataStream — gRPC-сервис (`tinkoff.public.invest.api.contract.v1.MarketDataStreamService`),
в окружении не установлены grpc-зависимости и не настроен стрим-клиент; REST-эндпоинты стрима не предоставляют
(проверено в Phase 0: «В REST стрима нет»). Подписки OrderBook/Trades/LastPrice/Candles/TradingStatus/OpenInterest
не активировались.

Что готово к подключению: `MarketDataRecorder` (parquet, event/receive time, lag, dedupe, quality report) — принимает
готовые сообщения; поллер/стрим-клиент — TODO.

Что нужно: `grpcio`/`grpcio-tools` + сгенерированные proto T-Invest, токен с правом чтения (read-only), цикл переподключений и heartbeat.
""", encoding="utf-8")
(R / "DATA_RECORDER_RUNBOOK.md").write_text("""# DATA RECORDER RUNBOOK

1. Запуск записи (после подключения поллера): `MarketDataRecorder(root="data/recorded", max_lag_seconds=5)`.
2. Формат: `<kind>.parquet`, поля: source, kind, symbol, event_time, receive_time, lag_seconds, + payload.
3. Дедупликация: ключ (source, kind, symbol, event_time), keep first.
4. Контроль качества: `recorder.quality_report()` → rows, late_share, max_lag_seconds, gaps_over_max_lag.
5. Перезапуск: читает существующий parquet, дописывает и дедуплицирует (идемпотентно).
6. Ограничения: read-only, ордеров нет; токены — из env/файла, не логируются; лимиты API — адаптивное окно запросов.
7. Мониторинг: доля late > 5% или разрыв > 30 мин — сигнал о проблеме (проверять перед research-прогонами).
""", encoding="utf-8")

# ---------- H10/H11 control + OOS V2
ctrl = hh[["hypothesis", "side", "horizon", "n", "net", "baseline_net_dir", "t", "t_excess", "p_excess_one"]].sort_values("t_excess", ascending=False)
lines = ["# H10 / H11 CONTROL (параметры заморожены)", "",
         "excess = net − directional baseline; t_excess = excess / (sd/√n), p односторонний.", "",
         "| Гипотеза | Сторона | h | n | net | baseline | t_net | t_excess | p_excess |", "|---|---|---|---|---|---|---|---|---|"]
for _, r in ctrl.iterrows():
    lines.append(f"| {r['hypothesis']} | {r['side']} | {r['horizon']} | {int(r['n'])} | {r['net']:.4f} | {r['baseline_net_dir']:.4f} | "
                 f"{r['t']:.2f} | {r['t_excess']:.2f} | {r['p_excess_one']:.3f} |")
(R / "H10_H11_CONTROL_REPORT.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

# power analysis for OOS V2: MDE = (z_{1-a}+z_{1-b}) * sigma / sqrt(n); sigma of per-trade net ~ 1.2% (typical), pass as assumption
sigma = 1.2
z = 1.6449 + 0.8416
pw = ["| n (независимых сделок) | MDE (σ=1.2%) |", "|---|---|"]
for nn in (100, 200, 500, 1000, 2000, 5000):
    pw.append(f"| {nn} | {z * sigma / math.sqrt(nn):.3f}% |")
(R / "FORWARD_OOS_PROTOCOL_V2.md").write_text(
    f"""# FORWARD OOS PROTOCOL V2 (immutable)

- Research cutoff: 2026-12-29. История 2023–2026 — исследовательская.
- Git commit: `{commit}`.
- Data sha256: {json.dumps(hashes, indent=1)}
- Гипотезы: H10, H11 (заморожены), H01–H13 (архив), H14/H15 (проверены, отрицательные), H19 — DATA UNAVAILABLE.
- Параметры: H10/H11 — как в registry; ML — Ridge(alpha=10), Logistic(l2=1), Quantile(tau=0.5), 21 признак.
- Cost model: 0.025%/сторона + 1 тик/сторона (0.098% круг), спред N/A; вход open[i+1]; выход close[i+h].
- Statistical plan: односторонний t-тест (H0: EV≤0), block bootstrap по дням (300), BH FDR 5%, non-overlapping events,
  min n=100; для H10/H11 отдельно проверять excess_vs_baseline.
- Power analysis (σ≈1.2% на сделку, α=0.05 односторонний, power 80%):
{chr(10).join(pw)}
- Acceptance: net EV>0 & p_bh<0.05 на OOS 2027, ≥60% положительных месяцев, DD≤10% в симуляции.
- Промежуточный анализ: только по расписанию (раз в квартал), без повторной оптимизации; любое изменение параметров = новый эксперимент.
""", encoding="utf-8")

# ---------- HANDOVER block
hp = R / "HANDOVER_FOR_SENIOR_MODEL.md"
hs = hp.read_text(encoding="utf-8")
blk = f"""
---

## 0.5 PHASE 5 — DATA ACQUISITION & CROSS-MARKET (2026-12-29, commit {commit[:8]})

- **Git**: инициализирован, `.gitignore` (секреты, .venv, data/candles, sqlite, логи), `MANIFEST.json` (sha256 данных/конфига), коммит Phase 4.
- **Данные (фактически загружено)**: IMOEX M5 87 985 баров (2024-02-13…2026-12-29), M15 29 953, H1 7 921 (figi BBG00KDWPPW2);
  прочие тикеры (MIX, IMOEXDIV, SBER, GAZP, LKOH, SI, CNY, BR, RTS) — см. DATA_ACQUISITION_REPORT / DATA_SOURCE_REGISTRY_V2.
- **Cross-market**: as-of join IMOEXF↔IMOEX (задержка 5 мин, только закрытые бары, staleness-контроль, без future join) —
  `hats.market_data.cross_market`, тесты; `CROSS_MARKET_DATA.parquet`.
- **H14 / H15** (первые тесты с новыми данными): все горизонты 5м–8ч — net EV отрицателен после издержек
  (лучший: H14 SHORT h=96: gross +0.046%, net −0.052%, n=552, t=−0.94); 0 положительных → NO EDGE FOUND.
  Lead-lag: предсказательной связи нет (corr(фьюч_t, индекс_t+1)≈0.64 — contemporaneous-сдвиг, вне сдвига ~0).
- **H19**: DATA UNAVAILABLE (ряды других активов не загружены).
- **H10/H11 control**: excess vs baseline — см. H10_H11_CONTROL_REPORT.md; заморожены для OOS 2027.
- **MarketDataStream**: NOT CONNECTED (нужен grpc-клиент T-Invest; REST стрима не даёт). `MarketDataRecorder` готов (тест),
  runbook — DATA_RECORDER_RUNBOOK.md.
- **НЕ сделано**: TradeDecisionEngine/PortfolioLedger, golden replay, унификация цены входа/трейлинга, состояния RiskManager NORMAL/RESTRICTED/HALT/EMERGENCY (см. UNIFIED_CORE_REPORT.md).
- **OOS**: FORWARD_OOS_PROTOCOL_V2.md (commit, sha256, power analysis: MDE ≈ 0.22% при n=100 … 0.05% при n=2000 при σ=1.2%).

## 1. Что просим у старшей модели"""
if "PHASE 5" not in hs:
    hs = hs.replace("## 1. Что просим у старшей модели", blk, 1)
    hp.write_text(hs, encoding="utf-8")

print("phase5 reports written; commit", commit[:10], "h14/h15 rows", len(res), "positive net", int((res["net"] > 0).sum()) if len(res) else 0)
