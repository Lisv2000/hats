# BACKTEST vs PAPER — PARITY FINAL (HATS 4.0)

| Аспект | BACKTEST | PAPER | Статус |
|---|---|---|---|
| Комиссия | 0.025%/сторона, quantize 0.01 | то же | ✅ тест |
| point_value | 10 ₽ | 10 ₽ | ✅ |
| Слиппедж | 1 тик adverse | 1 тик adverse | ✅ |
| Стоп: триггер/цена | low/high → цена стопа ± слиппедж | low/high → стоп, гэп → open ± слиппедж | ✅ |
| Вход | open бара i+1 | close сигнального бара (реплей) | ⚠️ не унифицировано |
| Трейлинг | high/low − 2·ATR | close − 2·ATR | ⚠️ |
| Сайзинг | 1% риска на весь объём | цель 1%, половина 0.5%, добор M15+0.25% | ⚠️ (разные конструкции) |
| Лимиты | DD 10%, дневной 2%, недельный 5% (Phase 4) | RiskManager: DD/день/неделя + kill switch | ✅ (значения совпадают) |
| ГО | go_per_contract + buffer 1.25 (Phase 4) | передаётся instrument.initial_margin_buy + equity как free_margin | ✅ (если брокер отдаёт ГО) |
| Учёт equity | mtm (realised+unrealised) | realised + equity в store | ⚠️ PAPER не переоценивает открытую позицию в equity-якорях |
| Идемпотентность заявок | — | client_order_id | ✅ |

Вывод: механика исполнения (стоп, издержки, ГО, лимиты) совпадает; расхождения — цена входа, трейлинг и структура позиции.
