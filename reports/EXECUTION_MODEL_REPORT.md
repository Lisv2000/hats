# EXECUTION MODEL REPORT (scenario-based; no order-book history)

Кандидат: **H10 SHORT h=288** (лучший по net). Значения — net EV % на сделку, сценарные.

| Сценарий | n | net EV % |
|---|---|---|
| MARKET (base, 1 tick/side) | 245 | 0.1075 |
| LIMIT touch (optimistic, scenario) | 236 | 0.1277 |
| LIMIT penetration>=1 tick (scenario) | 204 | 0.1227 |
| MARKETABLE_LIMIT (scenario, 0 entry slip) | 245 | 0.1260 |
| CANCEL_REPLACE 1-bar latency (scenario) | 245 | 0.1000 |
| PARTIAL_FILL 50% (per-unit EV unchanged; capacity x0.5) | 245 | 0.1075 |

Оговорки: исторического стакана нет → LIMIT-исполнение дано двумя сценариями (касание vs проникание ≥1 тик);
PARTIAL_FILL — EV на единицу не меняется, но ёмкость ×0.5; CANCEL_REPLACE — задержка 1 бар.
Ни один сценарий не считается доказательством исполнения: это оценка чувствительности.
