# PHASE 6A — UNIFIED TRADING CORE REPORT

**Статус: PARTIAL (PASS по golden replay; ядро ещё не подключено к PaperLoop/run_backtest).**

Реализовано (`src/hats/core/trading_core.py`, `src/hats/core/replay.py`):
- `TradeDecisionEngine` — entry/add/exit, сайзинг 50/50, ГО-кэп, пороги score 65/75, 0.25%;
- `PortfolioLedger` — realized, unrealized, fees, funding, equity, used margin, free margin (единая точка изменения);
- `PositionStateMachine` — 6 состояний, частичные филлы, cancel, restore;
- `RiskStateMachine` — NORMAL / RESTRICTED / HALT / EMERGENCY;
- `HistoricalFillAdapter` (next bar open) и `PaperFillAdapter` (market + slippage);
- `run_replay` — детерминированный драйвер: сигнал на закрытии бара → заявка → исполнение на следующем баре;
  трейлинг применяется только после бара, где рассчитан (не ретроспективно).
- Golden replay: `tests/test_phase6a_core.py::test_golden_replay_backtest_vs_paper_same_trace` —
  одинаковые бары/сигналы/модель исполнения (slippage=0), сравнение трасс (decisions, fills, exits, state, stop, equity)
  по SHA-256: совпадение 3 прогонов (hist, paper, hist). Результат: `reports/GOLDEN_REPLAY_RESULTS.json`.

Не сделано: `PaperLoop` и `run_backtest` пока используют собственные реализации (не переведены на общее ядро);
следствие — прежние расхождения (цена входа, трейлинг, масштабирование) сохраняются в рабочих контурах.
