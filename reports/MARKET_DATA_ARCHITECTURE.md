# MARKET DATA ARCHITECTURE

```
T-Invest REST / MOEX ISS  ->  read-only pollers  ->  MarketDataRecorder (append-only parquet)
                                                         |-- data/recorded/<kind>.parquet
                                                         |-- quality report (lag, duplicates, gaps)
                                                         v
                                  research features (hats.research.features) -> hypotheses -> reports
```
- Формат: Parquet, UTC timestamps, обязательные поля: `source`, `kind`, `symbol`, `event_time` (event time),
  `receive_time` (время получения), `lag_seconds` (receive − event).
- Дедупликация: ключ (source, kind, symbol, event_time), keep first.
- Контроль задержек: порог `max_lag_seconds` (по умолчанию 5с), счётчик late.
- Контроль пропусков: gap-анализ по расписанию сессий (TODO: планировщик на дневной сетке).
- Лимиты API: адаптивное дробление окон запросов (уже в loaders), ретраи; recorder не обходит рейт-лимиты.
- Токены: только из env/локального файла (не пишутся в parquet/логи); см. `load_secrets`.
- Торговые вызовы: в recorder/istresearch отсутствуют; заявки невозможны.

Запись «сейчас» даст микроструктурные данные (стакан, сделки, спред) для будущих OOS-проверок.
