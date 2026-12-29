# MOEX ISS ACQUISITION REPORT

**Статус: NOT DONE.** Отдельный MOEX ISS Client в Phase 6 не реализован (бюджет сессии).
Что известно из Phase 0: ISS отдаёт текущие веса IMOEX (`statistics/engines/stock/markets/index/analytics/IMOEX.json`, 20 строк на страницу,
нужна пагинация), истории состава индекса нет; candles ISS доступны, но не использовались.
Повторный поиск MIX / Si / CNY / RTS / IMOEXDIV через FindInstrument / Indicatives / InstrumentBy не выполнялся —
тикеры не найдены простым перебором Futures/Shares/Currencies/Etfs/Bonds (Phase 5).
