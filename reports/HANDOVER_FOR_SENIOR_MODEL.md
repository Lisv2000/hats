# HATS · IMOEXF — пакет для анализа старшей моделью

**Цель файла**: дать старшей модели полную картину торгового робота HATS (IMOEXF, MOEX) и получить
рекомендации по улучшению: гипотезы сигнала, управление позицией, фильтры, валидация, приоритеты.

**Дата среза**: 2026-12-29. **Режим**: только PAPER/BACKTEST (LIVE физически отключён гейтом).
**Репозиторий**: `C:/Users/Vas/hats_opencode` (Python 3.12, `.venv`, pandas 3.1, pyarrow, pydantic, httpx).

---

## 0. ОБНОВЛЕНИЕ от 2026-12-29 (после отработки замечаний)

**Что исправлено в коде**
- Стоп-выход в PAPER-цикле: срабатывает по low/high бара (не по close) и исполняется **по цене стопа**;
  при открытии бара за стопом — по цене открытия (гэп). Раньше выход был по last close.
- Добавлен выход по противоположному подтверждению M15 (score ≥ 75) — в реплее на 2940 барах не сработал ни разу.
- Сайзинг: полный target считается от `max_trade_risk_pct` (1%), первая половина несёт 0.5% риска (было 0.25%).

**Данные расширены до 3 лет** (было 75 дней): M5 145 387 баров (2023-12-25 … 2026-12-29), M15 51 066, H1 13 405.

**Ревалидация на 3 годах (вывод не изменился)**
- `signal_edge` (48 комбинаций: 2 стороны × 4 горизонта × 6 порогов, издержки 0.05% на круг):
  **0 положительных**; лучший gross +0.0246% (SHORT, 24 бара, порог 90, n=476, t=0.98) — меньше издержек.
  Baseline: mean −0.0006% (3 бара) … −0.0049% (24 бара).
- Бэктест 100/0: default (65/1.5/2) — 1373 сделки, WR 18.35%, **−400 115 ₽**, PF 0.177, maxDD 402 138 ₽;
  80/2.5/4 — −362 447 ₽ (PF 0.571); **85/2.5/4 — 1063 сделки, WR 25.78%, −321 886 ₽, PF 0.627**, maxDD 324 455 ₽;
  85/1.5/4 — −384 249 ₽ (PF 0.546).
- Реплей 2940 баров M15 после исправлений: 76 открытий, 24 добора, 75 выходов;
  циклы с добором **+8 732 ₽** (23), без добора **−23 379 ₽** (52), итог **−14 647 ₽** (equity 385 353).
  (До исправлений на том же окне было −385 ₽: половина размера первого входа и выходы по close завышали результат.)

**Что осталось открытым**: `basis`/`breadth` (нет источника данных), интеграция overnight в цикл,
веб-дашборд с аутентификацией, отсутствие стоп-заявок в paper-брокере (эмулируются в цикле).

Разделы 1–9 ниже — исходная версия пакета (числа 75-дневной выборки); новые числа см. в этом блоке и в
`reports/backtest_full_history.json`, `reports/signal_edge.json`, `reports/paper_replay_m15_3000_v2.json`.

---

## 0.2 PHASE 2 — EDGE DISCOVERY (2026-12-29)

Пакет `src/hats/research/` (features, events, forward_returns, excursion, barrier_analysis,
hypothesis_registry, statistical_tests, cost_model, validation, reports) + `scripts/edge_discovery.py`.

- 12 гипотез (H01–H12) × 2 стороны × 6 горизонтов (1/3/6/12/24/48 баров M5) = 132 теста; вход — open следующего бара;
  издержки: комиссия 0.025%/сторона + слиппедж 1 тик/сторона ≈ 0.098% на круг (спред N/A).
- **Итог: NO EDGE FOUND.** 0 из 132 тестов дают положительный net EV после издержек; лучший —
  H12 SHORT h=24: gross +0.0577% − издержки 0.0875% = net −0.0298%. 53 из 132 имеют gross > 0, но издержки съедают.
- Множественное тестирование: Benjamini–Hochberg (FDR 5%), значимых положительных нет.
- OOS: 2024 (discovery) / 2025 (validation) / 2026 (retro) — положительного net EV нет ни в одном году по лучшим комбинациям.
- Walk-forward (h=24, выбор гипотезы на train → 1 мес тест): train 6 мес — 31 мес, доля положительных 29%,
  средний test net −0.085%/сделку; train 12 мес — 25 мес, 32%, −0.064%/сделку.
- Данные: 48% баров имеют volume_buy+volume_sell == 0 → volume-based гипотезы (H04–H07) ограничены (см. DATA_QUALITY_REPORT).

| Гипотеза | Сторона | Лучший h | n | Gross EV % | Net EV % | t | p_bh | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|---|---|---|---|---|
| H01 | LONG | 1 | 6545 | -0.0044 | -0.0923 | -74.01 | 0 | -0.0901 | -0.0891 | -0.0962 |
| H01 | SHORT | 1 | 5482 | -0.0055 | -0.0927 | -58.84 | 0 | -0.0900 | -0.0904 | -0.0967 |
| H03 | LONG | 1 | 4516 | -0.0084 | -0.0952 | -39.77 | 0 | -0.0931 | -0.0946 | -0.0977 |
| H03 | SHORT | 48 | 5211 | 0.0016 | -0.0857 | -8.08 | 8.87e-16 | -0.0213 | -0.1428 | -0.0907 |
| H04 | LONG | 48 | 6682 | -0.0078 | -0.0948 | -9.76 | 2.44e-22 | -0.0758 | -0.0767 | -0.1249 |
| H04 | SHORT | 1 | 6696 | -0.0106 | -0.0976 | -54.96 | 0 | -0.0903 | -0.1002 | -0.1016 |
| H05 | LONG | 3 | 1345 | 0.0319 | -0.0554 | -9.17 | 6.5e-20 | -0.0634 | -0.0485 | -0.0547 |
| H05 | SHORT | 3 | 983 | 0.0111 | -0.0760 | -9.38 | 8.92e-21 | -0.0600 | -0.0818 | -0.0834 |
| H06 | LONG | 1 | 1059 | -0.0025 | -0.0918 | -41.04 | 0 | nan | -0.0790 | -0.0947 |
| H06 | SHORT | 48 | 1041 | 0.0152 | -0.0742 | -4.57 | 5.34e-06 | nan | -0.0177 | -0.0864 |
| H07 | LONG | 24 | 1348 | 0.0180 | -0.0706 | -12.18 | 6.35e-34 | nan | -0.0902 | -0.0627 |
| H07 | SHORT | 48 | 1091 | 0.0068 | -0.0823 | -7.28 | 4.26e-13 | nan | -0.1728 | -0.0532 |
| H08 | LONG | 1 | 437 | -0.0135 | -0.1002 | -21.86 | 1.77e-105 | -0.1081 | -0.0813 | -0.1067 |
| H08 | SHORT | 24 | 421 | 0.0030 | -0.0840 | -3.48 | 0.000507 | -0.1291 | -0.0906 | -0.0331 |
| H09 | LONG | 1 | 176 | -0.0149 | -0.1020 | -4.89 | 1.15e-06 | 0.0141 | -0.1629 | -0.1068 |
| H09 | SHORT | 1 | 212 | -0.0213 | -0.1075 | -7.06 | 2.14e-12 | -0.1535 | -0.0824 | -0.1059 |
| H10 | LONG | 48 | 1584 | 0.0099 | -0.0762 | -4.68 | 3.17e-06 | 0.0343 | -0.2002 | -0.0753 |
| H10 | SHORT | 48 | 1210 | 0.0447 | -0.0423 | -2.35 | 0.0187 | -0.0449 | -0.0124 | -0.0588 |
| H11 | LONG | 24 | 13138 | 0.0173 | -0.0694 | -19.77 | 1.21e-86 | -0.0318 | -0.0785 | -0.0911 |
| H11 | SHORT | 48 | 15245 | 0.0430 | -0.0438 | -7.64 | 2.78e-14 | -0.0413 | -0.0310 | -0.0557 |
| H12 | LONG | 48 | 7550 | 0.0533 | -0.0333 | -4.71 | 2.78e-06 | -0.0170 | -0.0240 | -0.0547 |
| H12 | SHORT | 24 | 8261 | 0.0577 | -0.0298 | -5.54 | 3.51e-08 | -0.0126 | -0.0191 | -0.0477 |

Отчёты: `EDGE_DISCOVERY_REPORT.md`, `MFE_MAE_REPORT.md`, `REGIME_ANALYSIS_REPORT.md`,
`WALK_FORWARD_REPORT.md`, `HYPOTHESIS_REGISTRY.json`, `EDGE_DISCOVERY_RESULTS.parquet`,
`CORE_AUDIT_REPORT.md`, `BACKTEST_PAPER_PARITY_REPORT.md`, `DATA_QUALITY_REPORT.md`.

---

## 0.3 PHASE 3 — COST-AWARE MULTI-TIMEFRAME EDGE DISCOVERY (2026-12-29)

Коррекции Phase 2:
- **H02**: v1 требовал `ema_slope_atr > 0.1` и `RSI14 < 40` одновременно → 0 событий за 3 года (132 теста вместо 144 = минус H02×2 стороны×6 горизонтов). v2: `trend_h1` + RSI-откат → LONG 7882 / SHORT 8753 события.
- **Volume**: `volume_buy + volume_sell == 0` в 100% баров 2023–2024, 60.6% 2025 и 0% 2026 → объёмные признаки доступны только с 2026 (см. DATA_COVERAGE_REPORT).
- Перекрытие: Phase 3 — жадный отбор неперекрывающихся событий (следующий не раньше i+h); p односторонние (EV>0); block bootstrap по дням и неделям.
- Добавлены H4/D1 (resample из H1): `trend_h4`, `trend_d1`, `h4_range_pos`, `d1_range_pos`, `atr_rank_m15`.
- **H13** (MTF Volatility Expansion) зарегистрирована и протестирована: LONG 784 / SHORT 574 событий; лучший net +0.0058% (SHORT h=288, t=0.03) → нет.

Результаты (13 гипотез × 2 стороны × 12 горизонтов = 312 тестов, неперекрывающиеся, издержки 0.098% на круг):
- 8 из 312 с net > 0; все p_one ≥ 0.15, p_bh = 1.0 → **NO EDGE FOUND**.
- Лучшие: H10 SHORT h=288 (24 ч) net +0.1075% (n=245, t=0.90, p_one 0.18); H10 SHORT h=144 +0.0702%; H03 SHORT h=288 +0.0616%; H08 SHORT h=288 +0.0562%; H11 SHORT h=288 +0.0553%.
- Стоимость-чувствительность (комиссия 0.005–0.025% × слиппедж 0–3 тика) и исполнение (MARKET / LIMIT / MARKETABLE_LIMIT / PARTIAL_FILL / CANCEL_REPLACE) — см. COST_SENSITIVITY_REPORT.md и EXECUTION_MODEL_REPORT.md (сценарные, стакана нет).
- ML (Ridge/Logistic/Quantile; LightGBM недоступен): IC train 0.154 → validation 0.059 → retro 0.044; top-decile net validation 0.0000, retro −0.0451 при baseline −0.086/−0.0996 → **NO EDGE FOUND**.
- Overnight NSO: лучшие net отрицательные; фандинг/дивиденды отсутствуют → сценарная оценка, не полный net EV.

Отчёты: PHASE2_CORRECTION_REPORT.md, DATA_COVERAGE_REPORT.md, COST_SENSITIVITY_REPORT.md, EXECUTION_MODEL_REPORT.md, H12_DEEP_ANALYSIS.md, H13_RESEARCH_REPORT.md, LONG_HORIZON_EDGE_REPORT.md, ML_EDGE_REPORT.md, OVERNIGHT_EDGE_REPORT.md, UPDATED_HYPOTHESIS_REGISTRY.json, PHASE3_RESULTS.parquet, ML_EDGE_RESULTS.parquet, PHASE3_COST_SENSITIVITY.parquet.

---

## 0.4 PHASE 4 — MARKET INTELLIGENCE & FORWARD RESEARCH (2026-12-29)

P0 (аудит ядра):
- **BACKTEST**: дневной 2% / недельный 5% лимиты убытка + DD 10% (halt), **ГО-кэп** (`go_per_contract`, buffer 1.25),
  equity-кривая **mark-to-market** (realised + unrealised); тесты в `tests/test_phase4.py`.
- **PAPER**: в сайзинг передаются `free_margin=equity` и `go_per_contract=instrument.initial_margin_buy`;
  восстановление состояния после рестарта — тест `test_state_recovers_after_restart`.
- **Quantile Regression**: найден дефект IRLS (веса без деления на |residual| → сходилось к OLS); исправлено,
  тест на эмпирическую квантиль (50%/90%), ML пересчитан: IC validation 0.062 / retro 0.064, top-decile −0.018/−0.039 → NO EDGE.
- **Conditional directional baseline**: `PHASE4_RESULTS.parquet` (+`baseline_net_dir`, `excess_vs_baseline`); net > baseline у 108/312;
  лучший H10 SHORT h=288 excess +0.1406 п.п. при t=0.90 → не значимо.
- **Не унифицировано** (открытые пункты): цена входа (движок open[i+1] vs PAPER close сигнального бара), трейлинг (high/low vs close),
  масштабирование (100% vs 50/50 с добором); PAPER-якоря equity без переоценки открытой позиции.

P1 (данные):
- `DATA_SOURCE_REGISTRY.json`: доступно — свечи IMOEXF, свечи IMOEX (не загружено), snapshot стакана и сделок (без истории),
  ISS веса (текущие); **недоступно** — история стакана/спреда, фандинг, дивидендные поправки, история состава индекса.
- `MarketDataRecorder` (`src/hats/market_data/recorder.py`): parquet, event/receive time, lag, dedupe, quality report; read-only; тест.
  Сетевой поллер — TODO.
- H14–H23 — в `HYPOTHESIS_REGISTRY_V4.json`; статусы: DATA AVAILABLE NOT FETCHED (H14, H15, H19), PARTIAL (H17, H20, H23),
  DATA UNAVAILABLE (H16, H18, H21, H22); H23 overnight — сценарно отрицательный.
- `FORWARD_OOS_PROTOCOL.md`: commit (git отсутствует), sha256 данных, признаки, cost model, тест-план, критерии приёмки, cutoff 2026-12-29.

Итог: **NO EDGE FOUND** сохраняется; LIVE заблокирован; торговый риск не увеличивался.


---

## 0.5 PHASE 5 — DATA ACQUISITION & CROSS-MARKET (2026-12-29, commit 0e79c73f)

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


---

## 0.6 PHASE 6 — CORE COMPLETION (2026-12-29, commit 9d9441c9)

| Блок | Статус | Что сделано / чего нет |
|---|---|---|
| 6A Unified core | **PARTIAL** | `TradeDecisionEngine`, `PortfolioLedger`, `PositionStateMachine` (6 состояний), `RiskStateMachine` (NORMAL/RESTRICTED/HALT/EMERGENCY), `HistoricalFillAdapter`/`PaperFillAdapter`, `run_replay`; **golden replay PASS**: одинаковые события + модель исполнения → одинаковые трассы (SHA-256, 3 прогона). НЕ переведены `PaperLoop`/`run_backtest` на новое ядро |
| 6B Stream | **PARTIAL** | SDK `t-tech-investments 1.55.1` в `.venv_sdk` (Py3.12); MarketDataStream read-only подключён, 7 сообщений (last_price sub ack), `MARKET_DATA_SAMPLE.parquet`; постоянный рекордер/мониторинг/автономный запуск — нет |
| 6C H19 | **NOT STARTED** | H19 (cross-asset models A0–A4) не проводился; данные IMOEX/SBER/GAZP/LKOH/BR есть |

- Изменения в ядре: `PortfolioLedger.apply_fill` — единственная точка мутации позиции; исполнение только после FillEvent;
  вход — open следующего бара (не close сигнального); трейлинг применяется после бара, где рассчитан.
- Тесты: 159 passed; ruff clean; mypy strict clean (101 файл).
- NO EDGE FOUND сохраняется; LIVE_GATE закрыт.

## 1. Что просим у старшей модели

1. Оценка **сигнальной части** (score по компонентам): почему на 75 днях M5 нет преимущества после издержек;
   какие компоненты/формулы добавить, заменить, переопределить; нужны ли M5/M15-мультитаймфреймовые фичи.
2. Оценка **управления позицией**: два входа 50/50 (второй по M15 + ход >0.25% + стоп в безубыток), стоп 1.5 ATR,
   трейлинг 2 ATR, cooldown 60 мин. Что улучшить, чтобы минус от первых входов (снятых по стопу до добора) исчез
   или был статистически перекрыт.
3. Оценка **издержек/исполнения**: комиссия 0.025%/сторона, слиппедж 1 тик, стоп-заявки (в PAPER их нет).
4. Какие **фильтры/режимы** (тренд/флэт, время сессии, волатильность, объём, новости) имеют смысл на MOEX-фьючерсе.
5. Какая **схема валидации** достаточна для допуска к LIVE (walk-forward, OOS, число сделок, устойчивость по годам).
6. **Приоритетный план** из 3–5 шагов, которые дадут максимальный прирост.

---

## 2. Инструмент и данные

- **IMOEXF** — вечный фьючерс на индекс IMOEX (MOEX, SPBFUT): FIGI `FUTIMOEXF000`, шаг цены 0.5, стоимость пункта **10 ₽**,
  ГО ≈ 2 170 ₽/контракт, лот 1. Данные: T-Invest REST (свечи 1m/5m/15m/1h с `volumeBuy/volumeSell` как proxy CVD).
- Свечи: `data/candles/IMOEXF_5m.parquet` — **12 677 баров M5** за **2026-10-15 … 2026-12-29** (75 календарных дней, ~2.5 мес.);
  `IMOEXF_15m.parquet` — 4 312 баров. Колонки хранятся строками (`open`, `high`, …), `open_time` ISO UTC.
- Торговые сессии включают вечернюю и субботнюю (выходные окна — гэпы), календарь строится по фактическим барам.
- Издержки: комиссия T-Invest **0.025% за сторону** (0.05% на круг ≈ 5.3 пункта при цене 2 100), слиппедж 1 тик (0.5).

---

## 3. Сигнал: score 0–100 по компонентам

Файл: `src/hats/strategy/scoring.py`. Компоненты считаются как signed strength в [-1..+1] (+ = в пользу LONG):

| Компонент | Формула (кратко) | Вес M5 | Вес M15 |
|---|---|---|---|
| `vwap` | tanh((close − session_VWAP) / ATR14) | 20 | 15 |
| `ema_kama` | tanh((EMA9 − EMA50) / ATR14) | 15 | 25 |
| `cvd` | tanh((CVD − mean60) / (3·std60)); CVD = cum(volume_buy − volume_sell) | 20 | 10 |
| `rvol` | знак(Δclose) · clip((vol/avg20(vol) − 1), 0..2)/2 | 15 | 10 |
| `adx_dmi` | (PDI − MDI)/(PDI + MDI) · clip(ADX,0..25)/25 | 5 | 25 |
| `basis` (опция) | −tanh(z-score базиса за 60) | 15 | 5 |
| `breadth` (опция) | внешний ряд ширины рынка ∈ [−1..1] | 10 | 10 |

Score: `score = Σ(w_i · (s_i+1)/2) / Σ(w_i) · 100` (для SHORT — зеркально: `(1−s_i)/2`).
**Порог входа 65, подтверждения 75.** Обязательные компоненты: `vwap, ema_kama, cvd, rvol, adx_dmi`
(их NaN блокирует сигнал). `basis` и `breadth` — опциональные.

**Важно для анализа**: в данных нет `basis` (нет index-futures пары в источнике) и `breadth` → они выпадают,
веса **ренормируются на 5 обязательных**. Фактически M5: vwap 28.6%, ema_kama 21.4%, cvd 28.6%, rvol 21.4%, adx_dmi 7.1%;
M15: vwap 17.6%, ema_kama 29.4%, cvd 11.8%, rvol 11.8%, adx_dmi 29.4%.
M5-признаки считаются на M5-барах, M15-скор — на M15-барах (закрытых), выравнивание по времени закрытия бара.

---

## 4. Торговый цикл (PAPER)

Файл: `src/hats/app/paper_loop.py` (класс `PaperLoop`), запуск офлайн: `scripts/paper_replay.py`.

Порядок каждого цикла (раз в 5 минут, только закрытые свечи):
1. `get_candles(M5)` → DataFrame → `default_signal_fn`: `long_score`, `short_score`, `ATR14(M5)`.
   Если `entry_timeframe="M15"` — то же самое, но по M15 (score + ATR M15).
2. Позиция из paper-брокера (`store.positions`), equity = starting_equity + Σ realized_pnl, якоря day/week/peak.
3. **Control-файл** `data/control.json`: `state` = RUN/PAUSE/STOP, `allow_long/short/overnight`, `emergency_close`;
   PAUSE/STOP → новые входы запрещены, STOP/emergency при позиции → закрытие по рынку.
4. **Если позиция открыта**:
   - выход по стопу: `last_close ≤ stop` (LONG) / `≥ stop` (SHORT) → MARKET-закрытие, `last_exit = now`;
   - **добор**: `adds_done < max_initial_adds(=1)` и `add_qty > 0` и:
     - `score_m15(side) ≥ 75` (подтверждение M15),
     - ход цены в плюс от средней цены входа **> 0.25%**,
     - PnL после издержек > 0 (используется `profit_pct − 0.05`);
     → MARKET-добор второй половины, затем **стоп переставляется на безубыток**:
       `avg × (1 + 2·0.00025)` для LONG, `avg × (1 − 2·0.00025)` для SHORT (обе комиссии),
       только если новый стоп «уже» текущего; дальше — трейлинг.
     - таймаут 30 мин и лимит дистанции 1.5 ATR из спецификации в цикле **отключены** (ход 0.25% их превышает).
   - иначе: трейлинг `stop = max(stop, close − 2·ATR)` / `min(stop, close + 2·ATR)` (только сужение).
5. **Если позиции нет**:
   - риск-лимиты (`RiskManager.check_limits`): дневной −2%, недельный −5%, просадка от пика −10%, kill switch;
   - cooldown 60 мин после выхода;
   - сигнал: `long_score ≥ 65` (и `allow_long`) или `short_score ≥ 65`; выбирается сторона с большим score;
   - сайзинг: `RiskBudget = equity · 0.5%`, `LossPerContract = 1.5·ATR · point_value(10)`,
     `qty = floor(RiskBudget / LossPerContract)`, потолок 20 контрактов;
   - **вход 50/50**: `plan_scaled_entry(target)` → на вход идёт первая половина (нечётный остаток — во вторую),
     стоп = entry ∓ 1.5·ATR, `opened_at = now`.
6. Overnight-модуль (`hats/overnight/`: score переноса 0–100, гэпы, фандинг, события) реализован, но
   **в цикл не интегрирован**; выход по противоположному M15-подтверждению в цикл тоже не включён.

Ключевой код (сокращённо):
```python
# добор (PaperLoop)
profit_pct = (last_close-avg)/avg*100 * (+1 LONG / −1 SHORT)
dec = evaluate_add(entry_side=side, first_side=side, score_m15=m15_score,
                   pnl_after_costs=profit_pct-0.05, minutes_since_entry=minutes_since,
                   distance_atr=distance_atr, adds_done=adds_done,
                   confirmation_score=75, timeout_min=1e6, max_add_distance_atr=1e9,
                   max_initial_adds=1, profit_pct=profit_pct, min_profit_pct=0.25)
# безубыток
breakeven_stop(side, avg_entry, commission_rate=0.00025)  # avg*(1±0.0005)
```

---

## 5. Бэктест (in-sample, 75 дней M5)

Движок: `src/hats/backtesting/engine.py` — сигнал с бара i−1 → вход по open бара i (без lookahead),
стоп проверяется по low/high бара консервативно, трейлинг — по экстремуму, комиссия 0.025%/сторона + 1 тик,
сайзинг от equity и риска (0.5%), `entry_score` 65, стоп 1.5 ATR, трейлинг 2 ATR, `exit` по противоположному сигналу ≥75.

**Варианты M5/M15-микса (equity 400 000 ₽):**

| Вариант | Сделок | WR % | Net ₽ | Комиссии ₽ | PnL до комиссий ₽ | PF | MaxDD ₽ |
|---|---|---|---|---|---|---|---|
| 100/0 | 1251 | 15.35 | −400 018 | 157 999 | −242 019 | 0.199 | 401 157 |
| 0/100 | 1262 | 15.61 | −399 946 | 157 711 | −242 236 | 0.196 | 401 827 |
| 50/50 | 1210 | 15.12 | −398 170 | 158 528 | −239 642 | 0.192 | 400 051 |
| 70/30 | 1255 | 15.38 | −399 316 | 161 167 | −238 149 | 0.197 | 400 197 |
| 30/70 | 1195 | 15.40 | −397 865 | 160 096 | −237 769 | 0.195 | 399 746 |

По сторонам (100/0): LONG 558 сделок, WR 13.44%, −182 006 ₽, PF 0.24; SHORT 693, WR 16.88%, −218 012 ₽, PF 0.16.

**Walk-forward (5 тест-окон по 10 дней, M5 100/0):** все 5 отрицательные:
−223 676 / −147 760 / −187 928 / −175 328 / −155 085 ₽; PF 0.149–0.322. Устойчивости нет.

**Ablation (удаление компонента из score, M5 100/0):** удаление `vwap` −397 521, `ema_kama` −400 024,
`cvd` −400 010, `rvol` −400 030, `adx_dmi` −400 036, `basis`/`breadth` — без изменений (их нет в данных).
→ Вклад отдельных компонентов в пределах шума.

**Калибровка порогов** (`scripts/calibrate_grid.py`, сетка entry 65–85 × stop 1.5/2.5 × trail 2/3/4):
лучшее in-sample — entry 85 / stop 2.5 / trail 4.0: 190 сделок, WR 22.63%, **−124 790 ₽**, PF 0.505.
Walk-forward с подбором параметров на train (25 дн) → test (10 дн), 5 окон: все минус, сумма **−86 106 ₽**.

**Есть ли информация в сигнале** (`scripts/signal_edge.py`): форвардные доходности после сигнала,
неперекрывающиеся выборки, горизонты 3/6/12/24 бара M5, пороги 65–90, издержки 0.05% на круг.
**48 комбинаций (2 стороны × 4 горизонта × 6 порогов) — ни одной положительной после издержек.**
Лучший gross +0.029% (SHORT, 24 бара, порог 80, t=0.86) < 0.05% издержек. Baseline (все бары):
mean −0.0025% (3 бара) … −0.0202% (24 бара).

**Adaptive review** (`scripts/adaptive_review.py`): SHORT 693 сделки / WR 16.88% / −218 012 ₽ / Sharpe −11.6;
LONG 558 / 13.44% / −182 006 ₽ / Sharpe −7.33. Веса 0.5/0.5 → 0.507/0.493 (наклон минимальный).
Предложение параметров 85/2.5/4.0 → −124 790 ₽; `accepted=false` (база убыточна).

---

## 6. PAPER-реплей (офлайн, реальные M5, старт 400 000 ₽)

`scripts/paper_replay.py <баров> <M5|M15>` — гоняет `PaperLoop` по барам; commission 0.025% + 1 тик слиппеджа.

| Отрезок | Вход | Открытий | Доборов | Выходов | Циклы с добором | Циклы без добора | Итог |
|---|---|---|---|---|---|---|---|
| 2 940 баров (2026-12-11 … 12-29) | M5 | 102 | 19 | 101 | +14 850 ₽ (19) | −27 550 ₽ (82) | **−12 700 ₽** |
| 2 940 баров (2026-12-11 … 12-29) | **M15** | 53 | 19 | 53 | +17 465 ₽ (19) | −17 850 ₽ (34) | **−385 ₽** |
| 1 140 баров (2026-12-22 … 12-29) | M5 | 38 | 6 | 37 | +6 200 ₽ | −10 750 ₽ | −4 550 ₽ |
| 1 140 баров | M15 | 18 | 6 | 18 | +8 150 ₽ | −6 550 ₽ | +1 600 ₽ |

Наблюдение: циклы **после добора** — около нуля или в плюсе (стоп в безубыток + трейлинг), минус идёт
только от первых входов, снятых по стопу до добора. M15-вход режет число сделок вдвое и уменьшает минус.

---

## 7. Ограничения и подозрительные места (для критики)

1. **Score не имеет подтверждённого преимущества** ни в одном варианте (раздел 5).
2. `basis` и `breadth` отсутствуют → фактические веса отличаются от спецификации (ренормировка на 5 обязательных).
3. PAPER-цикл закрывает позицию по **последнему close**, а не по цене стопа; при гэпе фактический
   результат может быть хуже безубытка (стоп-заявок в paper-брокере нет — `get_stop_orders` пуст).
4. Бэктест-движок, наоборот, исполняет стоп **точно по цене стопа** (оптимистично) — расхождение моделей.
5. **Overnight-модуль** (score переноса, гэпы, фандинг, события) и **выход по противоположному M15** в цикл не встроены.
6. Первый вход сайзится как 0.5% риска на полный target, затем делится 50/50 → фактический риск первого входа ≈0.25% equity;
   после добора риск ≈0 (стоп в безубыток).
7. Таймаут 30 мин и лимит дистанции 1.5 ATR отключены в цикле (из спеки), логика добора упрощена.
8. Выборка мала: 75 дней, один инструмент, один период (осень-зима 2026). Нет OOS по годам, нет других фьючерсов.
9. В `PaperBroker` был баг: realized P&L и комиссия не умножались на `point_value` (×10) — исправлено 2026-12-29;
   старые цифры реплеев до фикса были в 10 раз меньше.
10. Нет веб-дашборда с кнопками/аутентификацией (управление через JSON-файл `data/control.json`).
11. Нет учёта гэпов/новостей в цикле; `event_risk`-модуль без календаря событий.

---

## 8. Как воспроизвести

```bash
cd /c/Users/Vas/hats_opencode
.venv/Scripts/python.exe -m pytest -q                       # 131 passed
.venv/Scripts/python.exe -m ruff check src tests scripts    # clean
.venv/Scripts/python.exe -m mypy src tests                  # clean (78 files)
PYTHONPATH=src .venv/Scripts/python.exe scripts/paper_replay.py 3000 M15
PYTHONPATH=src .venv/Scripts/python.exe scripts/paper_replay.py 3000 M5
PYTHONPATH=src .venv/Scripts/python.exe scripts/backtest_variants.py
PYTHONPATH=src .venv/Scripts/python.exe scripts/calibrate_grid.py
PYTHONPATH=src .venv/Scripts/python.exe scripts/signal_edge.py
PYTHONPATH=src .venv/Scripts/python.exe scripts/adaptive_review.py
PYTHONPATH=src .venv/Scripts/python.exe scripts/dashboard.py --now 2026-12-29T05:56:00+00:00
```

Карта исходников: `src/hats/core` (config/models/clock/logging), `storage/store.py` (SQLite WAL),
`broker/paper.py|tbank.py`, `market_data/` (загрузчик, валидатор), `indicators/` (technical, order_flow),
`strategy/` (regime, scoring, strategies, selector), `risk/` (sizing, risk_manager, kill_switch),
`execution/` (stop_manager, reconciliation), `overnight/` (manager, gap_risk, funding, event_risk),
`backtesting/` (engine, fill_simulator, metrics, walk_forward), `adaptive/` (monitor, weights, optimizer, engine),
`app/` (paper_loop, control), `dashboard/`.
Отчёты: `reports/backtest_variants.{md,json}`, `calibration.{md,json}`, `signal_edge.{md,json}`,
`adaptive_review.{md,json}`, `paper_replay*.json`, `dashboard.html`.
Спецификация проекта: `MASTER_PROMPT.md`, `STRATEGY_SPEC.md`, `RISK_POLICY.md`, `ARCHITECTURE.md`, `TEST_PLAN.md`, `ROADMAP.md`.

---

## 9. Вопросы, на которые ждём ответ старшей модели

1. Есть ли на IMOEXF (M5/M15) вообще устойчивый внутридневной эффект, который можно эксплуатировать после
   0.05% издержек? Что проверять первым (гипотезы: открытие/закрытие сессии, VWAP-реверсия, импульс после
   объёмного всплеска, gармоники объёма, лаг с фьючерсом/индексом, компоненты ширины рынка)?
2. Стоит ли пересобрать score: какие веса/пороги/компоненты, нужны ли `basis`/`breadth` (и где их брать), или
   заменить score на обучаемую модель (логит/GBT на фичах), с честной walk-forward-валидацией?
3. Как правильно организовать два входа и безубыток, чтобы «математически не минус» после добора не превращалось
   в минус по стратегии (что делать с первыми входами: меньший риск, стоп в безубыток по +0.25% без добора,
   отмена первых входов, и т.п.)?
4. Какие фильтры режима/времени/волатильности добавить (например, не торговать в первые/последние N минут,
   фильтр по ATR-перцентилю, по ширине спреда, по объёму).
5. Достаточно ли 75 дней для выводов? Какая схема OOS/walk-forward и сколько сделок нужно, чтобы вообще
   принимать решение о LIVE? Что считать критерием допуска?
6. Приоритет 3–5 изменений, которые надо сделать в первую очередь, и что из текущего выбросить.

---

## Приложение A. Ключевые числа (машинночитаемо)

```json
{
  "instrument": "IMOEXF", "point_value": 10, "tick": 0.5, "commission_per_side": 0.00025,
  "data": {"tf": "M5", "bars": 12677, "from": "2026-10-15", "to": "2026-12-29"},
  "backtest_variants_400k": {
    "100/0": {"trades": 1251, "wr": 15.35, "net": -400017.82, "fees": 157999.09, "pf": 0.199},
    "0/100": {"trades": 1262, "wr": 15.61, "net": -399946.12, "fees": 157710.56, "pf": 0.196},
    "50/50": {"trades": 1210, "wr": 15.12, "net": -398169.89, "pf": 0.192},
    "70/30": {"trades": 1255, "wr": 15.38, "net": -399315.70, "pf": 0.197},
    "30/70": {"trades": 1195, "wr": 15.40, "net": -397864.51, "pf": 0.195}
  },
  "walk_forward_test_windows": [-223675.75, -147760.45, -187928.19, -175327.99, -155085.28],
  "calibration_best_in_sample": {"entry": 85, "stop_atr": 2.5, "trail_atr": 4.0, "trades": 190, "wr": 22.63, "net": -124790.49, "pf": 0.505},
  "walk_forward_param_selection_total": -86106.19,
  "signal_edge": {"combinations": 48, "positive_after_costs": 0, "best_gross_pct": 0.029, "best_net_pct": -0.021},
  "paper_replay_2940": {
    "M5_entry": {"opened": 102, "adds": 19, "with_add": 14850, "without_add": -27550, "net": -12700},
    "M15_entry": {"opened": 53, "adds": 19, "with_add": 17465, "without_add": -17850, "net": -385}
  }
}
```

## Приложение B. Формула безубытка (проверка «не минус»)

При стопе ровно по цене `avg·(1+2r)` для LONG:
`gross = (stop − avg)·qty·10 = avg·2r·qty·10`; `fees = avg·qty·10·2r` → `net ≈ 0` (расхождение только округление).
Тест `tests/test_paper_loop.py::test_second_entry_needs_m15_and_breakeven_math` проверяет:
после добора при выходе по стопу `|realized − fees| < 5 ₽`. В реплее циклы с добором в сумме `+17 465 ₽` (19 циклов)
благодаря трейлингу; минус дают только первые входы без добора.

---

## 0.7 PHASE 6A.1 — run_backtest ON UNIFIED CORE (PASS)

- `src/hats/backtesting/engine.py` полностью переведён на ядро: TradeDecisionEngine (entry/add/exit_on_stop/stop_after_add),
  PortfolioLedger (apply_fill — единственная точка изменения денег), PositionStateMachine, RiskStateMachine, HistoricalFillAdapter.
- Вход 50% M5 → добор 50% M15 (confirm_score=75, профит >0.25%) → стоп в безубыток; стоп по low/high, гэп → open; slippage 1 тик.
- Интерфейс: run_backtest += kw-only confirm_long_score/confirm_short_score/kill_switch; BacktestConfig += confirm_score,
  add_min_profit_pct, max_adds; BacktestResult += adds, fills, final_risk_state. Старые скрипты работают без правок.
- Поведенческие изменения: opposite-exit на next open; трейлинг с бара входа; RESTRICTED (dd≥5%) блокирует входы; стоп от close сигнала.
- Практика: 2940 M5 — 43 сделки, 5 доборов, комиссия 10 655.67 ₽, net −19 234 ₽, PF 0.233, MaxDD 5.02%, остановка RESTRICTED;
  полная история — 27 сделок, 4 добора, net −18 646 ₽, PF 0.127, RESTRICTED; без гейтов — 2542 сделки, 346 доборов, PF 0.249, DD 99.15%.
- Тесты 173 passed; ruff clean; mypy clean (102 файла). Отчёт: PHASE6A1_BACKTEST_INTEGRATION.md.
- Ограничение: PaperLoop не переведён на ядро.

---

## 0.8 PHASE 6A.2 / 6A.2.1 — PAPER LOOP ON UNIFIED CORE + FINANCIAL PARITY (PASS)

- `src/hats/app/paper_loop.py` переведён на ядро: entry/add/exit_on_stop/stop_after_add/trail_stop/initial_stop, ledger — единственный источник денег,
  PSM с персистом, RiskStateMachine с якорями, PaperFillAdapter с идемпотентным fill_id; reconcile-блок при расхождении ledger ↔ брокер.
- Golden Replay (1500 баров M5, одинаковые сигналы/M15/as-of/конфиг/slippage 0): 133/133 филов идентичны (action, side, qty, price, fee);
  fees per-fill и cumulative совпадают (8043.64); financial_identical: realized 1029.629, unrealized 350.00, funding 0, cash 392985.989,
  equity 393335.989, used 0, free 393335.989; PSM POSITION_100; 75 state-check, 0 расхождений.
- Первопричина «107.75»: отчёт суммировал Trade.fees по 59 сделкам, включая end_of_data-закрытие (134-й фил, fee 107.75), которого нет у PaperLoop.
  Исправлено разделением fees / fees_including_end_of_data_close; критерии приёмки ужесточены (per-fill комиссии, cumulative, полный финансовый снимок).
- Время: 58 сдвинутых филов — все стоп-выходы, цены идентичны (diff 0), сдвиг ровно 5 мин (метка open у бэктеста, close у бумаги).
  Lookahead нет (стоп до бара, удар по low/high закрытого бара, цена не лучше стопа). Для live требуется реальная стоп-заявка до начала бара.
- Настройки add_confirm_timeout_min / add_max_distance_atr перенесены в ядро (при None — прежнее поведение).
- Тесты: 194 passed; ruff clean; mypy clean (103). Отчёты: PHASE6A2_*, PHASE6A2_1_FINAL_ACCEPTANCE.md. Phase 6A.2 принята.

---

## 0.9 PHASE 6A.3 — LIVE TRADING INTEGRATION (PARTIAL)

- LiveLoop (`src/hats/app/live_loop.py`) использует ядро (entry/add/exit_on_stop/stop_after_add/trail_stop), ledger — единственный источник денег;
  отдельно ведутся OrderTracker (CREATED…FILLED/CANCELLED/REJECTED/UNKNOWN), защитный стоп lifecycle, якоря риска, GO и reconcile-флаг.
- LiveExecutionAdapter: стабильные client_order_id, ack != фил, UNKNOWN при таймауте (повтор запрещён, разрешение через sync по 2 листингам),
  частичные исполнения, отмена после частичного, отклонение; LIVE требует HATS_LIVE_CONFIRM=YES (иначе LiveTradingDisabled).
- Режимы: LIVE_SHADOW (решения, 0 заявок), SANDBOX (mock venue), LIVE (заблокирован). Реальные заявки не отправлялись.
- 3-way parity (1200 баров M5, ГО 2172): 102/102/102 филов идентичны, financials_identical = true, shadow 0 заявок.
- Fault injection: 23 теста; всего 217 passed; ruff clean; mypy clean (107).
- Ограничения (PARTIAL): T-Invest sandbox не использовался; биржевые стоп-заявки не подтверждены (стоп loop-managed);
  нет fills API T-Invest (LIVE закрыт); вариационная маржа/клиринг не моделируются.

Следующий шаг — Phase 6A.4 (политика RESTRICTED/HALT и доработка риск-гейтов).

---

## 0.10 PHASE 6A.4 — RISK STATE MACHINE 2.0 + CONTROLLED RECOVERY

- `src/hats/risk/risk_states.py`: NORMAL/RESTRICTED/HALT/RECOVERY/EMERGENCY; политика лимитов сохранена (2%/5%/10%, dd-триггер 5%);
  все активные restriction-коды; lifetime_peak/epoch-метрики; RiskEvent audit trail; `apply_cash_flow`; `grant_risk_epoch`.
- Recovery: cooldown 60 мин + conditions_ok + attempts<3; для просадки — только ручное разрешение новой epoch (lifetime_peak не сбрасывается);
  вход ×0.25, доборы запрещены, loss budget 1%, выход в NORMAL только по условиям (epoch_dd ≤2.5%, day<1%, ≥30 мин).
- Разрешения централизованы; Backtest/Paper/Live используют allows_entry/allows_add/effective_size_multiplier/size_cap.
- Persist schema 2 + миграция v1 + fail-closed; рестарт не снимает блокировку (restored_block).
- 3-way risk parity: identical; стресс: old DD 30.44%/47 violations vs new 6.75%/7 violations (manual epoch: 27.24%/37, 76 attempts).
- Тесты: 251 passed (34 новых в test_phase6a4_risk_integration.py); ruff clean; mypy clean (109).
- Golden Replay 6A.2 (133/133, 8043.64) и 6A.3 (102/102/102, 6120.97) — без изменений.
- Ограничения 6A.3 сохранены в реестре технических рисков (PHASE6A4_RECOVERY_POLICY.md §5).
