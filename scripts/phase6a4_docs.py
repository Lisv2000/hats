"""Phase 6A.4 docs: PHASE6A4_RISK_STATE_MACHINE.md, PHASE6A4_RECOVERY_POLICY.md + CHANGELOG/STATUS/HANDOVER."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
R = ROOT / "reports"

RISK_MD = """# PHASE 6A.4 — RISK STATE MACHINE 2.0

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
"""

RECOVERY_MD = """# PHASE 6A.4 — RECOVERY POLICY

## 1. Условия запроса восстановления (`request_recovery`)

Восстановление возможно только из RESTRICTED/HALT и только при одновременном выполнении условий:
1. cooldown: с момента `restricted_since`/`halt_since` прошло ≥ `recovery_cooldown_min` (60 мин);
2. `conditions_ok` — вызывающий контур подтверждает отсутствие операционных блокировок (reconciliation выполнен,
   рыночные данные актуальны, ГО известно, защита позиции на месте, нет неразрешённых заявок, брокер доступен);
3. нет активных критических restriction-кодов;
4. `recovery_attempts < max_recovery_attempts` (3) — иначе нужен ручной epoch;
5. если причина блока — просадка (epoch_dd ≥ 5% или lifetime_dd ≥ 5%/10%) — требуется
   `manual_epoch_approved=True`: явное разрешение оператора на новую risk epoch.

Новая risk epoch (`grant_risk_epoch`) сбрасывает epoch_start/epoch_peak и счётчик попыток, но
**никогда не сбрасывает lifetime_peak** и lifetime drawdown. Автоматического обхода глобальной просадки нет.

## 2. Ограничения режима RECOVERY (экспериментальные параметры, не оптимизированы)

| Параметр | Значение по умолчанию |
|---|---|
| recovery_size_multiplier | 0.25 (вход 25% от обычного таргета) |
| доборы | запрещены (`allows_add()` = False) |
| recovery_cooldown_min | 60 |
| recovery_min_minutes | 30 (минимальная длительность до выхода в NORMAL) |
| recovery_loss_budget_pct | 1.0 (убыток от recovery_start_equity) |
| max_recovery_attempts | 3 |
| recovery_exit_dd_pct | 2.5 |
| recovery_exit_day_loss_pct | 1.0 |

Переход RECOVERY → NORMAL: `epoch_dd ≤ 2.5%` И `day_loss < 1%` И прошло ≥ 30 минут — то есть по условиям,
а не только по времени. Любое нарушение лимита (дневной/недельный/просадка) или превышение recovery loss budget
немедленно прекращает восстановление (RECOVERY → RESTRICTED/HALT) и сжигает попытку. Мартингейла нет:
`effective_size_multiplier()` никогда не превышает 1.0.

## 3. Emergency Protocol

| Ситуация | Обработка |
|---|---|
| потеря связи с брокером | restriction BROKER_UNAVAILABLE (entry/add запрещены), reduce/exit разрешены |
| неизвестное состояние заявки | UNRESOLVED_ORDER: новые заявки запрещены до sync (повторная отправка запрещена) |
| рассинхронизация ledger ↔ брокер | RECONCILE_REQUIRED; ledger не сбрасывается; разблокировка только `reconcile()` |
| нет защитной заявки | PROTECTIVE_MISSING блокирует увеличение риска; защитные/сокращающие действия разрешены |
| критическое превышение лимита | HALT/EMERGENCY: только сокращение/выход |
| недостоверный капитал / ГО | GO_UNKNOWN / ACCOUNT_STALE блокируют вход/добор |
| устаревшие рыночные данные | STALE_DATA блокирует вход/добор |
| ручной kill switch | EMERGENCY; выход только через `clear_emergency(approved=True)` (KillSwitch.reset — действие оператора) |

Повторные закрывающие заявки вслепую не отправляются (адаптер 6A.3: UNKNOWN → sync). Переворот позиции
запрещён (`_assert_no_flip`). Защитные и сокращающие операции не блокируются запретом входов.

## 4. Сравнение старой и новой политики (стресс-тест, одинаковые пути)

Метод: 8 сценариев (серия убытков, гэпы, высокая волатильность, длинная просадка, повторные попытки
восстановления, сетевые сбои, сочетание), 400 000 ₽ старт, дневные доходности; параметры не оптимизировались.
Полные данные — `PHASE6A4_STRESS_TEST_RESULTS.json`.

| Метрика (сумма/макс по 8 сценариям) | Старая политика (v1) | Новая (без ручных epoch) | Новая + ручные epoch |
|---|---|---|---|
| Заблокированных дней | 214 | 252 | 154 |
| Max drawdown | 30.44% | 6.75% | 27.24% |
| Дней с нарушением дневного лимита | 47 | 7 | 37 |
| Recovery attempts | 0 | 0 | 76 |
| Recovery loss (сумма, п.п.) | 0 | 0 | 0.0 |

Выводы:
- без ручных разрешений новая политика строже: просадка 6.75% против 30.44%, нарушений лимита 7 против 47,
  блокировок больше (252 против 214) — защита капитала не ослаблена;
- ручные epoch-разрешения (оператор снимает dd-блок) возвращают торговлю, но и просадку (27.24%) —
  это ожидаемо и должно быть редко/осознанно; автоматически этого не происходит;
- восстановление по времени без выполнения условий невозможно (тесты `test_recovery_requires_conditions_not_only_time`,
  `test_recovery_completes_only_by_conditions_and_min_time`).

## 5. Реестр технических рисков (сохранены как незакрытые)

1. T-Invest sandbox не проверялся; ордерный путь проверен только на mock venue (6A.3).
2. Биржевые стоп-заявки не подтверждены — стоп loop-managed; незащищённый интервал замены стоп-заявки не измерен.
3. Нет API филов T-Invest → LIVE остаётся заблокированным.
4. Funding в модели 0; вариационная маржа и клиринг не моделируются.
5. Гейты добора (timeout/distance) в `run_backtest` не проброшены (в PaperLoop/LiveLoop работают, по умолчанию выключены).
6. Интрабар-исполнение стопа в Paper — сценарное допущение.
7. Recovery-параметры (0.25, 1% budget, 3 попытки, cooldown 60 мин) — экспериментальные, не оптимизировались
   и не утверждены для реальной торговли.
"""


def main() -> int:
    (R / "PHASE6A4_RISK_STATE_MACHINE.md").write_text(RISK_MD, encoding="utf-8")
    (R / "PHASE6A4_RECOVERY_POLICY.md").write_text(RECOVERY_MD, encoding="utf-8")

    cl = ROOT / "CHANGELOG.md"
    text = cl.read_text(encoding="utf-8")
    if "0.18.0" not in text:
        cl.write_text(text + """
## 0.18.0 — Phase 6A.4: Risk State Machine 2.0 with controlled recovery
- `src/hats/risk/risk_states.py`: состояния NORMAL/RESTRICTED/HALT/RECOVERY/EMERGENCY, RiskPolicy (лимиты + recovery),
  независимые метрики (lifetime_peak/epoch/daily/weekly, *_since, recovery_attempts), все активные restriction-коды,
  RiskEvent (audit trail) + add_listener, `apply_cash_flow`, `grant_risk_epoch`, `request_recovery`,
  `clear_emergency`, разрешения allows_entry/add/reduce/exit/stop_update/cancel, effective_size_multiplier, size_cap,
  persistence schema 2 + миграция v1 + fail-closed при повреждении.
- Интеграция: trading_core (re-export), engine (ts, recovery, allows_entry/add, size_multiplier/size_cap),
  paper_loop и live_loop (restriction-aware, recovery, персист risk, ручной clear_emergency, size_cap).
- scripts/phase6a4_check.py: 3-way risk parity (одинаковые состояния/разрешения/множители/рестарт) + стресс-тест
  старая/новая политика (max DD 30.44% → 6.75%, нарушений лимита 47 → 7).
- tests/test_phase6a4_risk_integration.py: 34 теста; всего 251 passed; ruff/mypy clean (109 файлов).
- Golden Replay 6A.2 (133/133, 8043.64) и 6A.3 (102/102/102, 6120.97) воспроизведены без изменений.
""", encoding="utf-8")

    st = ROOT / "PROJECT_STATUS.md"
    text = st.read_text(encoding="utf-8")
    if "6A.4" not in text:
        st.write_text(text.replace("## Ограничения", """## Phase 6A.4 — Risk State Machine 2.0 (0.18.0)
- Состояния NORMAL/RESTRICTED/HALT/RECOVERY/EMERGENCY; все активные причины блокировок; lifetime/epoch/daily/weekly метрики.
- Восстановление: cooldown + conditions_ok + attempts + (для просадки) ручное разрешение новой risk epoch; размер ×0.25, доборы запрещены.
- Единые разрешения (allows_entry/add/reduce/exit/stop_update/cancel, effective_size_multiplier, size_cap) во всех контурах.
- Persistence schema 2 (lifetime_peak, epoch, якоря, attempts, restrictions, события), миграция v1, fail-closed при повреждении.
- 3-way risk parity пройдена; стресс-тест: max DD 30.44% → 6.75%, нарушений дневного лимита 47 → 7.
- 251 passed, ruff clean, mypy clean (109). Golden Replay 6A.2/6A.3 без изменений.
- Известные ограничения (6A.3) сохранены в реестре PHASE6A4_RECOVERY_POLICY.md.

## Ограничения""", 1), encoding="utf-8")

    hp = R / "HANDOVER_FOR_SENIOR_MODEL.md"
    text = hp.read_text(encoding="utf-8")
    if "PHASE 6A.4" not in text:
        hp.write_text(text + """
---

## 0.10 PHASE 6A.4 — RISK STATE MACHINE 2.0 + CONTROLLED RECOVERY

- `src/hats/risk/risk_states.py`: NORMAL/RESTRICTED/HALT/RECOVERY/EMERGENCY; политика лимитов сохранена (2%/5%/10%, dd-триггер 5%);
  все активные restriction-коды; lifetime_peak/epoch-метрики; RiskEvent audit trail; `apply_cash_flow`; `grant_risk_epoch`.
- Recovery: cooldown 60 мин + conditions_ok + attempts<3; для просадки — только ручное разрешение новой epoch (lifetime_peak не сбрасывается);
  вход ×0.25, доборы запрещены, loss budget 1%, выход в NORMAL только по условиям (epoch_dd ≤2.5%, day<1%, ≥30 мин).
- Разрешения централизованы; Backtest/Paper/Live используют allows_entry/allows_add/effective_size_multiplier/size_cap.
- Persist schema 2 + миграция v1 + fail-closed; рестарт не снимает блокировку (restored_block).
- 3-way risk parity: identical; стресс: old DD 30.44%/47 violations vs new 6.75%/7 violations (manual epoch: 27.24%/37, 76 attempts).
- Тесты: 251 passed (34 новых в test_phase6a4_risk_integration.py); ruff clean; mypy clean (109).
- Golden Replay 6A.2 (133/133, 8043.64) и 6A.3 (102/102/102, 6120.97) — без изменений.
- Ограничения 6A.3 сохранены в реестре технических рисков (PHASE6A4_RECOVERY_POLICY.md §5).
""", encoding="utf-8")
    print("docs written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
