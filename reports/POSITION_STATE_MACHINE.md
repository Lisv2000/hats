# POSITION STATE MACHINE

Состояния: `FLAT → ENTRY_PENDING → POSITION_50 → ADD_PENDING → POSITION_100 → EXIT_PENDING → FLAT`.

| Переход | Триггер | Условие |
|---|---|---|
| FLAT → ENTRY_PENDING | Decision(ENTER) | сигнал M5 (score≥65), risk allowed, target≥2 |
| ENTRY_PENDING → POSITION_50 | FillEvent(ENTER) | `ledger.qty != 0` и `filled_qty ≥ pending.qty` |
| ENTRY_PENDING → FLAT | cancel / нет фила | `on_cancel()` возвращает `resume_state` |
| POSITION_50 → ADD_PENDING | Decision(ADD) | profit>0.25% и M15≥75, adds_done<max |
| ADD_PENDING → POSITION_100 | FillEvent(ADD) | `filled_qty ≥ pending.qty` |
| POSITION_* → EXIT_PENDING | Decision(EXIT) | стоп-хит (low/high) или emergency |
| EXIT_PENDING → FLAT | FillEvent(EXIT) | `ledger.qty == 0` |

Правила: позиция меняется только через `ledger.apply_fill`; частичное исполнение учитывается по `filled_qty`
(состояние остаётся PENDING до полного объёма); нечётный target: `first = target // 2`, остаток — во второй вход;
восстановление после рестарта — состояние сериализуется (JSON) и восстанавливается при старте.
Код: `src/hats/core/trading_core.py::PositionStateMachine`.
