# DATA RECORDER RUNBOOK

1. Запуск записи (после подключения поллера): `MarketDataRecorder(root="data/recorded", max_lag_seconds=5)`.
2. Формат: `<kind>.parquet`, поля: source, kind, symbol, event_time, receive_time, lag_seconds, + payload.
3. Дедупликация: ключ (source, kind, symbol, event_time), keep first.
4. Контроль качества: `recorder.quality_report()` → rows, late_share, max_lag_seconds, gaps_over_max_lag.
5. Перезапуск: читает существующий parquet, дописывает и дедуплицирует (идемпотентно).
6. Ограничения: read-only, ордеров нет; токены — из env/файла, не логируются; лимиты API — адаптивное окно запросов.
7. Мониторинг: доля late > 5% или разрыв > 30 мин — сигнал о проблеме (проверять перед research-прогонами).
