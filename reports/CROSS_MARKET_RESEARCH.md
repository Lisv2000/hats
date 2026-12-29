# CROSS-MARKET RESEARCH (H14, H15, H19, H18)

| Гипотеза | Данные | Статус |
|---|---|---|
| H14 Futures/Index Lead-Lag | IMOEX index candles (T-Invest figi BBG00KDWPPW2) + IMOEXF | DATA AVAILABLE, NOT FETCHED — требуется загрузка и проверка |
| H15 Fair Basis Deviation | IMOEXF vs IMOEX (basis, z-score) | DATA AVAILABLE, NOT FETCHED (в Phase 2 `basis` отсутствовал → выпадал) |
| H19 Cross-Asset Momentum | Si, RTS, USD/RUB, акции | DATA AVAILABLE, NOT FETCHED |
| H18 Market Breadth | веса/состав IMOEX (ISS analytics), истории нет | DATA UNAVAILABLE (только текущий снимок) |

Вывод: без загрузки index/other-asset рядов гипотезы не проверялись; в отчётах Phase 2/3 они отсутствовали корректно
(как `basis`/`breadth` с NaN и ренормировкой весов). Синтетика не подставлялась.
