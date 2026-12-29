# PHASE 6A.2 — PAPER LOOP INTEGRATION REPORT

**Статус: PASS.** PaperLoop переведён на то же ядро, что run_backtest; golden replay parity пройден.
Базовый commit de737bf, отчёт подготовлен из HEAD de737bf. LIVE_GATE закрыт, NO EDGE FOUND сохраняется.

## 1. Что изменилось в PaperLoop

`src/hats/app/paper_loop.py` больше не содержит собственной торговой логики:

| Компонент ядра | Использование в PaperLoop |
|---|---|
| TradeDecisionEngine | `engine.entry()` (вход 50%), `engine.add()` (добор 50% по M15, профит >0.25%), `engine.exit_on_stop()`, `engine.stop_after_add()` (безубыток), `engine.trail_stop()` (трейлинг от экстремума закрытого бара), `engine.initial_stop()` (восстановление стопа) |
| PortfolioLedger | `ledger.apply_fill()` — **единственное** место изменения позиции и денег; `ledger.qty/avg_price/realized/fees/equity()/free_margin()` |
| PositionStateMachine | `psm.on_decision()` / `psm.on_fill()`, состояния переживают рестарт (persist в JSON) |
| RiskStateMachine | `risk.evaluate()` каждый цикл (equity mtm, peak, дневной/недельный якорь, emergency), `allows_new_risk()` |
| PaperFillAdapter | `adapter.fill_at()` — FillEvent по каждой сделке брокера; `fill_id = order_id|...` ⇒ идемпотентность и после рестарта |

Удалены: собственные `StopState`-расчёты, `RiskManager`-гейт, `plan_scaled_entry`, `evaluate_add`,
`opposite_confirmation`, ручной расчёт avg/безубытка. Брокер остался только местом исполнения.
- Реальные заявки не подключались; используется только PaperBroker.
- Восстановление после рестарта: ledger/psm/stop/якоря риска в JSON (schema 2); legacy-state (schema 1) читается,
  позиция берётся из брокера.
- Fail-closed: расхождение ledger ↔ брокер → `reconcile_required` (новые заявки запрещены) до `await loop.reconcile()`.

## 2. Golden Replay Parity (`scripts/phase6a2_check.py`)

Один и тот же набор: 1441 баров M5 IMOEXF (2026-12-21 07:00 → 2026-12-29 07:25), одинаковые M5-скоры,
ATR, M15-подтверждения (as-of, только закрытые M15-бары), одинаковый конфиг и одинаковая модель исполнения
(slippage 0, комиссия 0.025%/сторона, cooldown 60 мин, risk 1% на полный таргет, stop 1.5 ATR, trail 2 ATR).

| Метрика | Backtest | PaperLoop |
|---|---|---|
| Сделок (fills) | 133 | 133 |
| Доборов | 16 | 16 |
| Комиссии | 8043.64 | 8043.64 |

Проверено:
- заполнения (action, side, qty, price, fee): **совпадение** — True, сравнено 133;
- состояние после каждого входа/добора (PSM, qty, avg, stop, realized, fees): 75 проверок,
  расхождений 0;
- причины закрытия: совпадение True;
- финальное состояние (qty/realized/fees/PSM): совпадение True;
- метки времени: 75 совпадают точно, 58 — со сдвигом на бар
  (стоп-выход бумага узнаёт по закрытию бара, бэктест метит исполнение временем открытия бара) — это различие
  адаптеров, а не логики;
- последний `end_of_data`-выход бэктеста в сравнение не входит: бумага позицию не закрывает.

Вывод: необъяснённых расхождений торговой логики нет.

## 3. Регрессионные тесты (`tests/test_phase6a2_paper_integration.py`, 16 шт.)

- ядро и единственный источник денег (ledger == брокер, fees == комиссии брокера, идемпотентность FillEvent);
- вход 50% → PSM POSITION_50; добор 50% → POSITION_100; дубликат цикла не даёт повторный вход;
- рестарт с открытой позицией (ledger/stop/PSM восстановлены, повторного входа нет);
- reconciliation: расхождение → `reconcile_required`, после `reconcile()` торговля продолжается;
- потеря соединения → kill switch → `paused` → сброс → вход;
- дневной лимит: RESTRICTED и восстановление на следующий день; недельный лимит: HALT;
- RESTRICTED при dd ≥ 5% — поглощающее состояние (см. PHASE6A2_RISK_STATE_AUDIT.md);
- гэп через стоп (fill по open), лимит ГО (size_too_small), перенос позиции через торговые сутки;
- частичное исполнение и отмена в PSM; отсутствие lookahead; детерминированность; emergency_close через ядро.
Плюс существующие 173 теста (обновлены 2 ожидания в test_paper_loop: безубыток теперь «не хуже», трейлинг идёт до добора).

## 4. Проверки

`pytest`: 189 passed · `ruff check`: All checks passed · `mypy`: Success (103 файла).

## 5. Изменения торговой семантики (синхронизация с бэктестом)

1. Добор и вход исполняются по рыночной цене брокера (первая доступная цена после закрытия бара), стоп — по цене стопа/гэпу.
2. Трейлинг применяется к закрытому бару ДО принятия решений этого бара (как в run_backtest).
3. Стоп-цена после добора = max(текущий, безубыток) (LONG), т.е. безубыток «не хуже».
4. Cooldown вынесен в ядро (`CoreConfig.cooldown_minutes`), BacktestConfig получил то же поле → паритет по паузе после выхода.
5. Вход/выход по противоположному подтверждению в бэктесте теперь использует M15-серию (если передана) — как в бумаге.

## 6. Ограничения

- `LoopSettings.add_confirm_timeout_min` / `add_max_distance_atr` ядром не используются (по умолчанию None = выключены).
- Фандинг и реальное ГО не моделируются: ГО берётся из инструмента (в paper UI-инструменте чаще None).
- Восстановление positioning при частичном исполнении у PaperBroker: рыночные заявки в нём исполняются полностью.
- Политика RESTRICTED не менялась — предложения вынесены в отдельный отчёт (Phase 6A.4).

## 7. Обновление 6A.2.1 — финансовая идентичность

Расхождение «Backtest fees 8151.39 vs Paper 8043.64» объяснено: `8151.39` — сумма `Trade.fees` по всем 59 сделкам,
включая синтетическое закрытие последней открытой позиции (`end_of_data`, 134-й фил, комиссия **107.75** ₽),
которого у PaperLoop нет. По 133 общим филам комиссии совпадают пообъектно и накопительно: **8043.64 ₽** у обоих контуров.
Полное финансовое сравнение (realized 1029.629, unrealized 350.00, funding 0, cash 392985.989, equity 393335.989,
used margin 0, free margin 393335.989) — совпадение; см. `PHASE6A2_1_FINAL_ACCEPTANCE.md` и
`PHASE6A2_PARITY_RESULTS.json` (`fees_per_fill_identical`, `cumulative_fees_identical`, `financial_identical`, `timing_audit`).
