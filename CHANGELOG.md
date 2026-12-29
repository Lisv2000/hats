# Changelog

## 6A.4.1 — независимое исправление parity (база 7590aa6, 2026-12-29)
- Backtest использует UTC-время закрытия свечи для оценки риска и время открытия для оценки после исполнения; trace содержит event_ts и не переоценивает opening fill по будущему close.
- Paper/Live оценивают актуальный риск перед добором, Live — также перед входом; после исполнений проверяются лимиты без повторной попытки автоматического восстановления. Автовосстановление не расходует попытки при действующем дневном/недельном лимите.
- Paper записывает подтверждённые количество, цену и комиссию брокера. При отсутствующем/неполном исполнении блокирует новый риск до сверки. Ошибка котировки после исполнения не препятствует сохранению состояния.
- Parity harness сравнивает одинаковые close/after_fill события по времени; сравнивает реальные fills, деньги, ГО, риск и стопы. Сохранён исходный сценарий, добавлен детерминированный гэп для HALT/RESTRICTED/RECOVERY без изменения лимитов.
- Проверка: 17 целевых тестов passed (включая все 4 ранее падавших); полный pytest — 266 passed, 2 failed из-за отсутствующего pyarrow/fastparquet. Ruff/mypy недоступны в среде независимого аудита. Полноценный бэктест и LIVE не выполнялись.

## 1.0 — спецификация
- Мультитаймфреймовый вход 50/50, Intraday + Overnight, четыре стратегии, T-Invest API, требования к риску, исполнению, тестам и адаптации.
- Числовые параметры предварительные; реальная торговля отключена.

## 0.1.0 — этапы 0 и 1 (2026-12-29)
### Этап 0 — исследование
- Зонд T-Invest REST (`scripts/api_probe.py`, read-only) → `docs/api_probe.json`; заполнен `API_CAPABILITIES.md`.
- ADR-0001 (стек/REST), ADR-0002 (LIVE-гейт), ADR-0003 (данные/интервалы), ADR-0004 (SQLite WAL), ADR-0005 (IMOEXF).
### Этап 1 — инфраструктура
- `hats.core.config`: модели конфигурации, env-оверрайды, хэш версии, fail-closed LIVE-гейт.
- `hats.core.logging`: JSON-логи с редакцией секретов и ротацией.
- `hats.core.models`, `hats.core.clock`: доменные модели (Decimal, UTC) и часы.
- `hats.storage.store`: SQLite WAL, миграции, события/заявки/филлы/позиции/equity/версии конфига.
- `hats.broker.base|paper|tbank`: ABC, PAPER-симулятор, T-Invest REST (read-only; заявки только при LIVE).
- `hats.main`: bootstrap рантайма; smoke-запуск и тесты.
- Тесты: 38 passed, ruff clean, mypy strict clean.

## 0.2.0 — этап 2 (2026-12-29)
- `hats.market_data.historical_loader`: загрузка свечей через брокер + Parquet-кэш `data/candles/<SYMBOL>_<TF>.parquet` (Decimal как строки), докачка/слияние по `open_time`, срез по диапазону.
- `hats.market_data.candle_builder`: `floor_time`, `is_closed`, `aggregate` (1m → 5m/15m/1h/…, OHLCV + volume_buy/sell, признак полноты).
- `hats.market_data.data_validator`: дубли, порядок, OHLC, объёмы, разрывы, `is_stale`.
- `hats.market_data.capability_registry`: DataCapabilityRegistry (OK/MISSING/STALE/DEGRADED), `require()` блокирует сигналы при отсутствии обязательных данных.
- `scripts/fetch_history.py`: реальная загрузка IMOEXF M5/M15/H1 за 10 дней с валидацией.
- Проверка на реальных данных (29.12.2026): M5 1670 баров, M15 569, H1 151; ok=True, дублей 0; разрывы = ночные/выходные паузы сессий (430 мин ночь, 720–900 мин выходные).
- Тесты: 44 passed; ruff clean; mypy strict clean (29 файлов).

## 0.3.0 — этап 3, часть 1 (2026-12-29)
- `hats.indicators.technical`: SMA/EMA, ATR (Wilder), RSI (Wilder), ADX/DMI (Wilder), MACD, Bollinger + Width, Keltner, Donchian (исключает сигнальную свечу), Choppiness, KAMA, ROC, Momentum, Stochastic RSI, VWAP (сброс по сессии), Anchored VWAP, CVD proxy (volume_buy−volume_sell), RVOL, Volume Profile (POC/VAH/VAL).
- Тесты формул: `tests/test_indicators.py` (граничные значения, совпадение с ewm, сброс VWAP, исключение текущего бара в Donchian и т.д.). Всего 56 passed; ruff clean; mypy strict clean (32 файла).
- Осталось по этапу 3: SuperTrend, Order Book Imbalance, Basis/Z-score, Market Breadth, Weighted Index Momentum, Lead-Lag, Delta OI, Funding — требуют внешних источников (стакан/IMOEX ISS/фандинг).

## 0.3.1 — этап 3 завершён (2026-12-29)
- Добавлены: `supertrend` (line/direction), `order_book_imbalance` (нормированный дисбаланс стакана), intermarket-модуль: `basis_spread`, `basis_zscore`, `weighted_momentum`, `breadth_ratio`, `pct_above_ma`, `lead_lag`, `delta_oi`, `funding_rate_pct`.
- Проверено: свечи индекса IMOEX доступны через T-Invest (figi `BBG00KDWPPW2`, 188 M5-баров за сутки) → basis считается из одного источника.
- Тесты: 63 passed; ruff clean; mypy strict clean (35 файлов).

## 0.4.0 — этап 4 (2026-12-29)
- `hats.strategy.regime`: MarketRegime (TREND_UP/TREND_DOWN/RANGE/BREAKOUT/HIGH_VOLATILITY/LOW_LIQUIDITY/TRANSITION/UNKNOWN) + гистерезис `min_duration`.
- `hats.strategy.scoring`: веса M5/M15 по STRATEGY_SPEC, `component_signals` (vwap, ema_kama, cvd, rvol, adx_dmi, basis, breadth), `score_series`/`score_row` 0–100; обязательные компоненты блокируют сигнал, опциональные исключаются с ренормировкой весов; пороги 65/75.
- `hats.strategy.strategies`: 4 триггера (trend_following, mean_reversion, volatility_breakout, intermarket).
- `hats.strategy.selector`: план входа 50/50 (`plan_scaled_entry`, нечётный остаток во вторую часть, target<2 → пропуск), `evaluate_add` (M15≥75, таймаут 30 мин, профит после издержек, ≤1.5 ATR, один добор), `opposite_confirmation`.
- Тесты: 83 passed; ruff clean; mypy strict clean (42 файла).

## 0.5.0 — этап 5 (2026-12-29)
- `hats.risk.sizing`: `calculate_position_size` (RiskBudget/LossPerContract, кэпы по ГО×1.25, ликвидности, max qty), `risk_amount`, `risk_pct_of_equity`.
- `hats.risk.risk_manager`: `RiskLimits` (из RiskConfig), `RiskState` (дневной/недельный убыток, drawdown), `RiskManager.check_limits`, `check_trade_risk`, `size_position` (первый вход 0.5% vs полный 1%), `verify_total_risk` после добора.
- `hats.risk.kill_switch.KillSwitch`: блокировка нового риска.
- `hats.execution.stop_manager`: `initial_stop` (1.5 ATR), `trailing_stop` (2 ATR, только сужение), `stop_distance`, `risk_per_contract`.
- `hats.execution.reconciliation`: `reconcile_positions`, `reconcile_orders`, `is_reconciled`.
- Тесты: 98 passed; ruff clean; mypy strict clean (51 файл).

## 0.6.0 — этап 6 (2026-12-29)
- `hats.overnight.manager`: `compute_overnight_score` (веса H1 20, H4 15, D1 10, ADX H1 10, профит 10, CVD 10, фандинг 10, события 10, волатильность 5), `decide_overnight` (<60 close, 60–79 ≤50% цели, ≥80 сохранить объём, без увеличения).
- `hats.overnight.gap_risk`: `gap_pct`, `gap_stats` (n/mean/std/p95/worst), `gap_stress_loss`, `is_critical_gap`.
- `hats.overnight.funding`: `funding_cost`, `funding_decision_ok` (≤10% риск-бюджета).
- `hats.overnight.event_risk`: `EventRisk`, `EventWindow`, `has_critical_event`.
- Тесты: 104 passed; ruff clean; mypy strict clean (57 файлов).
- Не сделано: дивидендный анализатор и источник календаря событий (нет данных в T-Invest; ISS — отдельная задача), ежедневное подтверждение многодневного удержания и восстановление 50→100% после открытия (этап 8).

## 0.7.0 — этап 7, часть 1 (2026-12-29)
- `hats.backtesting.fill_simulator.CostModel`: комиссия 0.025%/сторона + проскальзывание 1 тик.
- `hats.backtesting.engine.run_backtest`: событийный движок по закрытым барам; сигнал с бара i−1 → вход по open бара i (без lookahead); стоп 1.5 ATR (консервативно по low/high), трейлинг 2 ATR только в сторону сужения, выход по противоположному подтверждению; сайзинг от equity/риска.
- `hats.backtesting.metrics.compute_metrics`: trades, win rate, PF, max DD, avg win/loss, expectancy, total return.
- `scripts/backtest_demo.py` — первый прогон на реальных M5 IMOEXF (75 дней, 12 677 баров, 15.10–29.12.2026).
- Демо-результат: 1251 сделка, WR 15.35%, net −400 018 ₽ (PF 0.20, DD 401 157 ₽) — сырые гипотезные параметры, не валидровано; нужна калибровка и walk-forward.
- Тесты: 109 passed; ruff clean; mypy strict clean (62 файла).
- Осталось по этапу 7: walk-forward, сравнительные варианты M5/M15 100/0, 0/100, 50/50, 70/30, 30/70, ablation и отчёты.

## 0.7.1 — этап 7 завершён (2026-12-29)
- `hats.backtesting.walk_forward`: `make_walk_forward_windows`, `align_higher_tf_series` (только закрытые старшие бары), `combine_scores`.
- `scripts/backtest_variants.py`: сравнение M5/M15 (100/0, 0/100, 50/50, 70/30, 30/70), walk-forward (5 тест-окон по 10 дней), ablation 7 компонентов, разбивка LONG/SHORT; отчёты `reports/backtest_variants.{json,md}`.
- Результат (in-sample, гипотезные параметры): все 5 вариантов ≈ −398…−400 тыс. ₽ (equity 400k), 1195–1262 сделки, WR 15.1–15.6%, PF 0.19–0.20. Pre-fee PnL ≈ −242 тыс. ₽, комиссии ≈ 158 тыс. ₽ → минус не только из-за издержек.
- Walk-forward: 5/5 тест-окон отрицательные (−148…−224 тыс. ₽).
- Ablation: удаление basis/breadth не меняет результат (эти необязательные компоненты отсутствуют в данных и исключаются с ренормировкой весов); остальные компоненты влияют слабо.
- Тесты: 114 passed; ruff clean; mypy strict clean (64 файла).

## 0.7.2 — калибровка и проверка сигнала (2026-12-29)
- `scripts/calibrate_grid.py`: сетка entry_score (65–85) × stop_atr (1.5/2.5) × trail_atr (2/3/4) + walk-forward с подбором параметров на train-окне.
  - Лучшее in-sample: entry 85 / stop 2.5 / trail 4.0 → 190 сделок, WR 22.63%, net −124 790 ₽, PF 0.505.
  - Walk-forward (train 25 дн → test 10 дн, 5 окон): все 5 отрицательные, сумма по тест-окнам −86 106 ₽.
- `scripts/signal_edge.py`: форвардные доходности после сигнала (неперекрывающиеся выборки, горизонты 3/6/12/24 бара, пороги 65–90, издержки 0.05% на круг). 48 комбинаций — **ни одна не положительна после издержек**; лучший gross +0.029% (SHORT, 24 бара, порог 80, t=0.86) < 0.05% издержек.
- Вывод: score-сигнал не несёт извлекаемого преимущества на 75 днях M5; калибровка порогов не спасает.

## 0.8.0 — этап 8, PAPER-цикл (2026-12-29)
- `hats.app.paper_loop.PaperLoop`: закрытые M5 → `default_signal_fn` (score + ATR) → RiskManager (limits/sizing с ГО-кэпом) → PAPER-ордер → стоп 1.5 ATR + трейлинг 2 ATR → выход по стопу; cooldown 60 мин; JSON-состояние (стоп, дневной/недельный якорь equity, пик, last_exit) переживает рестарт; любое исключение в цикле → kill switch (fail-closed).
- `scripts/paper_replay.py`: офлайн-реплей 540 баров M5 (25–29.12.2026) через реальный `default_signal_fn`: 20 открытий, 19 стоп-выходов, 196 циклов cooldown, 74 «нет сигнала»; realized −810 ₽ (equity 399 190 из 400 000).
- Тесты: 116 passed; ruff clean; mypy strict clean (67 файлов).
- Не сделано: SANDBOX-брокер, восстановление 50→100% после открытия, интеграция overnight-решения в цикл.

## 0.8.1 — добор по прибыли и безубыток (2026-12-29)
- Вход теперь делится 50/50: `plan_scaled_entry` → на вход идёт первая часть (`first`), вторая — добором.
- `selector.evaluate_profit_add`: добор разрешён, только если движение цены в плюс от средней цены входа **строго > 0.25%** (`LoopSettings.add_min_profit_pct`) и `adds_done < max_initial_adds`.
- `execution.stop_manager.breakeven_stop`: стоп в безубыток = средняя цена × (1 + 2×0.025%) для LONG / × (1 − 2×0.025%) для SHORT — покрывает обе комиссии. После добора стоп ставится на безубыток (только если это сужает стоп), дальше работает трейлинг.
- `evaluate_add` (M15-вариант) получил опциональные `profit_pct`/`min_profit_pct` — то же условие 0.25%.
- PaperLoop: состояние хранит `target_qty` и `adds_done`; после выхода сбрасываются. Order: entry→`add-*`→`exit-*`.
- Тесты: 119 passed; ruff clean; mypy strict clean (67 файлов).
- Офлайн-реплей 1140 баров M5 (22–29.12.2026): 38 открытий, **7 доборов**, 37 стоп-выходов, realized −400 ₽ (equity 399 600).

## 0.9.0 — этап 9, дашборд и управление (2026-12-29)
- `hats.dashboard.report`: `collect(store, loop_state, now, ...)` → `DashboardData` (equity-точки, позиции, последние филлы, риск-карточки, свежесть), `render_html` — один самодостаточный HTML (inline CSS + SVG equity, карточки equity/day/week/drawdown, таблицы позиций и сделок, стоп, доборы).
- `scripts/dashboard.py`: собирает `reports/dashboard.html` из `data/paper_replay.sqlite` + `paper_replay_state.json`; `--now` для проверки свежести (STALE > 10 мин).
- `hats.app.control`: `ControlFile` (JSON) — `state` RUN/PAUSE/STOP, `allow_long/allow_short/allow_overnight`, `emergency_close`; некорректные значения → PAUSE (fail-closed). PaperLoop читает файл каждый цикл: PAUSE/STOP блокируют входы, STOP/emergency_close закрывают позицию по рынку, emergency_close держит входы закрытыми до сброса.
- PaperLoop пишет equity в store каждый цикл (`store.add_equity`) — основа графика и лимитов.
- Тесты: 125 passed; ruff clean; mypy strict clean (72 файла).
- Реплей 800 баров: 25 открытий, 3 добора, 24 стоп-выхода, realized −160 ₽; дашборд `reports/dashboard.html` (740 equity-точек, status OK).
- Не сделано: веб-сервер с аутентификацией (Streamlit/FastAPI) и кнопки в браузере — управление через JSON-файл.

## 0.10.0 — этап 10, Adaptive Engine (2026-12-29)
- `hats.adaptive.performance_monitor`: `summarize`/`monitor`/`recent_stats` — n, WR, net, PF, expectancy, maxDD, Sharpe по группам сделок.
- `hats.adaptive.strategy_weights.blend_weights`: наклон весов по Sharpe-подобной оценке (learning_rate), floor 5%, потолок 60% с water-filling перераспределением, нормировка в 1; при малом числе сделок вес не меняется.
- `hats.adaptive.parameter_optimizer`: `ParamSet`, `evaluate_params`, `optimize` — грид на train-срезе, порог `min_trades`, гардрейл `min_improvement_pct`; `accepted=False`, если база убыточна (не «принимает» убыточный конфиг).
- `hats.adaptive.engine.AdaptiveEngine`: `review()` (статистика + веса), `suggest_params()`; `live_applied` всегда False, авто-применение только при флаге `auto_apply_live_parameters` (в конфиге false).
- `scripts/adaptive_review.py` → `reports/adaptive_review.{json,md}`: на 12 677 барах M5 — SHORT 693 сделки, WR 16.88%, −218 011 ₽; LONG 558, WR 13.44%, −182 006 ₽; веса 0.5/0.5 → 0.507/0.493; лучшее предложение 85/2.5/4.0 → −124 790 ₽ vs текущее −400 018 ₽, accepted=false.
- Тесты: 129 passed; ruff clean; mypy strict clean (78 файлов).

## 0.8.2 — второй вход строго по сигналу M15 + исправление paper-учёта (2026-12-29)
- Второй вход теперь требует сигнала M15: `PaperLoop._m15_score` (закрытые M15-бары, `WEIGHTS_M15`, порог `scaling.confirmation_score`=75) + движение цены в плюс > 0.25% (`add_min_profit_pct`) + `adds_done < max_initial_adds`. В `evaluate_add` передаются `score_m15`, `profit_pct`, `pnl_after_costs = profit_pct − 0.05`.
- Таймаут 30 мин и лимит дистанции 1.5 ATR из спеки в цикле отключены (`LoopSettings.add_confirm_timeout_min=None`, `add_max_distance_atr=None`): ход 0.25% обычно больше 1.5 ATR и блокировал бы добор.
- Состояние хранит `opened_at`; M15-свечи в реплее ресемплируются из M5 (`_to_m15`).
- **Баг paper-учёта**: `PaperBroker._apply_fill` не умножал realized P&L и комиссию на `point_value` (P&L и издержки были в 10 раз меньше для IMOEXF). Исправлено; тесты брокера обновлены (комиссия 10.84, realized 90/80).
- Тесты: 130 passed; ruff clean; mypy strict clean (78 файлов).
- Реплей 1140 баров M5 (22–29.12.2026): 38 открытий, 6 доборов, 37 выходов по стопу. Циклы с добором: 6, сумма +6 200 ₽ (трейлинг фиксирует прибыль, минимум ~0); без добора (первый вход снят по стопу): 31, −10 750 ₽; итого −4 550 ₽.

## 0.8.3 — первый вход по M15 (тестовый режим) (2026-12-29)
- `LoopSettings.entry_timeframe` ("M5" | "M15"): при "M15" первый вход идёт по M15-сигналу (`WEIGHTS_M15`, порог `entry_score`=65) и стоп/трейлинг считаются от ATR(M15); второй вход по-прежнему требует M15 ≥75 + ход > 0.25% + стоп в безубыток.
- `PaperLoop._m15_snapshot` — M15 scores + M15 ATR по закрытым M15-барам; реплей умеет `scripts/paper_replay.py <bars> M15`.
- Реплей 3000 баров M5 (12–29.12.2026): M15-вход — 53 открытия, 19 доборов, 53 выхода: с добором +17 465 ₽, без добора −17 850 ₽, итог −385 ₽. M5-вход на том же отрезке: 101 открытие, 19 доборов, итог −12 700 ₽ (с добором +14 850, без −27 550).
- Реплей 1140 баров: M15-вход 18 открытий / 6 доборов / итог +1 600 ₽ (M5-вход: 38 / 6 / −4 550 ₽).
- Тесты: 131 passed; ruff clean; mypy strict clean (78 файлов).

## 0.8.4 — отработаны замечания пакета для старшей модели (2026-12-29)
- Стоп-выход: теперь срабатывает по low/high бара, а не по close, и исполняется **по цене стопа** (при гэп-открытии за стопом — по open). `_close_position(..., price=...)`.
- Выход по противоположному подтверждению M15 (≥75) добавлен в цикл (`exit_on_opposite_m15`, по умолчанию True); в реплее на 2940 барах ни разу не сработал.
- Сайзинг: полный target считается от `max_trade_risk_pct` (1%), поэтому первая половина несёт 0.5% риска (раньше 0.25%).
- Данные расширены до **3 лет**: 145 387 баров M5 (2023-12-25 … 2026-12-29), 51 066 M15, 13 405 H1.
- Ревалидация на 3 годах: `signal_edge` — 48 комбинаций, 0 положительных (лучший gross +0.0246%, SHORT 24 бара порог 90, t=0.98); бэктест 100/0 default: 1373 сделки, WR 18.35%, **−400 115 ₽**, PF 0.177; лучший из калиброванных 85/2.5/4: 1063 сделки, WR 25.78%, −321 886 ₽, PF 0.627.
- Реплей 2940 баров M15 после исправлений: 76 открытий, 24 добора, 75 выходов; циклы с добором +8 732 ₽ (23), без добора −23 379 ₽ (52), итог −14 647 ₽.
- Тесты: 131 passed; ruff clean; mypy strict clean (78 файлов).

## 0.12.0 — HATS 2.0 Phase 2: P0 аудит + Edge Discovery (2026-12-29)
- P0: `_size` без форсированного 1 лота; `BacktestConfig.max_drawdown_pct=10.0` + `BacktestResult.halted`;
  доказана причина >100% просадки (нет портфельного стопа в движке + min 1 лот); лимит 10% останавливает входы (25 сделок, −10.08%).
- `TradingMode` += RESEARCH, PORTFOLIO (не-LIVE); тесты lookahead, паритета издержек, режимов.
- `src/hats/research/`: features, events, forward_returns, excursion, barrier_analysis, hypothesis_registry,
  statistical_tests, cost_model, validation, reports; `scripts/edge_discovery.py`.
- 12 гипотез × 2 стороны × 6 горизонтов = 132 теста на 3 годах; **NO EDGE FOUND** (0 положительных net EV).
- Отчёты: CORE_AUDIT_REPORT, BACKTEST_PAPER_PARITY_REPORT, DATA_QUALITY_REPORT, EDGE_DISCOVERY_REPORT,
  HYPOTHESIS_REGISTRY.json, MFE_MAE_REPORT, REGIME_ANALYSIS_REPORT, WALK_FORWARD_REPORT,
  EDGE_DISCOVERY_RESULTS.parquet; HANDOVER обновлён (раздел 0.2).
- Тесты: 144 passed; ruff clean; mypy strict clean (91 файл).

## 0.13.0 — HATS Phase 3: cost-aware MTF edge discovery (2026-12-29)
- P0-коррекции: H02 v2 (trend_h1+RSI), H13 добавлена; объяснение 132 vs 144; volume-нули по годам (2023–2024 100%, 2025 60.6%, 2026 0%);
  неперекрывающиеся события, односторонние p, day/week block bootstrap; H4/D1 признаки (`trend_h4`, `trend_d1`, `h4_range_pos`, `d1_range_pos`, `atr_rank_m15`).
- 312 тестов (13×2×12 горизонтов: 1/3/6/12/24/48 баров, 6/8/12/24 ч, EOS, NSO): 8 с net>0, все p_one≥0.15, p_bh=1.0 → **NO EDGE FOUND**.
- Cost sensitivity (0.005–0.025% × 0–3 тика) и execution-сценарии (MARKET/LIMIT/MARKETABLE_LIMIT/PARTIAL_FILL/CANCEL_REPLACE) — отчёты.
- ML: `hats.research.ml` (Ridge/Logistic/Quantile через numpy; LightGBM недоступен), `scripts/ml_edge.py`; top-decile net на validation 0.0000, retro −0.0451.
- Отчёты: PHASE2_CORRECTION_REPORT, DATA_COVERAGE_REPORT, COST_SENSITIVITY_REPORT, EXECUTION_MODEL_REPORT, H12_DEEP_ANALYSIS,
  H13_RESEARCH_REPORT, LONG_HORIZON_EDGE_REPORT, ML_EDGE_REPORT, OVERNIGHT_EDGE_REPORT, UPDATED_HYPOTHESIS_REGISTRY.json,
  PHASE3_RESULTS.parquet, ML_EDGE_RESULTS.parquet, PHASE3_COST_SENSITIVITY.parquet; HANDOVER обновлён (раздел 0.3).
- Тесты: 146 passed; ruff clean; mypy strict clean (94 файла).

## 0.14.0 — Phase 4: market intelligence & forward research (2026-12-29)
- P0: дневные/недельные лимиты и ГО-кэп в бэктесте, mark-to-market equity, ГО в PAPER, тест восстановления состояния,
  аудит и фикс Quantile Regression (IRLS-веса), conditional directional baseline (`PHASE4_RESULTS.parquet`).
- P1: `MarketDataRecorder` (parquet, event/receive time, lag, dedupe, quality report), `DATA_SOURCE_REGISTRY.json`,
  H14–H23 (HYPOTHESIS_REGISTRY_V4.json), FORWARD_OOS_PROTOCOL.md, MARKET_DATA_ARCHITECTURE.md, отчёты CROSS_MARKET/MICROSTRUCTURE/
  FUNDING/SMART_EXECUTION.
- Итог: NO EDGE FOUND; LIVE заблокирован. Тесты: 151 passed; ruff clean; mypy strict clean (96 файлов).

## 0.15.0 — Phase 5: data acquisition & cross-market (2026-12-29)
- Git инициализирован, .gitignore, MANIFEST.json (sha256), коммит Phase 4.
- Загружено: IMOEX M5 87 985 / M15 29 953 / H1 7 921 (2024-02-13..2026-12-29); SBER/GAZP/LKOH M5 (~85–87 тыс. каждый, с 2025-11-24);
  BR M5 9 600; MIX, IMOEXDIV, SI, CNY, RTS — NOT FOUND по тикеру.
- `hats.market_data.cross_market` (as-of join, staleness, контракт-ролл) + тесты; CROSS_MARKET_DATA.parquet.
- H14/H15: 28 тестов, 0 положительных net EV → NO EDGE FOUND; H19 — DATA UNAVAILABLE (данные SBER/GAZP/LKOH/BR есть, тест не проведён).
- MarketDataStream: NOT CONNECTED (нужен gRPC-клиент); отчёты Phase 5 записаны; HANDOVER 0.5.
- Тесты: 154 passed; ruff clean; mypy strict clean (98 файлов).

## 0.16.0 — Phase 6: core completion (2026-12-29)
- 6A PARTIAL: `hats.core.trading_core` (TradeDecisionEngine, PortfolioLedger, PositionStateMachine, RiskStateMachine,
  HistoricalFillAdapter, PaperFillAdapter) + `hats.core.replay`; golden replay PASS (identical trace hash, 3 runs);
  PaperLoop/run_backtest ещё не переведены на ядро.
- 6B PARTIAL: SDK t-tech-investments 1.55.1 в .venv_sdk (Python 3.12), MarketDataStream read-only подключён,
  7 сообщений (last_price ack) → MARKET_DATA_SAMPLE.parquet; непрерывного рекордера/мониторинга нет.
- 6C NOT STARTED (H19, модели A0–A4).
- Тесты: 159 passed; ruff clean; mypy strict clean (101 файл).

## 0.16.1 — Phase 6A.1: run_backtest on Unified Trading Core
- `run_backtest` переведён на TradeDecisionEngine / PortfolioLedger / PositionStateMachine / RiskStateMachine /
  HistoricalFillAdapter; собственная торговая логика удалена; `_size` делегирует `TradeDecisionEngine.size_target`.
- Вход 50% + добор 50% (M15 confirm), безубыток после добора, стоп по low/high (гэп → open), slippage 1 тик.
- `BacktestConfig` += confirm_score, add_min_profit_pct, max_adds; `BacktestResult` += adds, fills, final_risk_state;
  `run_backtest` += keyword-only confirm_long_score / confirm_short_score / kill_switch.
- 14 интеграционных тестов (tests/test_phase6a1_integration.py); 173 passed, ruff clean, mypy clean (102 файла).
- Отчёт: reports/PHASE6A1_BACKTEST_INTEGRATION.md, PHASE6A1_BACKTEST_RESULTS.json.

## 0.16.2 — Phase 6A.2 / 6A.2.1: PaperLoop on Unified Trading Core + financial parity (PASS)
- PaperLoop переведён на ядро (TradeDecisionEngine, PortfolioLedger, PositionStateMachine, RiskStateMachine, PaperFillAdapter);
  собственная торговая логика удалена; ledger/psm/stop/якоря риска персистятся (schema 2); reconcile-блок при расхождении с брокером.
- Ядро: `PortfolioLedger.financials()`, `to_dict/restore`, `target_qty` в PSM, `cooldown_minutes`,
  gates `add_confirm_timeout_min`/`add_max_distance_atr` (не игнорируются), `initial_stop`/`trail_stop`, корректный знак слиппеджа на выходе.
- Golden Replay parity: 133/133 заполнений идентичны; per-fill и накопленные комиссии совпадают (8043.64);
  realized/unrealized/funding/cash/equity/used_margin/free_margin совпадают; 58 стоп-выходов со сдвигом метки времени на бар (цены идентичны).
- Первопричина расхождения 107.75 ₽ — агрегация в отчёте (end_of_data фил бэктеста), исправлено разделением величин.
- Тесты: 194 passed (21 в test_phase6a2_paper_integration.py), ruff clean, mypy clean (103 файла).
- Отчёты: PHASE6A2_PAPER_INTEGRATION.md, PHASE6A2_PARITY_RESULTS.json, PHASE6A2_RISK_STATE_AUDIT.md, PHASE6A2_1_FINAL_ACCEPTANCE.md.

## 0.17.0 — Phase 6A.3: Live trading integration (PARTIAL: mock venue verified, T-Invest sandbox not run)
- `src/hats/execution/order_state.py`: OrderState (CREATED/SUBMITTING/ACKNOWLEDGED/PARTIALLY_FILLED/FILLED/CANCEL_PENDING/CANCELLED/REJECTED/UNKNOWN),
  OrderTracker: валидация переходов, идемпотентные филы, revert_cancel, сериализация.
- `src/hats/execution/live_adapter.py`: LiveExecutionAdapter (stable client_order_id, ack != fill, UNKNOWN по таймауту без ретрая,
  sync, cancel, частичные филы), ExecutionMode (LIVE_SHADOW/SANDBOX/LIVE), fail-closed LIVE-гейт (HATS_LIVE_CONFIRM).
- `src/hats/app/live_loop.py`: LiveLoop на Unified Trading Core (без своей торговой логики), защитный стоп lifecycle,
  гейты ГО/свежести/unresolved/reconcile, атомарный persist schema 3, tick-stop.
- `scripts/phase6a3_check.py`: 3-way parity Backtest/Paper/Live(SANDBOX): 102/102/102 филов идентичны, финансы совпадают,
  LIVE_SHADOW отправил 0 заявок.
- `tests/test_phase6a3_live_integration.py`: 23 теста (order state machine + fault injection).
- pytest 217 passed; ruff clean; mypy clean (107 файлов).
- Ограничения: T-Invest sandbox не проверялся, биржевые стоп-заявки не подтверждены, fills API T-Invest отсутствует.

## 0.18.0 — Phase 6A.4: Risk State Machine 2.0 with controlled recovery
- `src/hats/risk/risk_states.py`: состояния NORMAL/RESTRICTED/HALT/RECOVERY/EMERGENCY, RiskPolicy (лимиты + recovery),
  независимые метрики (lifetime_peak/epoch/daily/weekly, *_since, recovery_attempts), все активные restriction-коды,
  RiskEvent (audit trail) + add_listener, `apply_cash_flow`, `grant_risk_epoch`, `request_recovery`,
  `clear_emergency`, разрешения allows_entry/add/reduce/exit/stop_update/cancel, effective_size_multiplier, size_cap,
  persistence schema 2 + миграция v1 + fail-closed при повреждении.
- Интеграция: trading_core (re-export), engine (ts, recovery, allows_entry/add, size_multiplier/size_cap),
  paper_loop и live_loop (restriction-aware, recovery, персист risk, ручной clear_emergency, size_cap).
- scripts/phase6a4_check.py: 3-way risk parity (одинаковые состояния/разрешения/множители/рестарт) + стресс-тест
  старая/новая политика (max DD 30.44% → 6.75%, нарушений лимита 47 → 7).
- tests/test_phase6a4_risk_integration.py: 34 теста; всего 251 passed; ruff/mypy clean (109 файлов).
- Golden Replay 6A.2 (133/133, 8043.64) и 6A.3 (102/102/102, 6120.97) воспроизведены без изменений.
