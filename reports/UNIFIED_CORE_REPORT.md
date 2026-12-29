# UNIFIED CORE REPORT (Phase 5)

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
