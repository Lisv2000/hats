# PHASE 6A.1 — BACKTEST INTEGRATION REPORT

**Статус: PASS.** `run_backtest` переведён на Unified Trading Core (исходный commit 3ec7369).
Торговая логика в `engine.py` удалена: решения, сайзинг, деньги, состояния позиции и риска, исполнение —
только через компоненты ядра. Отрицательный результат ожидаем: NO EDGE FOUND сохраняется, LIVE_GATE закрыт.

## 1. Доказательства фактической интеграции

Файл `src/hats/backtesting/engine.py` (300 строк, 47 обращений к ядру):

| Компонент | Использование в run_backtest |
|---|---|
| TradeDecisionEngine | `engine.entry()` — первый вход 50%; `engine.add()` — добор 50%; `engine.exit_on_stop()` — выход по стопу; `engine.stop_after_add()` — безубыток; `_size()` делегирует `engine.size_target()` |
| PortfolioLedger | `ledger.apply_fill()` — **единственная** точка изменения позиции и денег; `ledger.equity()`, `ledger.free_margin()`, `ledger.avg_price`, `ledger.qty` |
| PositionStateMachine | `psm.on_decision()`, `psm.on_fill()`, `psm.state`, `psm.adds_done` (FLAT → ENTRY_PENDING → POSITION_50 → ADD_PENDING → POSITION_100 → EXIT_PENDING → FLAT) |
| RiskStateMachine | `risk.evaluate()` на каждом закрытии бара (equity mtm, peak, day/week anchors, emergency), `risk.allows_new_risk()` |
| HistoricalFillAdapter | `adapter.fill()` — исполнение на открытии следующего бара (+1 тик slippage); `adapter.fill_at()` — стоп/гэп/end_of_data |

Собственной логики входа, размера позиции, стопа или учёта PnL в engine.py не осталось
(`_size` — тонкая обёртка над `TradeDecisionEngine.size_target`, сохранена для старых тестов).
Ядро также покрыто golden replay (6A): одинаковые события → одинаковые трассы.

## 2. Изменения интерфейсов (обратная совместимость)

- `run_backtest(df, long_score, short_score, atr_series, cfg)` — вызов без изменений; добавлены
  keyword-only `confirm_long_score`, `confirm_short_score`, `kill_switch`.
- `BacktestConfig` += `add_min_profit_pct=0.25`, `confirm_score=None` (None → доборы выключены),
  `max_adds=1`. Значения `risk_pct=0.5`, `max_drawdown_pct=10`, `max_daily_loss_pct=2`,
  `max_weekly_loss_pct=5`, комиссия 0.025%/сторона, slippage 1 тик — сохранены.
- `BacktestResult` += `adds`, `fills`, `final_risk_state`. `Trade` — без изменений.
- Все исследовательские скрипты (`backtest_demo.py`, `backtest_variants.py`, `calibrate_grid.py`,
  `edge_discovery.py`) продолжают работать без правок.

Изменения поведения (задокументированы):
1. Вход — 50% таргета; `risk_pct` теперь риск полного таргета (первая половина ≈0.25%).
2. Добор 50% — только при `confirm_score` и подтверждении M15 ≥ порога и ходе >0.25%; после добора стоп → безубыток.
3. Выход по противоположному сигналу исполняется на открытии следующего бара (раньше — по close того же бара).
4. Трейлинг стартует со бара входа (раньше — со следующего).
5. Slippage 1 тик/сторона применяется в адаптере (раньше — в CostModel).
6. `RESTRICTED` (dd ≥ max_dd/2 = 5%) блокирует новые входы (раньше ограничение было только на 10%).
7. Стоп-цена считается от close сигнального бара (раньше — от цены входа).

## 3. Интеграционные тесты — `tests/test_phase6a1_integration.py` (14)

LONG и SHORT · первый вход 50% · добор 50% по M15 · отсутствие добора при профите <0.25% ·
стоп до добора · стоп после добора (безубыток) · гэп через стоп (исполнение по open) ·
недостаточная маржа (ГО-кэп) · дневной лимит · недельный лимит (HALT) · KillSwitch (EMERGENCY) ·
запрет lookahead (изменение будущих баров не меняет прошлые филлы) · повторяемость (trades/fills/equity равны) ·
отсутствие повторной обработки FillEvent (идемпотентность по `fill_id`).

## 4. Практическая проверка — IMOEXF M5, реальные данные

Конфиг: entry 65, exit 75, confirm 75, stop 1.5 ATR, trail 2 ATR, risk 0.5%, комиссия 0.025%/сторона,
slippage 1 тик, equity 400 000 ₽. Добор — по M15 (score после закрытия M15-бара, as-of без lookahead).

| Прогон | Баров | Сделок | Доборов | Комиссия, ₽ | Net PnL, ₽ | PF | MaxDD, % | Причина остановки |
|---|---|---|---|---|---|---|---|---|
| 2940 M5 (последние) | 2940 | 43 | 5 | 10655.67 | -19234.00 | 0.233 | 5.02 | RESTRICTED (dd≥5%) |
| Полная история (default) | 145387 | 27 | 4 | 8976.54 | -18646.14 | 0.127 | 5.033 | RESTRICTED (dd≥5%) |
| Полная история, без доборов | 145387 | 36 | 0 | 10454.65 | -18534.46 | 0.278 | 5.055 | RESTRICTED (dd≥5%) |
| Полная история, без риск-гейтов | 145387 | 2542 | 346 | 232426.05 | -396591.74 | 0.249 | 99.151 | end of data |

- 2940 M5: период 2026-12-11 19:45 → 2026-12-29 07:25, время прогона 0.08 с.
- Полная история: 2023-12-25 07:25 → 2026-12-29 07:25, время прогона 4.58 с.
- При default-настройках оба прогона упираются в `RESTRICTED` (dd ≥ 5%): новые входы блокируются, `HALT` (10%) не достигается.
- Без риск-гейтов (исследовательский режим) полная история даёт 2542 сделок,
  346 доборов, PF 0.249,
  MaxDD 99.151% — картина та же, что в Phase 2–3.

## 5. Проверки

`pytest`: 173 passed (14 новых + 159 существующих) · `ruff check`: All checks passed · `mypy`: Success, 102 файла.

## 6. Оставшиеся ограничения

- `PaperLoop` ещё не переведён на ядро — «оба режима на общем ядре» в 6A закрыто не полностью.
- ГО по умолчанию не моделируется (`go_per_contract=None`, как и раньше); ГО-кэп проверен тестом с ГО 300 000 ₽.
- Фандинг не моделируется; учёт `funding` в ledger есть, но в бэктесте не наполняется.
- Полная история без гейтов даёт DD 99% — известно с Phase 2, не является целью задачи.

Артефакты: `reports/PHASE6A1_BACKTEST_RESULTS.json`, `scripts/phase6a1_check.py`, этот файл.
