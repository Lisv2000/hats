# MARKET STREAM REPORT

Статус: **NOT CONNECTED**.

Причина: T-Invest MarketDataStream — gRPC-сервис (`tinkoff.public.invest.api.contract.v1.MarketDataStreamService`),
в окружении не установлены grpc-зависимости и не настроен стрим-клиент; REST-эндпоинты стрима не предоставляют
(проверено в Phase 0: «В REST стрима нет»). Подписки OrderBook/Trades/LastPrice/Candles/TradingStatus/OpenInterest
не активировались.

Что готово к подключению: `MarketDataRecorder` (parquet, event/receive time, lag, dedupe, quality report) — принимает
готовые сообщения; поллер/стрим-клиент — TODO.

Что нужно: `grpcio`/`grpcio-tools` + сгенерированные proto T-Invest, токен с правом чтения (read-only), цикл переподключений и heartbeat.
