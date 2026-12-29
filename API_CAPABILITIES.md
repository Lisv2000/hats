# Аудит T-Invest API — фактические проверки (2026-12-29)

Проведено read-only зондирование через REST: `https://invest-public-api.tinkoff.ru/rest/<Service>/<Method>`
(скрипт `scripts/api_probe.py`, сырые ответы — `docs/api_probe.json`, время — 2026-12-29 05:02 UTC).
Заявки не отправлялись; использован токен из локального окружения (в репозиторий не попадает).

## Сводка

| Возможность | Статус | Доказательство |
|---|---|---|
| IMOEXF: FIGI, тикер, classCode, лот, шаг, ГО | **Проверено** | `FUTIMOEXF000`, ticker `IMOEXF`, classCode `SPBFUT`, lot 1, minPriceIncrement 0.5, basicAssetSize 10, initialMarginOnBuy 2172.15 ₽, initialMarginOnSell 2173.34 ₽, expirationDate 2099-12-31 (вечный), firstTradeDate 2023-11-13 21:00 UTC, apiTradeAvailableFlag=true, shortEnabledFlag=true |
| Исторические свечи | **Проверено** | интервалы 1–13 (см. таблицу ниже), глубина с 2023-11-15; 1-мин, 5-мин, 15-мин, 1ч, 1д — отвечают |
| Потоковые свечи (стрим) | **Не проверено в REST** | В REST стрима нет: `MarketDataStreamService` — gRPC. Для PAPER на этапе 1 используется polling; gRPC-стрим — отдельная задача (этап 2) |
| Сделки, сторона агрессора | **Проверено** | `MarketDataService/GetLastTrades` — 1983 сделки за 6 часов, поля `direction` (`TRADE_DIRECTION_BUY/SELL`), `price`, `quantity`, `time`; в свечах также `volumeBuy`/`volumeSell` |
| Стакан | **Проверено** | `GetOrderBook` depth=5: bids/asks с ценами 2167.5/2168.0, объёмы 898/119; `limitUp`/`limitDown`, `closePrice` |
| Last price | **Проверено** | `GetLastPrices`: 2168.0 @ 2026-12-29T05:02:31Z (`lastPriceType=LAST_PRICE_EXCHANGE`) |
| Статус инструмента / торгов | **Проверено** | `GetTradingStatus`: `SECURITY_TRADING_STATUS_NORMAL_TRADING`, `limitOrderAvailableFlag=true`, `marketOrderAvailableFlag=true` |
| Заявки / стопы / операции (чтение) | **Проверено** | `GetOrders` — 0, `GetStopOrders` — 2 (чужие стопы USDRUBF), `GetOperations` (дек.) — 550 записей; чтение работает |
| Позиции, портфель | **Проверено** | `GetPortfolio` — 8 позиций, свободные рубли `RUB000UTSTOM` 20 735.89 |
| Песочница | **Проверено (наличие)** | `SandboxService/GetSandboxAccounts` → 1 счёт; заявки в песочнице не отправлялись |
| Стоимость пункта / шаг | **Проверено частично** | API отдаёт minPriceIncrement=0.5 и basicAssetSize=10; ₽/пункт = STEPPRICE/MINSTEP = 10 ₽ (по ISS/спеке; на этапе 2 сверить с ISS) |
| OI, исторический стакан, фандинг, дивиденды | **Не проверено** | у вечного IMOEXF нет экспирации/фандинга в явном виде; проверять на этапе 6 |
| IMOEX и компоненты индекса | **Свечи IMOEX: да** (figi `BBG00KDWPPW2`, 188 M5-баров/сутки); компоненты через T-Invest ShareBy — нет | `InstrumentsService/ShareBy` с `id_type=1,id=IMOEX` → 404; через ISS `statistics/engines/stock/markets/index/analytics/IMOEX.json` — 200, 20 строк с весами (нужна пагинация) |
| Выходные сессии | **Проверено** | 2026-12-26 (сб): 109 M5-свечей — выходные торги есть |
| Rate limits | **Наблюдение** | явных 429 не было; ограничение на период запроса: 1–10 мин интервалы требуют коротких окон (см. ниже) |

## Интервалы свечей (эмпирическая проверка, enum → факт)

| Код | Интервал | Спайсинг (мин) | Примечание |
|---|---|---|---|
| 1 | 1 мин | 1 | окно запроса ≤ ~1–2 дня |
| 2 | 5 мин | 5 | окно ≤ ~3–7 дней |
| 3 | 15 мин | 15 | окно ≤ ~20 дней |
| 4 | 1 час | 60 | окно ≤ ~20 дней |
| 5 | 1 день | 1440 | окно ≤ ~20 дней |
| 6 | 2 мин | 2 | окно ≤ 1–2 дня |
| 7 | 3 мин | 3 | окно ≤ 1–2 дня |
| 8 | 10 мин | 10 | окно ≤ 1–2 дня |
| 9 | 30 мин | 30 | окно ≤ ~20 дней |
| 10 | 2 часа | 120 | окно ≤ ~20 дней |
| 11 | 4 часа | 240 | окно ≤ ~20 дней |
| 12 | 1 неделя | 10080 | |
| 13 | 1 месяц | — | |

При превышении периода API отвечает `400: The maximum request period for the given candle interval has been exceeded`.
**Вывод для реализации:** загрузчик свечей обязан резать диапазон на чанки (адаптивно уменьшать окно при 400).

## Глубина истории (проверка по датам)

- 1 мин, 5 мин, 15 мин, 1ч, 1д — данные есть с **2023-11-15** (первый торговый день после firstTradeDate 2023-11-13).
- До 2023-11-15 — пусто (инструмент запущен 13.11.2023).
- Итог: ~2.1 года истории; для walk-forward этого мало без расширения источника (ISS/другие контракты) — зафиксировано как ограничение.

## Формат свечи (пример ответа)

```json
{"open":{"units":"2193","nano":"0"},"high":{"units":"2193","nano":"500000000"},
 "low":{"units":"2190","nano":"500000000"},"close":{"units":"2192","nano":"0"},
 "volume":"10423","time":"2026-12-28T08:55:00Z","isComplete":true,
 "candleSource":"CANDLE_SOURCE_EXCHANGE","volumeBuy":"4429","volumeSell":"5994"}
```

Полезно: `isComplete` (сигналы только по закрытым свечам), `volumeBuy`/`volumeSell` (proxy CVD).

## Ограничения и замечания

- Время свечей — UTC (`Z`), хранение в UTC, отображение Europe/Moscow.
- В REST-ответах числа — строки (`units`/`nano`), обязателен Decimal-парсер; знак nano может быть отрицательным.
- Стриминг котировок в REST недоступен (нужен gRPC) — на этапах 1–2 PAPER работает на polling.
- Токен не логируется и не хранится в репозитории; `.env` в `.gitignore`.
