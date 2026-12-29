# GOLDEN REPLAY REPORT

Статус: **НЕ РЕАЛИЗОВАНО** (в лимите Phase 5 не успели).
Что есть вместо: детерминизм бэктеста обеспечивается детерминированными входами (seed не используется), тесты паритета издержек и
стопов (`tests/test_core_audit.py`), тест восстановления состояния PAPER (`tests/test_phase4.py::test_state_recovers_after_restart`).
Что нужно: зафиксировать сценарий (события + модель исполнения) и сравнить выход TradeDecisionEngine/PortfolioLedger для
BACKTEST и PAPER — после выделения общего ядра (см. UNIFIED_CORE_REPORT, открытые пункты).
