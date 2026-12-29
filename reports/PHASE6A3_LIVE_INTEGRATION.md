# PHASE 6A.3 — LIVE TRADING INTEGRATION REPORT

**Статус: PARTIAL.** Интеграция Live-контура с Unified Trading Core выполнена, 3-way parity и fault injection
пройдены; **не выполнена** проверка на реальной тестовой среде T-Invest (sandbox) и не подтверждена поддержка
биржевых стоп-заявок — эти ограничения зафиксированы ниже. Реальные заявки не отправлялись (LIVE заблокирован).
Базовый коммит 4253d39, версия 0.16.2 → 0.17.0. LIVE_GATE закрыт, NO EDGE FOUND сохраняется.

## 1. Архитектура

```
                  ┌──────────────── Unified Trading Core ────────────────┐
сигналы (закрытые  │ TradeDecisionEngine  PortfolioLedger  PositionSM     │
M5/M15) ─────────▶│ RiskStateMachine     CoreConfig     FillEvent        │
                  └───────────┬───────────────────────┬──────────────────┘
                              │                       │
                 Backtest (HistoricalFillAdapter)  PaperLoop (PaperFillAdapter → PaperBroker)
                              │                       │
                              └──── LiveLoop (app/live_loop.py) ──── LiveExecutionAdapter (execution/live_adapter.py)
                                                     ├─ OrderTracker / OrderState (execution/order_state.py)
                                                     ├─ PaperBroker (mock venue в тестах и parity)
                                                     └─ T-Invest broker (read-only; order path не подтверждён)
```

- `src/hats/execution/order_state.py` — модель жизненного цикла заявки: `CREATED → SUBMITTING → ACKNOWLEDGED →
  PARTIALLY_FILLED → FILLED | CANCEL_PENDING → CANCELLED | REJECTED | UNKNOWN`, таблица допустимых переходов,
  идемпотентная обработка филов по `fill_id`, `ack` не является филом, поздний ack не откатывает фил,
  отмена после частичного исполнения (`revert_cancel` при отказе брокера), сериализация.
- `src/hats/execution/live_adapter.py` — `LiveExecutionAdapter`: стабильные `client_order_id`
  (`symbol|purpose|timestamp|seq`), `broker_order_id` из ack; **UNKNOWN при таймауте**: повторная отправка запрещена,
  разрешение только через `sync()` (два успешных листинга заказов брокера без нашего ордера → `REJECTED not_found_at_broker`);
  частичные исполнения, отмена, отклонение, истечение; `ExecutionMode` = `LIVE_SHADOW | SANDBOX | LIVE`,
  `LIVE` требует `HATS_LIVE_CONFIRM=YES` (fail-closed), неизвестный режим → `ValueError`.
- `src/hats/app/live_loop.py` — `LiveLoop`: собственная торговая логика отсутствует, все решения — через
  `TradeDecisionEngine` (entry/add/exit_on_stop/stop_after_add/trail_stop/initial_stop), деньги — только через
  `PortfolioLedger.apply_fill()`, состояния позиции — `PositionStateMachine`, риск — `RiskStateMachine`.
  Отдельно от позиции ведётся журнал заявок (`OrderTracker` в `orders`), защитный стоп (`protective`),
  якоря риска, `go_value`/`go_checked_at`, `last_broker_sync`, `reconcile_required`.
  Персист атомарный (`*.tmp` + `replace`), schema 3.

Сохранено: первый вход 50% по M5, добор 50% по M15 (≥ порога и профит > 0.25%), стоп-лосс, безубыток после
добора, трейлинг от экстремума закрытого бара, риск-лимиты, перенос позиции через торговые сутки.

## 2. Безопасные режимы

| Режим | Поведение | Статус |
|---|---|---|
| LIVE_SHADOW | рыночные данные + решения, заявки НЕ отправляются (`shadow_signal`), fills=0, orders=0 | проверено тестом и parity-прогоном (0 ордеров) |
| SANDBOX | заявки на тестовую площадку (в тестах/parity — mock venue `PaperBroker`) | проверено |
| LIVE | конструктор требует `HATS_LIVE_CONFIRM=YES` + `live_gate_open()`, реальные заявки запрещены | заблокирован (fail-closed), тесты: `LiveTradingDisabled` без гейта |

## 3. Защитный стоп и финансовые гейты

- `protective`: устанавливается после подтверждённого входа, количество = `|ledger.qty|`, цена = `state.stop`;
  корректируется после добора/частичных исполнений, переводится в безубыток, трейлится, отменяется при закрытии
  позиции, восстанавливается из state после рестарта, предотвращает переворот (`_assert_no_flip`).
- `tick_stop=True`: стоп проверяется по последней цене (не только по закрытию M5) — в live-цикле; для parity-прогона
  отключается, чтобы сравнивать только логику решений.
- Гейты: `go_ok` (ГО известно, > 0, не старше `max_go_age_min`), `fresh` (закрытый бар не старше `max_data_age_min`),
  `unresolved` (есть заявка в UNKNOWN/SUBMITTING), `reconcile_required` (ledger.qty ≠ брокер). Любой из них
  блокирует новые риск-операции.

## 4. Golden Replay 3-way parity (`scripts/phase6a3_check.py`)

1200 баров M5 IMOEXF, одинаковые сигналы/ATR/M15-confirm (as-of), одинаковый конфиг (entry 65 / exit 75 / confirm 75,
risk 1%, max_qty 20, stop 1.5 ATR, trail 2 ATR, commission 0.025%, slippage 0, cooldown 60 мин, ГО 2172 ₽).

| Контур | Исполнений | Комиссии (накопл.) |
|---|---|---|
| Backtest | 102 | 6120.97 |
| PaperLoop | 102 | 6120.97 |
| LiveLoop (SANDBOX, mock venue) | 102 | 6120.97 |
| LiveLoop (LIVE_SHADOW) | 0 (заявки не отправлялись) | — |

- `backtest_vs_live_fills_identical = true`, `paper_vs_live_fills_identical = true`, `backtest_vs_paper_fills_identical = true`
- `financials_identical = true`: qty −20, realized, unrealized 350.00, fees 6120.97, funding 0, cash, equity,
  used margin, free margin — совпадают у всех трёх контуров (таблица в `PHASE6A3_PARITY_RESULTS.json`).
- `live_shadow_sent_no_orders = true`.

## 5. Fault Injection Tests (`tests/test_phase6a3_live_integration.py`, 23 теста)

| Сценарий | Тест | Результат |
|---|---|---|
| Таймаут отправки (ордер не создан): повтор запрещён, 2 пустых листинга → not_found → торговля возобновляется | `test_submit_timeout_never_resubmits_and_resolves_after_two_sync_misses` | ✔ order_calls не растёт на ретраях |
| Таймаут после фактического фила: фил восстановлен через sync, без повторной отправки | `test_timeout_after_fill_recovers_the_fill_by_sync` | ✔ |
| Отклонение заявки: позиции нет, PSM=FLAT, повтор возможен | `test_rejected_order_returns_to_flat_without_position` | ✔ |
| Частичное исполнение → защита qty=part, PSM=ENTRY_PENDING; дозаполнение → POSITION_50 | `test_partial_fill_then_complete_updates_position_and_protective` | ✔ |
| Отмена после частичного исполнения: отказ брокера → revert, подтверждение → позиция = исполненная часть | `test_cancel_after_partial_fill_keeps_the_filled_part` | ✔ |
| Фил после запроса отмены; ack после фила; нехронологические сообщения | `test_fill_during_cancel_and_out_of_order_messages` | ✔ |
| Рестарт после UNKNOWN-отправки: новая заявка не дублирует старую | `test_restart_after_unknown_submit_resolves_without_new_order` | ✔ |
| Рестарт после фила до сохранения ledger → reconcile_required, заявок нет до `reconcile()` | `test_restart_after_fill_before_ledger_save_requires_reconcile` | ✔ |
| Расхождение с брокером → reconcile_required | `test_broker_discrepancy_blocks_new_risk` | ✔ |
| Неизвестное ГО (None) → blocked go_unknown; известное → вход | `test_unknown_go_blocks_entry_and_known_go_allows` | ✔ |
| Устаревшие рыночные данные → stale_data | `test_stale_market_data_blocks_new_risk` | ✔ |
| Недоступность брокерского API → broker_unavailable, заявок нет | `test_broker_unavailable_returns_error_without_orders` | ✔ |
| Emergency close + kill switch | `test_emergency_close_and_kill_switch` | ✔ |
| Перенос позиции через сутки | `test_position_carried_across_trading_day` | ✔ |
| Дубли сообщений/филов не удваивают учёт | `test_duplicate_messages_do_not_double_apply` | ✔ |
| Защита от переворота позиции | `test_exit_quantity_guard_prevents_flip` | ✔ |
| Валидация режимов fail-closed; LIVE требует env-гейт | `test_mode_validation_is_fail_closed`, `test_live_mode_requires_env_gate` | ✔ |
| LIVE_SHADOW не отправляет заявки | `test_live_shadow_sends_no_orders` | ✔ |
| SANDBOX: вход → добор → трейлинг/стоп → защита, комиссии = брокер | `test_sandbox_entry_add_exit_goes_through_core_and_protective_lifecycle` | ✔ |
| OrderState: переходы, ack≠фил, дубли, частичные, cancel-гонки, сериализация | 4 unit-теста | ✔ |

## 6. Проверки

`pytest`: **217 passed** (23 новых) · `ruff check`: All checks passed · `mypy src tests`: Success (107 файлов) ·
`scripts/phase6a3_check.py`: exit 0.

## 7. Изменённые файлы

- новые: `src/hats/execution/order_state.py`, `src/hats/execution/live_adapter.py`, `src/hats/app/live_loop.py`,
  `tests/test_phase6a3_live_integration.py`, `scripts/phase6a3_check.py`,
  `reports/PHASE6A3_LIVE_INTEGRATION.md`, `reports/PHASE6A3_EXECUTION_SAFETY_AUDIT.md`, `reports/PHASE6A3_PARITY_RESULTS.json`.
- обновлены: `CHANGELOG.md`, `PROJECT_STATUS.md`, `reports/HANDOVER_FOR_SENIOR_MODEL.md`.

## 8. Ограничения (что НЕ проверено)

1. **T-Invest sandbox не использовался**: заявки в тестовой среде брокера не отправлялись, реальные ответы
   (ack, частичные филлы, отмены) не проверялись — весь ордерный путь проверен на mock venue (`MockBroker`/`PaperBroker`).
2. **Биржевые стоп-заявки**: поддержка stop-orders для IMOEXF через T-Invest API не подтверждена (в проекте нет
   метода выставления стоп-заявок, `get_stop_orders()` у PaperBroker пуст). Защитный стоп в LiveLoop — логический
   (loop-managed) с проверкой по последней цене; «незащищённый интервал» при замене стоп-заявки на реальном
   брокере не измерялся.
3. **Fills API**: `LiveExecutionAdapter` читает филы из локального `StateStore` (работает для mock/paper);
   для реального T-Invest нужен метод получения сделок по заявке — не реализован, поэтому LIVE заблокирован.
4. **ГО/вариационная маржа**: используется `instrument.initial_margin_buy`; вариационная маржа, комиссии и
   денежные потоки брокера (funding, клиринг) в ledger не моделируются — сверка только по позиции, заявкам и филам.
5. RESTRICTED/HALT политика не менялась (Phase 6A.4).

## 9. Решение

Интеграция Live-контура с ядром, жизненный цикл заявки, идемпотентность, reconciliation, 3-way parity и fault
injection — выполнены. Проверка на реальной тестовой среде брокера и биржевые стоп-заявки — вне возможностей
текущего контура. Статус: **PARTIAL**; к Phase 6A.4 переходить можно с учётом ограничений 1–3.
