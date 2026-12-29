# MARKET DATA RECORDER REPORT

Реализовано: `src/hats/market_data/recorder.py` — `MarketDataRecorder`.

| Требование | Реализация |
|---|---|
| UTC timestamps | `event_time` ISO-8601 UTC, `receive_time` ISO-8601 UTC |
| Event time ≠ receive time | оба поля сохраняются, `lag_seconds` = receive − event |
| Контроль задержек | счётчик `late` при lag > `max_lag_seconds`; `quality_report()` |
| Контроль пропусков | `quality_report()` по видам (gaps_over_max_lag); расписание сессий — TODO |
| Дедупликация | `drop_duplicates` по (source, kind, symbol, event_time) |
| Переподключение | на уровне поллера (TODO: цикл с backoff; модуль записи без сети) |
| Лимиты API | поллеры используют адаптивное дробление окна; recorder не делает запросов |
| Parquet | `<root>/<kind>.parquet`, append + dedupe |
| Data quality monitoring | `quality_report()` (rows, late_share, max_lag) |
| Токены | не хранятся в модуле; внедряются в поллеры из env |
| Запрет заявок | в модуле нет вызовов ордеров (read-only) |

Тест: `tests/test_phase4.py::test_recorder_dedupe_lag_and_quality` (дедупликация, lag, quality report).
Сетевой поллер (T-Invest) в этом этапе не подключён — TODO.
