# PHASE 6A.3 — EXECUTION SAFETY AUDIT

## 1. Аудит брокерского API (T-Invest, по коду проекта и документации)

| Возможность | Состояние в проекте | Вывод |
|---|---|---|
| REST-котировки/свечи | `broker/tbank.py` (read-only), Phase 0–5 | работает, используется |
| MarketDataStream (read-only) | Phase 6B: подключён в `.venv_sdk`, 7 сообщений last_price | работает только на чтение |
| PostOrder / CancelOrder / GetOrders | методы есть в `broker/tbank.py`, но LIVE-гейт закрыт | ордерный путь не проверялся на реальном API |
| StopOrdersService (стоп-заявки) | не реализован; `get_stop_orders()` у `PaperBroker` → `[]` | поддержка для IMOEXF не подтверждена |
| Получение филов по заявке | `LiveExecutionAdapter` читает `StateStore.fills_for_order` (mock/paper) | для T-Invest метода нет → LIVE заблокирован |
| Sandbox | тестовый токен/среда не проверялись | заявки в sandbox не отправлялись |
| ГО IMOEXF | `initial_margin_buy` инструмента (≈2172 ₽ в данных Phase 0) | единственный источник; при None — блок |

Ордерный путь проверен только на mock venue (`PaperBroker`/`MockBroker`): ack, частичные филы, отмена,
отклонение, таймауты, дубли. Это ограничение зафиксировано в отчёте (статус PARTIAL).

## 2. Временная модель исполнения

| Поле | Где хранится | Примечание |
|---|---|---|
| market_event_time | `Candle.open_time` (закрытый бар) | событие рынка = закрытие бара (open+5 мин) |
| received_time | время цикла (`clock.now()`) | отдельным полем не сохраняется |
| decision_time | `LiveLoop.decisions[].ts`, `orders[*].created_at` | момент формирования решения |
| order_submit_time | `OrderTracker.submitted_at` | пишется в `mark_submitting` |
| broker_ack_time | `OrderTracker.ack_at` | ack не меняет позицию |
| fill_time | `Fill.ts` брокера → `FillEvent.ts` | цена и время — фактические брокерские, не из HistoricalFillAdapter |
| processed_time | момент применения в ledger | отдельным полем не сохраняется |

Правила: live-адаптер не использует цену/время `HistoricalFillAdapter`; фил применяется только после получения
от брокера с его ценой и временем (никакого «исполнения задним числом»). Для стоп-выходов в mock venue
цена = уровень стопа (семантика биржевой стоп-заявки) — на реальном API это НЕ подтверждено.

## 3. Жизненный цикл заявки и гонки

- `OrderState`: CREATED → SUBMITTING → ACKNOWLEDGED → PARTIALLY_FILLED → FILLED | CANCEL_PENDING → CANCELLED | REJECTED | UNKNOWN.
- `ack` не является филом (позиция меняется только в `PortfolioLedger.apply_fill`).
- Дубли филов отбрасываются по `fill_id`; переполнение — аномалия, фил не применяется.
- Фил во время отмены: `CANCEL_PENDING → FILLED` допустим; поздний cancel-ack не откатывает FILLED.
- Отказ брокера отменить частично исполненную заявку → `revert_cancel` → PARTIALLY_FILLED.
- UNKNOWN при таймауте: повторная отправка запрещена; разрешение через `sync()` (2 успешных листинга заказов
  без нашего client_order_id → REJECTED not_found_at_broker); до разрешения `order_unresolved` блокирует риск.
- Переворот позиции запрещён (`_assert_no_flip`).

## 4. Persistence и reconciliation

Атомарная запись state (schema 3): ledger, PSM, orders (client/broker id, processed fill ids), stop,
защитный стоп, якоря риска, `go_value`/`go_checked_at`, `last_broker_sync`, `reconcile_required`.
Старт цикла: загрузка состояния → позиции/ордера брокера → sync активных заявок (восстановление пропущенных
филов) → сверка ledger.qty с брокером → при расхождении `reconcile_required` (ledger не сбрасывается автоматически).

## 5. Незакрытые риски

1. Реальный ордерный API T-Invest (sandbox) не проверялся: возможны отличия в статусах/полях заявок.
2. Биржевые стоп-заявки не поддерживаются кодом: защита позиции логическая (последняя цена + бар);
   при потере процесса между барами позиция может оставаться без защиты.
3. Нет API получения филов T-Invest → LIVE остаётся заблокированным.
4. Не моделируются вариационная маржа, клиринг, funding; сверка денег ограничена ledger-моделью.
5. «Незащищённый интервал» при замене стоп-заявки на реальном брокере не измерялся.
