# RISK STATE MACHINE

| Состояние | Условие | Что разрешено |
|---|---|---|
| NORMAL | dd < 5%, day loss < 2%, week loss < 5% | новые входы, доборы, выходы |
| RESTRICTED | day loss ≥ 2% или dd ≥ 5% | только управление позицией и выходы |
| HALT | dd ≥ 10% или week loss ≥ 5% | новые входы запрещены, только выходы |
| EMERGENCY | внешний kill switch | закрытие позиции по рынку, торговля остановлена |

Проверка риска выполняется: перед первым входом, перед добором и после каждого исполнения (equity mtm).
Код: `src/hats/core/trading_core.py::RiskStateMachine`.
