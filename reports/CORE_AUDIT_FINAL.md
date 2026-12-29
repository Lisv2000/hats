# CORE AUDIT FINAL (HATS 4.0, P0)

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
  той же стороны/горизонта по всем барам) и `excess_vs_baseline`. Из 312 тестов net > baseline у 108.
  Лучший H10 SHORT h=288: net +0.1075% против baseline -0.0330% (excess +0.1406 п.п.),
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
