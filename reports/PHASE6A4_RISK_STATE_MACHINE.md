# PHASE 6A.4 — RISK STATE MACHINE 2.0

Коммит-база: b61e1dd (0.17.0). Реальные заявки не отправлялись. Политика RESTRICTED/HALT не ослаблена:
финансовые лимиты (дневной 2%, недельный 5%, глобальный 10%) и порог RESTRICTED по просадке 5% сохранены.

## 1. Аудит предыдущей реализации (v1, до изменений)

| Аспект | v1 | Последствие |
|---|---|---|
| Состояния | NORMAL / RESTRICTED / HALT / EMERGENCY | нет режима контролируемого восстановления |
| Причины | одна (последняя), состояние вычислялось заново | потеря причины при смене типа блокировки |
| Просадка | от `peak`, который жил в состоянии цикла | при рестарте/смене суток «забывался» |
| RESTRICTED при dd ≥ 5% | поглощающее (peak не сбрасывается, входов нет) | торговля стоит навсегда (PHASE6A2_RISK_STATE_AUDIT.md) |
| Дневной убыток | RESTRICTED, сбрасывался на следующий день | ок, но без ограничения размера после разблокировки |
| Операционные блокировки | жили вне риск-машины (циклы блокировали сами) | дублирование политики в 3 контурах |
| Разрешения | только `allows_new_risk()` | нет `allows_add / reduce / exit / stop_update / cancel`, нет множителя размера |
| Аудит | нет событий | нет истории переходов |
| Рестарт | состояние восстанавливалось, но без «залипания» блокировки | авто-возврат в NORMAL после перезапуска |

## 2. Новая модель (src/hats/risk/risk_states.py)

- `RiskState`: NORMAL, RESTRICTED, HALT, RECOVERY, EMERGENCY.
- `RiskPolicy` (все лимиты и пороги): max_daily_loss_pct=2.0, max_weekly_loss_pct=5.0, max_dd_pct=10.0,
  restricted_dd_pct=5.0, recovery_cooldown_min=60, recovery_min_minutes=30, recovery_size_multiplier=0.25,
  recovery_loss_budget_pct=1.0, max_recovery_attempts=3, recovery_exit_dd_pct=2.5, recovery_exit_day_loss_pct=1.0.
- `Restriction(code, source, since, detail)` — операционные/ручные блокировки, хранятся ВСЕ активные причины;
  критические: BROKER_UNAVAILABLE, STALE_DATA, GO_UNKNOWN, UNRESOLVED_ORDER, RECONCILE_REQUIRED,
  PROTECTIVE_MISSING, ACCOUNT_STALE, MANUAL_KILL, MANUAL_BLOCK, LEDGER_MISMATCH.
- `RiskMetrics`: lifetime_peak_equity, lifetime_drawdown_pct, risk_epoch_id, risk_epoch_start_equity,
  risk_epoch_peak_equity, risk_epoch_drawdown_pct, daily_start_equity, daily_loss_pct, weekly_start_equity,
  weekly_loss_pct, restricted_since, halt_since, recovery_since, recovery_attempts, recovery_loss_pct,
  active_restrictions.
- `RiskEvent`: event_id, timestamp, previous_state, new_state, reason_code, active_restrictions, equity,
  drawdown, daily_loss, weekly_loss, risk_epoch_id, allowed_actions, recovery_attempts (интерфейс
  `add_listener(fn)` — для будущей Telegram-интеграции; фактическая отправка не реализована).
- Регистрация: `evaluate(equity, peak, day_start, week_start, emergency, ts)` — обратно совместимая
  подпись; `ts` включает собственный ролловер day/week якорей. `apply_cash_flow(±amount)` сдвигает
  все якоря и пики, чтобы пополнение/вывод не читались как прибыль/убыток.

## 3. Формальная таблица переходов

| Из | В | reason_code | Условия | Разрешено | Восстановление | Ручное подтв. |
|---|---|---|---|---|---|---|
| NORMAL | RESTRICTED | daily_loss / drawdown | day_loss ≥ 2% или epoch_dd ≥ 5% | reduce, exit, stop_update, cancel | авто по снятии причины | нет |
| NORMAL | HALT | weekly_loss / hard_limit_lifetime | week_loss ≥ 5% или lifetime_dd ≥ 10% | reduce, exit, cancel | через RECOVERY (epoch для dd) | да при dd |
| любое | EMERGENCY | emergency | kill switch / emergency_close | reduce, exit, stop_update, cancel | clear_emergency(approved=True) | да |
| RESTRICTED | HALT | weekly_loss / hard_limit_lifetime | усиление причины | reduce, exit | через RECOVERY | да при dd |
| RESTRICTED | NORMAL | cause_cleared | dd < 5%, day < 2%, week < 5%, не restored_block | всё | авто | нет |
| RESTRICTED/HALT | RECOVERY | recovery_granted | cooldown ≥ 60 мин, conditions_ok, attempts < 3; dd-причина → только manual epoch | entry ×0.25, reduce, exit, stop_update, cancel; доборы ЗАПРЕЩЕНЫ | — | да при dd |
| RECOVERY | NORMAL | recovery_complete | epoch_dd ≤ 2.5% И day_loss < 1% И ≥ 30 мин с recovery_since | всё | авто (только по условиям, не по времени) | нет |
| RECOVERY | RESTRICTED | recovery_failed_limits / recovery_failed_loss_budget | day_loss ≥ 2% или epoch_dd ≥ 5% или recovery_loss ≥ 1% | reduce, exit | попытка сгорает | нет |
| RECOVERY | HALT | weekly_loss / hard_limit_lifetime | недельный/глобальный лимит | reduce, exit | — | да при dd |
| EMERGENCY | NORMAL/RESTRICTED/HALT | emergency_cleared_manual | только clear_emergency(approved=True), состояние по фин. причинам | по новому состоянию | ручное | да |
| любой | (restored) | — | рестарт: restored_block=True; evaluate не поднимает состояние | — | только request_recovery/ручное | да |

При нескольких причинах применяется наиболее строгое состояние: EMERGENCY > HALT > RESTRICTED > RECOVERY > NORMAL.

## 4. Risk Authorization (единый центр)

| Метод | NORMAL | RESTRICTED | HALT | RECOVERY | EMERGENCY | при критической блокировке |
|---|---|---|---|---|---|---|
| allows_entry() | ✔ | ✘ | ✘ | ✔ (×0.25) | ✘ | ✘ |
| allows_add() | ✔ | ✘ | ✘ | ✘ | ✘ | ✘ |
| allows_reduce() / allows_exit() | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| allows_stop_update() / allows_cancel() | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| effective_size_multiplier() | 1.0 | 0.0 | 0.0 | 0.25 | 0.0 | 0.0 |
| size_cap(open, max) | max − open − pending | | | | | |

`allows_new_risk()` сохранён как алиас `allows_entry()`. Политика не дублируется в контурах: Backtest,
PaperLoop и LiveLoop вызывают только эти методы (`allows_entry`, `allows_add`, `effective_size_multiplier`,
`size_cap`); `TradeDecisionEngine.entry()` принимает `size_multiplier`/`size_cap`, поэтому уменьшение
размера в RECOVERY и учёт выставленных заявок происходят в одном месте.

## 5. Persistence и рестарт

`to_dict()` (schema 2) сохраняет: state, policy, lifetime_peak, epoch (id/start/peak), day/week якоря,
restricted_since / halt_since / recovery_since, recovery_attempts, recovery_start_equity, restored_block,
все restriction-записи, последние 50 событий. `restore()`:
- schema 1 ({"state": ...}) → миграция: состояние сохраняется, `restored_block = state != NORMAL`;
- пустой/повреждённый словарь или невалидное состояние → HALT + restored_block (fail-closed);
- в PaperLoop/LiveLoop сохраняется в общем JSON состояния (`risk`), источник истины — один.

## 6. Audit trail

Каждый переход → `RiskEvent` (структурированный, см. §2), история ограничена 200 событиями и попадает в
state (50 последних). Слушатель `add_listener(fn)` получает событие ровно один раз (событие создаётся только
на фактическом переходе). Реальная отправка уведомлений не подключена (нет безопасного контура Telegram для
этого проекта на данном этапе) — интерфейс только для будущей интеграции.

## 7. Проверки

- `tests/test_phase6a4_risk_integration.py`: 34 теста (границы лимитов, смена суток/недели, рестарт в
  RESTRICTED/HALT/RECOVERY/EMERGENCY, cooldown, запрет обхода lifetime dd, лимит попыток, loss budget,
  множитель 0.25, запрет доборов, критические блокировки, независимое снятие причин, kill switch,
  событие/слушатель, cash-flow, детерминизм, отсутствие lookahead, миграция схемы, повреждённое состояние).
- Полный прогон: 251 passed; ruff clean; mypy clean (109 файлов).
- Golden Replay 6A.2: 133/133 филов, 8043.64 ₽ — без изменений; 6A.3: 102/102/102 филов, 6120.97 ₽ — без изменений.
- 3-way risk parity: одинаковые политики/состояния/разрешения/множители/рестарт у Backtest, Paper, Live
  (`PHASE6A4_RISK_PARITY_RESULTS.json`).
