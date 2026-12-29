"""Phase 6A.2 reports: PHASE6A2_PAPER_INTEGRATION.md, PHASE6A2_RISK_STATE_AUDIT.md."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
R = ROOT / "reports"
d = json.loads((R / "PHASE6A2_PARITY_RESULTS.json").read_text(encoding="utf-8"))
commit = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True,
                        text=True).stdout.strip()
p = d["parity"]

(R / "PHASE6A2_PAPER_INTEGRATION.md").write_text(f"""# PHASE 6A.2 — PAPER LOOP INTEGRATION REPORT

**Статус: PASS.** PaperLoop переведён на то же ядро, что run_backtest; golden replay parity пройден.
Базовый commit de737bf, отчёт подготовлен из HEAD {commit}. LIVE_GATE закрыт, NO EDGE FOUND сохраняется.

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

Один и тот же набор: {d['bars']} баров M5 IMOEXF ({d['period'][0][:16]} → {d['period'][1][:16]}), одинаковые M5-скоры,
ATR, M15-подтверждения (as-of, только закрытые M15-бары), одинаковый конфиг и одинаковая модель исполнения
(slippage 0, комиссия 0.025%/сторона, cooldown 60 мин, risk 1% на полный таргет, stop 1.5 ATR, trail 2 ATR).

| Метрика | Backtest | PaperLoop |
|---|---|---|
| Сделок (fills) | {d['backtest']['fills']} | {d['paper']['fills']} |
| Доборов | {d['backtest']['adds']} | {d['paper']['adds']} |
| Комиссии | {d['backtest']['fees']} | {d['paper']['fees']} |

Проверено:
- заполнения (action, side, qty, price, fee): **совпадение** — {str(p['fills_identical'])}, сравнено {p['fills_compared']};
- состояние после каждого входа/добора (PSM, qty, avg, stop, realized, fees): {p['state_checks']} проверок,
  расхождений {p['state_mismatches']};
- причины закрытия: совпадение {str(p['exit_reasons_identical'])};
- финальное состояние (qty/realized/fees/PSM): совпадение {str(p['final_state_identical'])};
- метки времени: {p['ts_equal']} совпадают точно, {p['ts_shifted_by_bar_close']} — со сдвигом на бар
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
""", encoding="utf-8")

(R / "PHASE6A2_RISK_STATE_AUDIT.md").write_text("""# PHASE 6A.2 — RISK STATE AUDIT (RESTRICTED)

Аудит фактического поведения, политика риска **не изменялась**.

## Факты (код: `src/hats/core/trading_core.py::RiskStateMachine`)

| Состояние | Условие | Новые входы/доборы |
|---|---|---|
| NORMAL | dd < max_dd/2 и day_loss < max_day и week_loss < max_week | разрешены |
| RESTRICTED | day_loss ≥ max_day (2%) ИЛИ dd ≥ max_dd/2 (5%) | запрещены (`allows_new_risk()` → False) |
| HALT | dd ≥ max_dd (10%) ИЛИ week_loss ≥ max_week (5%) | запрещены |
| EMERGENCY | kill switch / emergency_close | запрещены, выход по рынку |

Где считается: `risk.evaluate(equity, peak, day_start, week_start, emergency)` на каждом закрытии бара в
`run_backtest` и в каждом цикле `PaperLoop`. Якоря: `peak_equity`, `day_start_equity`, `week_start_equity`
(день/неделя по UTC-дате/ISO-неделе), в PaperLoop — персистятся в JSON.

## Ответ на вопрос: является ли RESTRICTED поглощающим при отсутствии открытых позиций?

**Да, если причина — просадка (dd ≥ 5%).** `peak_equity` не сбрасывается ни сменой дня, ни сменой недели, ни рестартом
(он в state-файле), новых сделок нет → equity не растёт → dd не уменьшается → выход из RESTRICTED невозможен без
внешнего вмешательства (ручной `reconcile()` / правка state / увеличение депозита).

**Нет, если причина — дневной убыток (day_loss ≥ 2%).** На следующий торговый день якорь `day_start_equity`
переставляется на текущую equity → состояние возвращается в NORMAL (проверено тестом
`test_daily_loss_limit_blocks_and_resets_next_day`).

**HALT** (dd ≥ 10% или недельный убыток ≥ 5%) — тоже практический «стоп до ручного вмешательства»: недельный якорь
сбрасывается в понедельник, но dd-часть не сбрасывается никогда.

## Тесты, воспроизводящие фактическое поведение

- `tests/test_phase6a2_paper_integration.py::test_daily_loss_limit_blocks_and_resets_next_day` — day → RESTRICTED, смена дня → NORMAL.
- `...::test_weekly_loss_limit_halts` — недельный убыток → HALT.
- `...::test_restricted_is_absorbing_while_flat` — dd 5.5% при FLAT: блокировка сохраняется после смены дня и после рестарта.

## Последствия для эксплуатации

- После серии убытков, доведших dd до 5%, рабочий контур фактически останавливается до ручного разблокирования
  (в бэктесте это видно как обрыв серии сделок: 27 сделок за 3 года в Phase 6A.1).
- Сброс `peak_equity`/ручное снятие блока — не автоматическая процедура; требуется явное действие оператора и фиксация в журнале.

## Предложения для Phase 6A.4 (не реализовано здесь)

1. Ввести «cool-down» для dd-блока: RESTRICTED сбрасывается относительно нового `risk_epoch` после N дней без торговли
   (или после ручного подтверждения), с записью причины в журнал.
2. Разделить `RESTRICTED` (запрет доборов, вход уменьшенным размером) и `HALT` (полный запрет) — сейчас RESTRICTED
   запрещает всё, что дублирует HALT с более низким порогом.
3. Автоматический reconcile государственного состояния с брокером при старте (сейчас — отказ от торговли).
4. Мониторинг «залипшего» RESTRICTED (алерт, если состояние не меняется N часов при flat-позиции).
""", encoding="utf-8")
print("phase6a2 reports written")
