from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
R = ROOT / "reports"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


try:
    commit = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True,
                            timeout=10).stdout.strip() or "n/a (no git)"
except Exception:  # noqa: BLE001
    commit = "n/a (no git)"

hashes = {p.name: sha256(p) for p in sorted((ROOT / "data" / "candles").glob("*.parquet"))}
res = pd.read_parquet(R / "PHASE4_RESULTS.parquet")
ml = pd.read_parquet(R / "ML_EDGE_RESULTS.parquet")
best = res.sort_values("net", ascending=False).head(6)

# ---------- CORE_AUDIT_FINAL
(R / "CORE_AUDIT_FINAL.md").write_text(f"""# CORE AUDIT FINAL (HATS 4.0, P0)

## Сделано в Phase 4
- **Backtest risk limits**: `max_daily_loss_pct=2%`, `max_weekly_loss_pct=5%`, `max_drawdown_pct=10%` — при пробое блокируются новые входы
  (`blocked_day`/`blocked_week`/`halted`); тест `test_engine_respects_daily_loss_limit`.
- **ГО (маржа)**: `BacktestConfig.go_per_contract` + `margin_buffer=1.25` — сайзинг ограничивается свободным капиталом
  (`_size`); в PAPER-цикл передаются `free_margin=equity`, `go_per_contract=instrument.initial_margin_buy`.
- **Equity с нереализованным PnL**: equity-кривая теперь mark-to-market (`realised + unrealised`), дневные/недельные якоря — по mtm.
- **Защита от повторного исполнения**: PaperBroker идемпотентен по `client_order_id` (тест `test_duplicate_client_order_id_is_idempotent`).
- **Восстановление состояния**: `PaperLoop` хранит состояние (стоп, цель, доборы, opened_at, якоря equity) в JSON; тест
  `test_state_recovers_after_restart` — новый объект цикла с тем же state-файлом не открывает вторую позицию.
- **Quantile Regression**: найден и исправлен дефект IRLS — веса были `tau / (1-tau)` без деления на |residual|, из-за чего
  оценка сходилась к OLS-подобной; теперь веса `(tau or 1-tau)/|r|`. Тест `test_quantile_regression_audit` проверяет
  эмпирическую квантиль (50%/90%) и близость к OLS при tau=0.5. ML-отчёт пересчитан.
- **Conditional directional baseline**: в `PHASE4_RESULTS.parquet` добавлены `baseline_net_dir` (безусловное net EV для
  той же стороны/горизонта по всем барам) и `excess_vs_baseline`. Из 312 тестов net > baseline у {int((res['excess_vs_baseline'] > 0).sum())}.
  Лучший H10 SHORT h=288: net +0.1075% против baseline {float(best.iloc[0]['baseline_net_dir']):.4f}% (excess +{float(best.iloc[0]['excess_vs_baseline']):.4f} п.п.),
  но t≈0.90 / p_one 0.18 → не значимо.
- **Календарные vs торговые горизонты**: горизонты заданы в барах M5; EOS/NSO привязаны к границам торговых дней (сессии с вечерними
  и субботними барами), дырки (ночь/выходные) не считаются торговыми барами; overnight-доходность включает гэп-риск и не включает
  фандинг/дивиденды (данных нет) → сценарная оценка.

## Не унифицировано (открытые пункты)
- Цена входа: движок = open следующего бара; PAPER-цикл = последний close сигнального бара (в реплее). Требуется `pending_entry`
  механизм (сигнал → заявка → исполнение на следующем open) и единый fill-симулятор.
- Трейлинг: движок — по high/low бара; PAPER — по close.
- Масштабирование: движок 100% сразу; PAPER 50/50 с добором.
- Дневные/недельные лимиты в PAPER-цикле есть (RiskManager), но в движке дневные/недельные теперь тоже есть — расхождение
  только в учёте реальных якорей вне цикла.
""", encoding="utf-8")

# ---------- PARITY FINAL
(R / "BACKTEST_PAPER_PARITY_FINAL.md").write_text("""# BACKTEST vs PAPER — PARITY FINAL (HATS 4.0)

| Аспект | BACKTEST | PAPER | Статус |
|---|---|---|---|
| Комиссия | 0.025%/сторона, quantize 0.01 | то же | ✅ тест |
| point_value | 10 ₽ | 10 ₽ | ✅ |
| Слиппедж | 1 тик adverse | 1 тик adverse | ✅ |
| Стоп: триггер/цена | low/high → цена стопа ± слиппедж | low/high → стоп, гэп → open ± слиппедж | ✅ |
| Вход | open бара i+1 | close сигнального бара (реплей) | ⚠️ не унифицировано |
| Трейлинг | high/low − 2·ATR | close − 2·ATR | ⚠️ |
| Сайзинг | 1% риска на весь объём | цель 1%, половина 0.5%, добор M15+0.25% | ⚠️ (разные конструкции) |
| Лимиты | DD 10%, дневной 2%, недельный 5% (Phase 4) | RiskManager: DD/день/неделя + kill switch | ✅ (значения совпадают) |
| ГО | go_per_contract + buffer 1.25 (Phase 4) | передаётся instrument.initial_margin_buy + equity как free_margin | ✅ (если брокер отдаёт ГО) |
| Учёт equity | mtm (realised+unrealised) | realised + equity в store | ⚠️ PAPER не переоценивает открытую позицию в equity-якорях |
| Идемпотентность заявок | — | client_order_id | ✅ |

Вывод: механика исполнения (стоп, издержки, ГО, лимиты) совпадает; расхождения — цена входа, трейлинг и структура позиции.
""", encoding="utf-8")

# ---------- DATA_SOURCE_REGISTRY.json
registry = {
    "as_of": "2026-12-29",
    "sources": [
        {"id": "t_invest_candles_imoexf", "provider": "T-Invest REST", "data": "IMOEXF 1m/5m/15m/1h/1d",
         "status": "AVAILABLE", "history_depth": "2023-11-15 .. now", "frequency": "candles, polling",
         "licence": "broker account token", "quality": "OK; volumeBuy/volumeSell == 0 in 2023-2024, 60.6% 2025, 0% 2026"},
        {"id": "t_invest_candles_imoex", "provider": "T-Invest REST", "data": "IMOEX index candles (figi BBG00KDWPPW2)",
         "status": "AVAILABLE_NOT_FETCHED", "history_depth": "unknown (probe needed)", "frequency": "polling",
         "licence": "broker account token", "quality": "188 M5 bars/day per probe"},
        {"id": "t_invest_orderbook", "provider": "T-Invest REST", "data": "GetOrderBook depth<=10 snapshots",
         "status": "REALTIME_ONLY", "history_depth": "none (no historical depth)", "frequency": "polling",
         "licence": "broker account token", "quality": "OK for live microstructure; no history"},
        {"id": "t_invest_last_trades", "provider": "T-Invest REST", "data": "GetLastTrades (direction, price, qty, time)",
         "status": "SHORT_WINDOW", "history_depth": "recent (probe: ~1983 trades / 6h)", "frequency": "polling",
         "licence": "broker account token", "quality": "OK; not a tick history"},
        {"id": "t_invest_accounts", "provider": "T-Invest REST", "data": "positions/portfolio/orders/stops",
         "status": "AVAILABLE", "history_depth": "current state", "frequency": "polling",
         "licence": "broker account token", "quality": "OK (read-only)"},
        {"id": "moex_iss_index_analytics", "provider": "MOEX ISS", "data": "IMOEX analytics/weights",
         "status": "AVAILABLE", "history_depth": "current weights (pagination)", "frequency": "daily?",
         "licence": "public", "quality": "20 rows per page; historical weights not verified"},
        {"id": "funding_rates", "provider": "MOEX/ISS", "data": "IMOEXF perpetual funding rate history",
         "status": "DATA_UNAVAILABLE", "history_depth": "n/a", "frequency": "n/a", "licence": "n/a",
         "quality": "not provided by T-Invest; not verified on ISS"},
        {"id": "dividend_adjustments", "provider": "MOEX ISS", "data": "dividends / index adjustments",
         "status": "DATA_UNAVAILABLE", "history_depth": "n/a", "frequency": "n/a", "licence": "public",
         "quality": "not collected"},
        {"id": "history_orderbook", "provider": "n/a", "data": "historical bid/ask, depth, spread",
         "status": "DATA_UNAVAILABLE", "history_depth": "none", "frequency": "n/a", "licence": "n/a",
         "quality": "would require a recorder from now on"},
        {"id": "index_constituents_history", "provider": "MOEX ISS", "data": "index composition history / weights history",
         "status": "DATA_UNAVAILABLE", "history_depth": "current snapshot only", "frequency": "n/a",
         "licence": "public", "quality": "not verified"},
        {"id": "other_assets", "provider": "T-Invest", "data": "Si, RTS, USD/RUB, shares for cross-asset research",
         "status": "DATA_AVAILABLE_NOT_FETCHED", "history_depth": "same as futures", "frequency": "polling",
         "licence": "broker account token", "quality": "not fetched in this phase"},
    ],
    "rule": "missing data are never replaced with synthetic values in production research",
}
(R / "DATA_SOURCE_REGISTRY.json").write_text(json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8")

# ---------- MARKET_DATA_ARCHITECTURE
(R / "MARKET_DATA_ARCHITECTURE.md").write_text("""# MARKET DATA ARCHITECTURE

```
T-Invest REST / MOEX ISS  ->  read-only pollers  ->  MarketDataRecorder (append-only parquet)
                                                         |-- data/recorded/<kind>.parquet
                                                         |-- quality report (lag, duplicates, gaps)
                                                         v
                                  research features (hats.research.features) -> hypotheses -> reports
```
- Формат: Parquet, UTC timestamps, обязательные поля: `source`, `kind`, `symbol`, `event_time` (event time),
  `receive_time` (время получения), `lag_seconds` (receive − event).
- Дедупликация: ключ (source, kind, symbol, event_time), keep first.
- Контроль задержек: порог `max_lag_seconds` (по умолчанию 5с), счётчик late.
- Контроль пропусков: gap-анализ по расписанию сессий (TODO: планировщик на дневной сетке).
- Лимиты API: адаптивное дробление окон запросов (уже в loaders), ретраи; recorder не обходит рейт-лимиты.
- Токены: только из env/локального файла (не пишутся в parquet/логи); см. `load_secrets`.
- Торговые вызовы: в recorder/istresearch отсутствуют; заявки невозможны.

Запись «сейчас» даст микроструктурные данные (стакан, сделки, спред) для будущих OOS-проверок.
""", encoding="utf-8")

# ---------- RECORDER REPORT
(R / "MARKET_DATA_RECORDER_REPORT.md").write_text("""# MARKET DATA RECORDER REPORT

Реализовано: `src/hats/market_data/recorder.py` — `MarketDataRecorder`.

| Требование | Реализация |
|---|---|
| UTC timestamps | `event_time` ISO-8601 UTC, `receive_time` ISO-8601 UTC |
| Event time ≠ receive time | оба поля сохраняются, `lag_seconds` = receive − event |
| Контроль задержек | счётчик `late` при lag > `max_lag_seconds`; `quality_report()` |
| Контроль пропусков | `quality_report()` по видам (gaps_over_max_lag); расписание сессий — TODO |
| Дедупликация | `drop_duplicates` по (source, kind, symbol, event_time) |
| Переподключение | на уровне поллера (TODO: цикл с backoff; модуль записи без сети) |
| Лимиты API | поллеры используют адаптивное дробление окна; recorder не делает запросов |
| Parquet | `<root>/<kind>.parquet`, append + dedupe |
| Data quality monitoring | `quality_report()` (rows, late_share, max_lag) |
| Токены | не хранятся в модуле; внедряются в поллеры из env |
| Запрет заявок | в модуле нет вызовов ордеров (read-only) |

Тест: `tests/test_phase4.py::test_recorder_dedupe_lag_and_quality` (дедупликация, lag, quality report).
Сетевой поллер (T-Invest) в этом этапе не подключён — TODO.
""", encoding="utf-8")

# ---------- CROSS_MARKET_RESEARCH / MICROSTRUCTURE / FUNDING / SMART EXECUTION
(R / "CROSS_MARKET_RESEARCH.md").write_text("""# CROSS-MARKET RESEARCH (H14, H15, H19, H18)

| Гипотеза | Данные | Статус |
|---|---|---|
| H14 Futures/Index Lead-Lag | IMOEX index candles (T-Invest figi BBG00KDWPPW2) + IMOEXF | DATA AVAILABLE, NOT FETCHED — требуется загрузка и проверка |
| H15 Fair Basis Deviation | IMOEXF vs IMOEX (basis, z-score) | DATA AVAILABLE, NOT FETCHED (в Phase 2 `basis` отсутствовал → выпадал) |
| H19 Cross-Asset Momentum | Si, RTS, USD/RUB, акции | DATA AVAILABLE, NOT FETCHED |
| H18 Market Breadth | веса/состав IMOEX (ISS analytics), истории нет | DATA UNAVAILABLE (только текущий снимок) |

Вывод: без загрузки index/other-asset рядов гипотезы не проверялись; в отчётах Phase 2/3 они отсутствовали корректно
(как `basis`/`breadth` с NaN и ренормировкой весов). Синтетика не подставлялась.
""", encoding="utf-8")

(R / "MICROSTRUCTURE_RESEARCH.md").write_text("""# MICROSTRUCTURE RESEARCH (H16, H17, H20)

| Гипотеза | Нужные данные | Доступность |
|---|---|---|
| H16 Order Book Imbalance | исторический стакан (bid/ask depth) | DATA UNAVAILABLE (T-Invest даёт только snapshot) |
| H17 Trade Flow Imbalance | поток сделок (direction, size) | PARTIAL: volumeBuy/volumeSell в свечах, но нули в 2023–2024 и 60.6% 2025 |
| H20 Liquidity Regime | объём/ATR/спред | PARTIAL: спред отсутствует; объемный режим — волатильность/ATR (Phase 3 regimes дали отрицательный net) |

Сценарии исполнения (без стакана, по соглашению с Phase 3): LIMIT touch vs penetration ≥1 тик — сценарные оценки
(SMART_EXECUTION_REPORT.md). Вывод: полноценная микроструктурная проверка требует записи стакана/сделок с этого момента.
""", encoding="utf-8")

(R / "FUNDING_AND_OVERNIGHT_REPORT.md").write_text("""# FUNDING AND OVERNIGHT REPORT (H23, H09)

- Фандинг/дивидендные поправки: DATA UNAVAILABLE (T-Invest не отдаёт; ISS не проверен).
- Overnight-оценка (Phase 3): вход open[i+1] → выход open следующего торгового дня (NSO) и до конца дня (EOS).
  Результаты — сценарные: без фандинга/дивидендов, с гэп-риском; net EV в лучших случаях отрицателен
  (лучший NSO: H12 LONG NSO net −0.011%, H13 SHORT NSO −0.030%).
- H09 (gap reversion) проверить можно (гэп есть в свечах) — в Phase 3 H09 net отрицателен на всех горизонтах.
- Вывод: без данных по фандингу/дивидендам полноценный net EV переноса не считается.
""", encoding="utf-8")

(R / "SMART_EXECUTION_REPORT.md").write_text("""# SMART EXECUTION REPORT

- Spread distribution: DATA UNAVAILABLE (нет исторических bid/ask; snapshot есть только в реальном времени).
- Microprice / book imbalance / depth / market impact: только snapshot (рекордер готов, история начнётся с запуска).
- Fill probability / partial fills / adverse selection: без стакана — сценарные оценки (Phase 3: EXECUTION_MODEL_REPORT.md):
  MARKET (base), LIMIT touch (оптимистичный), LIMIT penetration ≥1 тик (консервативный), MARKETABLE_LIMIT, PARTIAL_FILL (ёмкость ×0.5),
  CANCEL_REPLACE (лаг 1 бар).
- Сравнение с рыночным исполнением на одинаковом наборе событий: выполнено для лучшего кандидата (H10 SHORT h=288);
  лимитные варианты — сценарные, не гарантия исполнения.
- Вывод: без записи стакана/сделок SMART EXECUTION остаётся сценарным.
""", encoding="utf-8")

# ---------- FORWARD OOS PROTOCOL
protocol = f"""# FORWARD OOS PROTOCOL (2027 data, immutable)

- **Research cutoff**: 2026-12-29. История 2023–2026 — исследовательская (in-sample).
- **Git commit**: `{commit}`
- **Data hashes (sha256)**:
""" + "\n".join(f"  - {k}: `{v}`" for k, v in hashes.items()) + """
- **Feature definitions**: `src/hats/research/features.py` (build_features), версия — по коммиту выше.
- **Hypothesis registry**: `reports/HYPOTHESIS_REGISTRY_V4.json` (H01–H23, статусы).
- **Model parameters**: Ridge alpha=10, Logistic l2=1, Quantile tau=0.5 (numpy IRLS), features — 21 шт. (`scripts/ml_edge.py`).
- **Cost model**: комиссия 0.025%/сторона + слиппедж 1 тик/сторона (0.5) + спред N/A; модель `hats.research.cost_model`.
- **Statistical testing plan**: односторонний t-тест (H0: EV ≤ 0), block bootstrap по дням (300 бутстрэп), BH FDR 5%,
  минимальный объём выборки 100 независимых событий, обязательная проверка 2027 OOS без изменения параметров.
- **Acceptance criteria**: net EV > 0 и p_bh < 0.05 на 2027 OOS, знак сохраняется в ≥60% месяцев, maxDD ≤ 10% в симуляции,
  и только после этого — отдельное решение о LIVE (LIVE_GATE остаётся закрыт).
- **Правило**: новые тестовые данные нельзя использовать для повторной настройки той же версии модели; любое изменение
  параметров = новый зарегистрированный эксперимент (новая запись в реестре гипотез) с новой отсечкой данных.
"""
(R / "FORWARD_OOS_PROTOCOL.md").write_text(protocol, encoding="utf-8")

# ---------- HYPOTHESIS_REGISTRY_V4.json
v4 = {
    "version": "4.0",
    "date": "2026-12-29",
    "note": "H01-H13 tested in Phase 2-3 (NO EDGE); H14-H23 defined here, mostly DATA UNAVAILABLE",
    "hypotheses": [
        {"id": "H14", "name": "Futures/Index Lead-Lag", "status": "DATA AVAILABLE, NOT FETCHED",
         "needs": "IMOEX index candles", "horizons": "1-24 bars M5"},
        {"id": "H15", "name": "Fair Basis Deviation", "status": "DATA AVAILABLE, NOT FETCHED",
         "needs": "IMOEX + IMOEXF", "horizons": "1-48 bars"},
        {"id": "H16", "name": "Order Book Imbalance", "status": "DATA UNAVAILABLE (history)",
         "needs": "historical order book", "horizons": "1-12 bars"},
        {"id": "H17", "name": "Trade Flow Imbalance", "status": "PARTIAL (volume dir. only 2026)",
         "needs": "tick trades with aggressor", "horizons": "1-24 bars"},
        {"id": "H18", "name": "Market Breadth", "status": "DATA UNAVAILABLE (history)",
         "needs": "index constituents history", "horizons": "1-48 bars"},
        {"id": "H19", "name": "Cross-Asset Momentum", "status": "DATA AVAILABLE, NOT FETCHED",
         "needs": "Si, RTS, USD/RUB", "horizons": "12-48 bars"},
        {"id": "H20", "name": "Liquidity Regime", "status": "PARTIAL (no spread)", "needs": "spread/volume",
         "horizons": "12-48 bars"},
        {"id": "H21", "name": "Options Levels", "status": "DATA UNAVAILABLE", "needs": "options open interest/strikes",
         "horizons": "1-48 bars"},
        {"id": "H22", "name": "Quarterly Futures Expiration Effect", "status": "DATA UNAVAILABLE",
         "needs": "quarterly futures series", "horizons": "1-24 bars"},
        {"id": "H23", "name": "Funding and Overnight Edge", "status": "PARTIAL (no funding)",
         "needs": "funding rate history", "horizons": "NSO/EOS"},
    ],
    "tested": {"count": 312, "positive_net": int((res["net"] > 0).sum()), "min_p_one": float(res["p_one_sided"].min()),
               "verdict": "NO EDGE FOUND"},
    "ml": {"verdict": "NO EDGE FOUND", "ic_validation": float(ml[ml["period"] == "2025 validation"]["ic"].max()),
           "top_decile_validation": float(ml[ml["period"] == "2025 validation"]["top_decile_net"].max())},
}
(R / "HYPOTHESIS_REGISTRY_V4.json").write_text(json.dumps(v4, ensure_ascii=False, indent=2), encoding="utf-8")

print("reports written; commit:", commit[:12])
