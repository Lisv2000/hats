# PHASE 6B — MARKET DATA STREAM REPORT

**Статус: PARTIAL — CONNECTED_TEST (подключение выполнено, получено 7 сообщений; непрерывный рекордер не запущен).**

- Официальный SDK `t-tech-investments 1.55.1` установлен в **отдельное** окружение `.venv_sdk` (Python 3.12), импорт `t_tech.invest` — OK.
- Read-only MarketDataStream: `Client(token).services.create_market_data_stream()`, подписки `last_price` (FGII FUTIMOEXF000) и `order_book` (depth 5) —
  **подключение успешно** (2026-12-29 2026-12-29T09:47:35 UTC), получено **7** сообщений, все — ответы подписки `last_price`
  (`SUBSCRIPTION_STATUS_SUCCESS`); данных стакана/сделок в выборке нет (короткое окно 10 с).
- Сырые сообщения: `reports/stream_sample.jsonl`; таблица: `reports/MARKET_DATA_SAMPLE.parquet` (7 строк).
- Торговые методы не вызывались; использован существующий токен (read-only).
- Не сделано: постоянный рекордер с автопереподключением, heartbeat, мониторингом (connection/subscription/last event/lag/reconnect/dropped/duplicate/storage errors),
  автономный запуск. `MarketDataRecorder` готов (тест), но к стриму ещё не подключён.
