# Архитектура
Python 3.12 либо совместимая версия SDK, asyncio, gRPC, event bus, строгие интерфейсы, dependency injection. Режимы BACKTEST, REPLAY, PAPER (default), SANDBOX, LIVE. Единая стратегия, разные источники данных и execution adapters. LIVE требует явного разрешения и отдельного подтверждения.

## Модули src/
- core: event_bus, models, clock.
- broker: base_broker, tbank_broker, sandbox_broker, paper_broker.
- market_data: historical_loader, stream_manager, candle_builder, order_book, data_validator, DataCapabilityRegistry.
- indicators: trend, momentum, volatility, volume, order_flow, intermarket.
- strategy: regime_detector, strategy_selector, trend_strategy, mean_reversion, breakout_strategy, intermarket_strategy, signal_scoring.
- position: position_manager, scaling_manager, state_machine, exit_manager.
- overnight: overnight_manager, funding_analyzer, dividend_analyzer, gap_risk, event_risk.
- risk: risk_manager, position_sizing, margin_control, kill_switch.
- execution: order_manager, execution_engine, reconciliation, stop_manager.
- adaptive: parameter_optimizer, strategy_weights, performance_monitor.
- backtesting: engine, fill_simulator, walk_forward, metrics.
- storage, dashboard, main.py.

## Исполнение и восстановление
Market/limit/stop, отмена, частичные исполнения, тайм-ауты, отклонения, срок действия, проскальзывание. Уникальный идентификатор каждой заявки, идемпотентность, блокировка конкурентных действий по инструменту. При неизвестном статусе сначала сверка, затем решение о повторе. Состояние по подтверждённым исполнениям, не отправленным заявкам. Проверять статус торгов и доступные типы заявок перед отправкой. Reconnect, heartbeat, exponential backoff, circuit breaker, freshness control, persistence, reconciliation. После запуска запрет новых операций до сверки. Обрабатывать rate limits, дубли, задержки, разрыв потоков, сбой процесса, изменение ГО.

## FSM
FLAT, ENTRY_PENDING, HALF_POSITION, ADD_PENDING, FULL_POSITION, EXIT_PENDING, OVERNIGHT_CHECK, OVERNIGHT_HALF, OVERNIGHT_FULL, RECOVERY, HALTED. Частичные исполнения и сокращения хранить фактическим количеством, а не только меткой HALF/FULL. Журнал переходов. Trade ID, Strategy ID, режим, направление, целевой/фактический объём, цены входов, средняя, стоп, scores, комиссии, фандинг, P&L, причина закрытия.

## Данные и интерфейс
Parquet для котировок, DuckDB аналитика, SQLite WAL состояние и журнал, PostgreSQL опционально. UTC хранение; Europe/Moscow отображение. Резервные копии; раздельные raw data, features, signals, orders, fills. Dashboard Streamlit либо FastAPI/frontend: цена, графики M5/M15/H1, индикаторы, режим, стратегия, scores, объём, входы, стоп, P&L, ГО, свободные средства, overnight, история, equity/drawdown, статус API и свежесть. START/PAUSE/STOP, отмена заявок, аварийное закрытие, переключатели LONG/SHORT/Overnight. Подтверждение опасных действий и аутентификация.

## Стек
Python, asyncio, NumPy, pandas/Polars, SciPy, Pydantic, PyYAML, DuckDB, SQLAlchemy, Optuna, pytest, Hypothesis, Ruff, mypy, structlog, Streamlit, Plotly, Docker. Фиксировать версии; SDK и зависимости проверить. Предусмотреть pyproject.toml, Dockerfile, docker-compose.yml, tests/, scripts/, data/, reports/, docs/.
