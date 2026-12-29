# Статус проекта

**Обновлено:** 2026-12-29. Режим: PAPER (LIVE выключен и не запрашивался).

## Phase 6A.4.1 — независимое исправление (2026-12-29, база 7590aa6)
- **PARTIAL до полного прогона в штатной среде.** Все 4 исходных целевых падения устранены: 17 passed в `tests/test_phase6a4_1_risk_loop_parity.py`.
- Проверены 300 закрытий свечей в каждом из двух синтетических сценариев, соответствующие opening fills, фактическое количество/комиссии, денежные показатели и состояния риска. Первый вход 8 контрактов, комиссия 42.01 RUB во всех трёх контурах. В stress-сценарии подтверждены блокировка входов и фактический уменьшенный вход в RECOVERY; отдельная проверка HALT для всех контуров.
- Исправлены risk gates перед входом/добором, оценка после исполнения, автоматическое восстановление при действующих лимитах и ошибочная синхронизация по индексам. ГО-кэп, stop/ATR, параметры и пороги стратегии не изменены. BacktestConfig.bar_minutes задаёт длительность входных свечей (по умолчанию M5; для других таймфреймов задавать явно).
- Ограничения: полный pytest 266 passed / 2 failed (отсутствует parquet engine); ruff/mypy не установлены, повторить в штатной среде. Время intrabar-стопа по OHLC неизвестно, сравнивается принадлежность одной свече, не реальная задержка исполнения. Это не проверка реального брокера или торгового календаря.
- Holdout не открывался, реальных заявок нет. Рыночный бэктест, счётчики причин выхода, канонические дефолты конфигурации и полная проверка финансовых расчётов остаются незавершёнными. Не объявлять весь этап PASS до закрытия критериев.


## Этап 0 — выполнен (исследование)
- Прочитано ТЗ: MASTER_PROMPT, AGENTS, STRATEGY_SPEC, RISK_POLICY, ARCHITECTURE, API_CAPABILITIES, ROADMAP, TEST_PLAN, config/default.yaml.
- Существующий репозиторий: в архиве только спецификации; кода не было. Создан проект в `C:/Users/Vas/hats_opencode` (архив распакован в корень, без перезаписи пользовательских файлов).
- Проведён read-only аудит T-Invest REST: `scripts/api_probe.py` → `docs/api_probe.json`.
  - IMOEXF: FIGI `FUTIMOEXF000`, class `SPBFUT`, lot 1, minstep 0.5, basicAssetSize 10 (10 ₽/пункт), ГО ~2172/2173 ₽, вечный, short enabled, листинг 13.11.2023.
  - Интервалы проверены эмпирически (1=1m, 2=5m, 3=15m, 4=1h, 5=1d, 6=2m, 7=3m, 8=10m, 9=30m, 10=2h, 11=4h, 12=1w, 13=1M); короткие ТФ имеют ограничение по окну запроса.
  - История с 2023-11-15 (~2.1 года). В свечах есть `isComplete`, `volumeBuy`/`volumeSell`.
  - Выходные сессии есть (26.12.2026 — 109 M5-свечей).
  - GetLastTrades/GetOrderBook/GetLastPrices/GetTradingStatus/GetPortfolio/GetOperations — работают.
  - Компоненты IMOEX через T-Invest (`ShareBy`) недоступны (404); через ISS — доступны (проверено).
  - Песочница: `SandboxService/GetSandboxAccounts` отвечает (1 счёт); заявки не отправлялись.
- `API_CAPABILITIES.md` заполнен фактами; ADR: `docs/adr/ADR-0001…0005` (стек/транспорт, LIVE-гейт, данные, storage, параметры контракта).

## Этап 1 — выполнен (инфраструктура)
- `src/hats/core/config.py`: pydantic-модель всего `config/default.yaml`, env-оверрайды (`TRADING_MODE`, `LIVE_TRADING_ENABLED`), хэш версии конфига; **fail-closed LIVE-гейт**: `mode=LIVE` требует `live_enabled=true` И `HATS_LIVE_CONFIRM=I_UNDERSTAND_LIVE_TRADING`, иначе `ConfigError`.
- `src/hats/core/logging.py`: JSON-логи (UTC), ротация по размеру, редакция секретов (значение токена, `Bearer …`, `token=…`).
- `src/hats/core/models.py`: Instrument/Candle/OrderBook/OrderRequest/Order/Fill/Position, Decimal везде, только tz-aware UTC.
- `src/hats/core/clock.py`: `SystemClock`, `FakeClock`.
- `src/hats/storage/store.py`: SQLite WAL, миграции, таблицы events/orders/fills/positions/equity/config_versions, Decimal как TEXT.
- `src/hats/broker/base.py`: ABC `Broker` + типизированные ошибки.
- `src/hats/broker/paper.py`: PAPER-исполнение (маркет-филлы, средняя, реализованный PnL, переворот, идемпотентность по `client_order_id`, лимитки NEW и отмена).
- `src/hats/broker/tbank.py`: T-Invest REST (async httpx, ретраи, адаптивное дробление окна свечей при 400), read-only методы; `place_order`/`cancel_order` заблокированы вне LIVE (`LiveTradingDisabled`).
- `src/hats/main.py`: bootstrap (конфиг → логи → state store → запись версии конфига и события).
- Тесты: 38 passed; ruff — clean; mypy strict — clean (22 файла).
- Smoke: `PYTHONPATH=src .venv/Scripts/python.exe -m hats.main` → mode=PAPER, journal_mode=wal, schema_version=1, config_version=efe649c3ff53eb3e.

## Этап 2 — выполнен (данные)
- `hats.market_data.historical_loader.HistoricalLoader`: Parquet-кэш, докачка через брокер, слияние по open_time; `scripts/fetch_history.py` реально скачал IMOEXF за 10 дней.
- `candle_builder`: `floor_time`/`is_closed`/`aggregate` (1m → 5m/15m/1h/4h/1d).
- `data_validator`: дубли/порядок/OHLC/объёмы/разрывы + `is_stale`.
- `DataCapabilityRegistry`: регистрация доступности и `require()` (блокирует сигнал при MISSING/STALE/DEGRADED).
- Факт: M5 n=1670, M15 n=569, H1 n=151 (19–29.12.2026), все ok, дублей 0. Разрывы — ночные паузы (430 мин) и выходные (720–900 мин) — штатно для MOEX.
- Стриминг: в REST недоступен; на этапе 2 «streams» реализованы как polling через загрузчик (gRPC-стрим — отдельная задача).

## Этап 3 — выполнен (индикаторы и проверка формул)
- Реализовано и протестировано (`src/hats/indicators/technical.py`, `tests/test_indicators.py`): SMA, EMA, true_range, ATR (Wilder), RSI (Wilder), ADX/DMI, MACD, Bollinger+Width, Keltner, Donchian (без текущего бара), Choppiness, KAMA, ROC, Momentum, Stochastic RSI, VWAP (сброс по сессии), Anchored VWAP, CVD proxy, RVOL, Volume Profile (POC/VAH/VAL).
- Тесты: 56 passed; ruff clean; mypy strict clean (32 файла).
- Добавлено: `supertrend`, `order_book_imbalance`, `basis_spread`/`basis_zscore`, `weighted_momentum`, `breadth_ratio`, `pct_above_ma`, `lead_lag`, `delta_oi`, `funding_rate_pct`.
- Проверено: свечи индекса IMOEX через T-Invest доступны (figi `BBG00KDWPPW2`, 188 M5-баров/сутки) → basis считается без внешнего источника.
- Тесты: 63 passed; ruff clean; mypy strict clean (35 файлов).

## Этап 4 — выполнен (режимы, стратегии, scoring, 50/50)
- `hats.strategy.regime.detect_regime`: режимы + гистерезис (`min_duration`), признаки ADX/DMI, ATR-перцентиль, Choppiness, EMA9/50, RVOL.
- `hats.strategy.scoring`: веса M5 (20/15/20/15/5/15/10) и M15 (15/25/10/10/25/5/10); `component_signals`, `score_series`, `score_row`; блокировка при отсутствии обязательных данных; ренормировка при отсутствии опциональных (basis/breadth).
- `hats.strategy.strategies`: trend_following, mean_reversion, volatility_breakout, intermarket.
- `hats.strategy.selector`: `plan_scaled_entry` (50/50, нечётный остаток во 2-ю часть, target<2 → пропуск), `evaluate_add`, `opposite_confirmation`.
- Тесты: 83 passed; ruff clean; mypy strict clean (42 файла).
- Важно: параметры — гипотезы; бэктест/валидация — этап 7.

## Этап 5 — выполнен (риск, sizing, защита, сверка)
- `hats.risk.sizing`: расчёт размера позиции по RISK_POLICY; кэпы: ГО×1.25 (free margin), ликвидность, максимум лотов.
- `hats.risk.risk_manager.RiskManager`: лимиты дневного/недельного убытка и просадки; риск сделки (первый вход 0.5%, полный 1%); независимый kill switch; проверка суммарного риска после добора.
- `hats.execution.stop_manager`: начальный стоп 1.5 ATR, трейлинг 2 ATR (только сужение, без расширения).
- `hats.execution.reconciliation`: сверка позиций и заявок state↔брокер, список расхождений, `is_reconciled`.
- Тесты: 98 passed; ruff clean; mypy strict clean (51 файл).
- Не сделано (следующий шаг): полный OrderManager/ExecutionEngine (идемпотентность отправки, частичные исполнения, таймауты), интеграция RiskManager в торговый цикл.

## Этап 6 — выполнен (overnight, фандинг, гэпы)
- `hats.overnight.manager`: ночной score 0–100 по весам спеки и решение 0/50/100% (≥80 — сохранить текущий объём, без увеличения); пороги 60/80 из конфига.
- `hats.overnight.gap_risk`: гэп в %, статистика исторических гэпов (n/mean/std/p95/worst), стресс-убыток, критический гэп.
- `hats.overnight.funding`: стоимость фандинга и порог ≤10% риск-бюджета.
- `hats.overnight.event_risk`: окно критических событий.
- Тесты: 104 passed; ruff clean; mypy strict clean (57 файлов).
- Не сделано: дивидендный анализатор, календарь событий (нет в T-Invest), интеграция ночного решения в торговый цикл, восстановление 50→100% после открытия — этап 8.

## Этап 7 — в работе (бэктест)
- Реализовано: `CostModel` (0.025%/сторона + 1 тик), событийный движок (`run_backtest`), метрики (`compute_metrics`), демо-скрипт `scripts/backtest_demo.py`.
- Данные: IMOEXF M5, 75 дней (15.10–29.12.2026), 12 677 баров (Parquet-кэш).
- Прогон: 1251 сделка, WR 15.35%, net −400 018 ₽, PF 0.20, max DD 401 157 ₽, expectancy −319.76 ₽. Это сырые гипотезные параметры (score≥65, стоп 1.5 ATR, трейлинг 2 ATR) — первый сквозной прогон пайплайна, НЕ валидированный результат.
- Осталось: walk-forward, сравнения M5/M15 100/0, 0/100, 50/50 и др., ablation, отчёт с сегментацией LONG/SHORT и по режимам.

## Этап 7 — выполнен (бэктест, диагностика)
- `walk_forward`: `make_walk_forward_windows`, `align_higher_tf_series` (старший ТФ только по закрытым барам), `combine_scores`.
- `scripts/backtest_variants.py` → `reports/backtest_variants.md|json`: 5 вариантов M5/M15, walk-forward (5 окон), ablation, LONG/SHORT.
- Итоги (in-sample, параметры-гипотезы): 100/0: 1251 сделка, WR 15.35%, net −400 018 ₽, PF 0.199, комиссии 157 999 ₽, PnL до комиссий −242 019 ₽. 0/100: −399 946 ₽; 50/50: −398 170 ₽; 70/30: −399 316 ₽; 30/70: −397 865 ₽. LONG −182 006 ₽ / SHORT −218 012 ₽.
- Walk-forward: все 5 тест-окон отрицательные (−147 760 … −223 676 ₽, PF 0.149–0.322).
- Ablation: dropping basis/breadth = 0 эффекта (нет данных → компонент исключается); остальные — в пределах шума.
- Вывод: текущие пороги (score ≥65, стоп 1.5 ATR, трейлинг 2 ATR) не имеют подтверждённого преимущества; перед этапом 8 нужна калибровка порогов/фильтров частоты сделок (1251 сделка за 75 дней — слишком часто, издержки 158 тыс. ₽).
- Тесты: 114 passed; ruff clean; mypy strict clean (64 файла).

## Калибровка и проверка сигнала (после этапа 7)
- Сетка entry 65–85 × stop 1.5/2.5 × trail 2/3/4: лучшее in-sample entry 85 / stop 2.5 / trail 4.0 → 190 сделок, WR 22.63%, net −124 790 ₽, PF 0.505. Walk-forward с подбором параметров: 5/5 тест-окон отрицательные, сумма −86 106 ₽.
- Форвардный тест сигнала (неперекрывающиеся выборки, горизонты 3/6/12/24 бара, издержки 0.05% на круг): 48 комбинаций — 0 положительных; лучший gross +0.029% (SHORT, 24 бара, порог 80, t=0.86).
- Итог: сигнал не подтверждён; стратегия не допускается к LIVE. Нужна новая гипотеза (не калибровка порогов).

## Этап 8 — выполнен (PAPER-цикл)
- `hats.app.PaperLoop`: закрытые M5 → `default_signal_fn` → `RiskManager` (лимиты, sizing с ГО-кэпом) → PAPER-ордер → стоп 1.5 ATR + трейлинг 2 ATR → выход по стопу; cooldown 60 мин; состояние (стоп, day/week/peak equity, last_exit) в JSON переживает рестарт; исключение в цикле → kill switch (fail-closed).
- `scripts/paper_replay.py`, офлайн-реплей 540 баров M5 (25–29.12.2026): 20 открытий, 19 стоп-выходов, 196 cooldown, 74 «нет сигнала»; realized −810 ₽ (equity 399 190).
- Тесты: 116 passed; ruff clean; mypy strict clean (67 файлов).
- Не сделано: SANDBOX-брокер, восстановление 50→100% после открытия, интеграция overnight-решения в цикл.

## Добор (обновление 2026-12-29)
- Вход 50/50: первая часть на сигнал, вторая — добор при движении цены в плюс > 0.25% от средней цены входа (`evaluate_profit_add`), один добор (`max_initial_adds`).
- После добора стоп → безубыток (`breakeven_stop` = avg × (1 ± 0.05%), покрывает обе комиссии 0.025%); дальше трейлинг 2 ATR только на сужение.
- `evaluate_add` (M15) поддерживает то же условие 0.25% (`profit_pct`, `min_profit_pct`).
- Офлайн-реплей 1140 баров: 38 открытий, 7 доборов, 37 выходов по стопу, realized −400 ₽.
- Тесты: 119 passed; ruff clean; mypy strict clean (67 файлов).

## Этап 9 — выполнен (дашборд + control-файл)
- `hats.dashboard`: `collect` + `render_html` — самодостаточный HTML (SVG equity, карточки equity/day/week/DD, позиции, последние филлы, стоп, доборы, freshness OK/STALE).
- `scripts/dashboard.py` → `reports/dashboard.html` (демо на реплее: 740 equity-точек, 1 позиция, status OK).
- `hats.app.control.ControlFile`: RUN/PAUSE/STOP, allow_long/short/overnight, emergency_close; PaperLoop читает каждый цикл (пауза → нет входов; STOP/emergency → закрытие по рынку).
- PaperLoop пишет equity в store каждый цикл.
- Тесты: 125 passed; ruff clean; mypy strict clean (72 файла).
- Не сделано: веб-сервер с аутентификацией и кнопками (управление через JSON-файл).

## Этап 10 — выполнен (Adaptive Engine, только рекомендации)
- `performance_monitor` (n/WR/net/PF/expectancy/maxDD/Sharpe), `strategy_weights.blend_weights` (наклон по Sharpe-оценке, floor/max + water-filling, нормировка), `parameter_optimizer` (грид, min_trades, мин. улучшение; убыточная база → accepted=false), `engine.AdaptiveEngine` (review + suggest_params, `live_applied` всегда False).
- `scripts/adaptive_review.py` → `reports/adaptive_review.{json,md}`: SHORT 693 сделки −218 011 ₽, LONG 558 −182 006 ₽; веса 0.5/0.5 → 0.507/0.493; предложение 85/2.5/4.0 (−124 790 ₽) не принято (база −400 018 ₽, преимущество не положительное).
- Тесты: 129 passed; ruff clean; mypy strict clean (78 файлов).
- Этап 11 (LIVE) не выполняется: преимущество не подтверждено, LIVE запрещён.

## Два входа: исправлено 2026-12-29 (0.8.2)
- Второй вход: сигнал M15 (`WEIGHTS_M15`, закрытые бары, порог 75) + ход цены в плюс > 0.25% от средней + один добор; после добора стоп = безубыток (avg × (1 ± 0.05%)).
- В цикле отключены спекулятивные гейты таймаута 30 мин и дистанции 1.5 ATR (ход 0.25% их обычно превышает).
- Проверка математики (тест): после добора при выходе ровно по стопу gross == комиссии → net ≈ 0 (не минус).
- Реплей 1140 баров: циклов с добором 6 → +6 200 ₽; без добора 31 → −10 750 ₽; итого −4 550 ₽. Первый вход, снятый по стопу до добора, — единственный источник минуса.
- Исправлен баг PaperBroker: realized P&L и комиссия не умножались на point_value (×10).
- Тесты: 130 passed; ruff clean; mypy strict clean (78 файлов).

## Первый вход по M15 (тестовый режим, 0.8.3)
- `LoopSettings.entry_timeframe="M15"`: первый вход — сигнал M15 (порог 65), стоп 1.5×ATR(M15), трейлинг 2×ATR(M15); второй вход — M15 ≥75 + ход > 0.25% + стоп в безубыток.
- Реплей 3000 баров (12–29.12.2026): M15-вход — 53 открытия, 19 доборов, 53 выхода, +17 465 ₽ по циклам с добором, −17 850 ₽ без добора, итог −385 ₽. M5-вход: 101 открытие, итог −12 700 ₽.
- Реплей 1140 баров: M15-вход +1 600 ₽ (18 открытий, 6 доборов) против −4 550 ₽ у M5-входа.
- Тесты: 131 passed; ruff clean; mypy strict clean (78 файлов).

## Отработка замечаний (0.8.4, 2026-12-29)
- Стоп исполняется по цене стопа (hit по low/high бара, гэп — по open); выход по противоположному M15 (≥75) в цикле; сайзинг target от 1% риска → первая половина 0.5%.
- Данные: 145 387 M5 за 3 года (2023-12-25 … 2026-12-29), 51 066 M15.
- На 3 годах: signal_edge 0/48 положительных (лучший gross +0.0246%, t=0.98); бэктест default −400 115 ₽ (1373 сделки, PF 0.177), лучший 85/2.5/4 −321 886 ₽ (PF 0.627). Вывод не изменился: преимущества нет.
- Реплей 2940 баров M15: 76 открытий, 24 добора, итог −14 647 ₽ (с добором +8 732, без −23 379).
- Тесты: 131 passed; ruff clean; mypy strict clean (78 файлов).
- Осталось: `basis`/`breadth` (нет источника), overnight-интеграция в цикл, веб-дашборд с аутентификацией.

## Phase 2 — P0 аудит + Edge Discovery (0.12.0)
- Аудит: >100% просадка = отсутствие портфельного стопа в бэктест-движке + `max(1, qty)` в сайзинге.
  Исправлено: `max_drawdown_pct=10%` (halt новых входов), `_size` без минимума 1 лот. С лимитом: 25 сделок, −10.08%, halted.
- Режимы RESEARCH/PORTFOLIO добавлены (не LIVE). Lookahead-тесты и паритет издержек — зелёные.
- Edge Discovery: `src/hats/research/` (10 модулей) + `scripts/edge_discovery.py`; 132 теста (12 гипотез × 2 × 6 горизонтов)
  на 3 годах M5; **NO EDGE FOUND**; лучший gross +0.0577% (H12 SHORT h=24) < издержек 0.0875%.
- Отчёты: CORE_AUDIT_REPORT.md, BACKTEST_PAPER_PARITY_REPORT.md, DATA_QUALITY_REPORT.md,
  EDGE_DISCOVERY_REPORT.md, HYPOTHESIS_REGISTRY.json, MFE_MAE_REPORT.md, REGIME_ANALYSIS_REPORT.md,
  WALK_FORWARD_REPORT.md, EDGE_DISCOVERY_RESULTS.parquet; HANDOVER обновлён.
- Тесты: 144 passed; ruff clean; mypy strict clean (91 файл).

## Phase 3 — cost-aware MTF edge discovery (0.13.0)
- P0: H02 v2 (trend_h1+RSI) — v1 давал 0 событий; H13 добавлена; 132 vs 144 объяснено; volume-нули: 2023–2024 100%, 2025 60.6%, 2026 0%;
  неперекрывающиеся события, односторонние p, day/week block bootstrap; H4/D1 признаки.
- 312 тестов (13×2×12: 1/3/6/12/24/48 баров, 6/8/12/24 ч, EOS, NSO): 8 с net>0, min p_one 0.15, p_bh 1.0 → **NO EDGE FOUND**.
  Лучшие: H10 SHORT h=288 +0.1075% (n=245, t=0.90), H10 SHORT h=144 +0.0702%, H03 SHORT h=288 +0.0616%.
- Cost sensitivity и execution-сценарии — отчёты; ML (`hats.research.ml`, `scripts/ml_edge.py`): IC 0.059 val / 0.044 retro,
  top-decile net 0.0000 val / −0.0451 retro → NO EDGE FOUND.
- Отчёты Phase 3 записаны в `reports/`; HANDOVER обновлён (0.3). Тесты: 146 passed; ruff clean; mypy strict clean (94 файла).

## Phase 4 — market intelligence & forward research (0.14.0)
- P0: бэктест — дневной 2%/недельный 5% лимиты, ГО-кэп (go_per_contract, buffer 1.25), mark-to-market equity;
  PAPER — free_margin + initial_margin_buy в сайзинге, тест восстановления состояния; Quantile IRLS исправлен (тест 50%/90%);
  conditional directional baseline (`PHASE4_RESULTS.parquet`, net>baseline 108/312).
- P1: MarketDataRecorder (parquet, event/receive time, lag, dedupe, quality), DATA_SOURCE_REGISTRY.json,
  H14–H23 (HYPOTHESIS_REGISTRY_V4.json), FORWARD_OOS_PROTOCOL.md, MARKET_DATA_ARCHITECTURE.md, отчёты CROSS_MARKET/MICROSTRUCTURE/FUNDING/SMART_EXECUTION.
- Не унифицировано: цена входа PAPER (close сигнального бара) vs BACKTEST (open i+1), трейлинг (close vs high/low), масштабирование (100% vs 50/50).
- Итог: NO EDGE FOUND. Тесты: 151 passed; ruff clean; mypy strict clean (96 файлов).

## Phase 5 — data acquisition & cross-market (0.15.0)
- Git + MANIFEST.json; загружены IMOEX (M5 87 985 / M15 29 953 / H1 7 921), SBER/GAZP/LKOH (~85–87k M5), BR (9 600).
- Cross-market sync (as-of, без future join) + тесты; H14/H15 — 28 тестов, 0 положительных net EV → NO EDGE FOUND.
- H19 не тестировался (данные появились в конце сессии); MarketDataStream — NOT CONNECTED.
- Не реализовано: TradeDecisionEngine/PortfolioLedger, golden replay, унификация входа/трейлинга, состояния RiskManager.
- Тесты: 154 passed; ruff clean; mypy strict clean (98 файлов).

## Phase 6 — core completion (0.16.0)
- 6A PARTIAL: единое ядро (decision/ledger/SM/adapters) + golden replay PASS; не подключено к PaperLoop/run_backtest.
- 6B PARTIAL: SDK t-tech-investments 1.55.1 (.venv_sdk), MarketDataStream подключён, 7 сообщений last_price (sample parquet).
- 6C NOT STARTED: H19 cross-asset (данные есть).
- Тесты: 159 passed; ruff clean; mypy strict clean (101 файл).

## Phase 6A.1 — backtest integration (0.16.1, PASS)
- `run_backtest` работает на Unified Trading Core (все 5 компонентов), golden replay сохранён.
- 2940 M5: 43 сделки, 5 доборов, комиссия 10 655.67 ₽, net −19 234 ₽, PF 0.233, MaxDD 5.02% → остановка RESTRICTED.
- Полная история (default): 27 сделок, 4 добора, net −18 646 ₽, PF 0.127, остановка RESTRICTED (dd ≥5%).
- Без риск-гейтов: 2542 сделки, 346 доборов, PF 0.249, MaxDD 99.15%.
- 173 passed, ruff clean, mypy clean (102 файла).
- Остаётся: PaperLoop на ядро не переведён.

## Phase 6A.2 / 6A.2.1 — PaperLoop на ядре + финансовая parity (PASS, 0.16.2)
- PaperLoop использует TradeDecisionEngine/PortfolioLedger/PositionStateMachine/RiskStateMachine/PaperFillAdapter.
- Golden Replay: 133/133 филов идентичны, комиссии per-fill и накопленно 8043.64 у обоих, financial_identical = true.
- 58 стоп-выходов: сдвиг метки времени на бар (цены идентичны), lookahead отсутствует.
- Первопричина расхождения 107.75 ₽: сумма Trade.fees включала end_of_data-фил (134-й) — исправлено в отчётности.
- Гейты add_confirm_timeout_min / add_max_distance_atr реализованы в ядре; при None поведение прежнее.
- 194 passed, ruff clean, mypy clean (103).
- Phase 6A.2 принята; следующий шаг — Phase 6A.3.

## Phase 6A.4 — Risk State Machine 2.0 (0.18.0)
- Состояния NORMAL/RESTRICTED/HALT/RECOVERY/EMERGENCY; все активные причины блокировок; lifetime/epoch/daily/weekly метрики.
- Восстановление: cooldown + conditions_ok + attempts + (для просадки) ручное разрешение новой risk epoch; размер ×0.25, доборы запрещены.
- Единые разрешения (allows_entry/add/reduce/exit/stop_update/cancel, effective_size_multiplier, size_cap) во всех контурах.
- Persistence schema 2 (lifetime_peak, epoch, якоря, attempts, restrictions, события), миграция v1, fail-closed при повреждении.
- 3-way risk parity пройдена; стресс-тест: max DD 30.44% → 6.75%, нарушений дневного лимита 47 → 7.
- 251 passed, ruff clean, mypy clean (109). Golden Replay 6A.2/6A.3 без изменений.
- Известные ограничения (6A.3) сохранены в реестре PHASE6A4_RECOVERY_POLICY.md.

## Ограничения
- LIVE не включался, реальные заявки не отправлялись.
- Стриминг котировок в REST недоступен (gRPC) — на этапах 2–8 PAPER работает на polling.
- История IMOEXF ~2.1 года (с 2023-11-15) — ограничение для walk-forward.
- Лимитные заявки в PAPER пока только принимаются/отменяются (матчинг — этап 5).
- ГО/шаг могут меняться — брать из API и перепроверять.

## Следующее действие
Новая гипотеза сигнала (LIVE запрещён до out-of-sample преимущества); при необходимости — веб-дашборд с аутентификацией и кнопками.
