# ADR-0004 — Хранение состояния: SQLite WAL, Decimal как TEXT, UTC

**Статус:** принято (2026-12-29, этап 1).

## Контекст
ARCHITECTURE требует SQLite WAL для состояния/журнала, UTC для хранения, Decimal для денег.
Parquet/DuckDB — для аналитики котировок (этап 2).

## Решение
- `sqlite3` (stdlib), `PRAGMA journal_mode=WAL`, `synchronous=NORMAL`, `foreign_keys=ON`.
- Все денежные величины и количества — `TEXT` (строка Decimal), не REAL: без потери точности.
- Время — ISO-8601 UTC (`...Z`) строками; сортировка лексикографическая.
- Таблицы: `events`, `orders`, `fills`, `positions`, `equity`, `config_versions`, `schema_version`.
- Миграции — упорядоченный список SQL, применяется идемпотентно при `open()`.
- Доступ — через `StateStore` (синхронный, потокобезопасный); асинхронный код вызывает
  его через `asyncio.to_thread`, если понадобится.

## Последствия
- (+) Ноль зависимостей, атомарные транзакции, точные Decimal.
- (−) Аналитика на больших рядах — позже через Parquet/DuckDB (этап 2).
