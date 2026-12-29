"""Generate PHASE6A1_BACKTEST_INTEGRATION.md from PHASE6A1_BACKTEST_RESULTS.json."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
R = ROOT / "reports"

data = json.loads((R / "PHASE6A1_BACKTEST_RESULTS.json").read_text(encoding="utf-8"))
commit = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True,
                        text=True).stdout.strip()


def row(name: str, r: dict[str, object]) -> str:
    reason = str(r["stop_reason"])
    short = ("RESTRICTED (dd≥5%)" if "RESTRICTED" in reason else
             "HALT" if "HALT" in reason else "end of data")
    return (f"| {name} | {r['bars']} | {r['trades']} | {r['adds']} | {float(str(r['fees_total'])):.2f} | "
            f"{float(str(r['net_pnl'])):.2f} | {float(str(r['profit_factor'])):.3f} | "
            f"{r['max_drawdown_pct']} | {short} |")


runs = data["runs"]
lines = "\n".join([
    row("2940 M5 (последние)", runs["last_2940_m5"]),
    row("Полная история (default)", runs["full_history"]),
    row("Полная история, без доборов", runs["full_history_without_adds"]),
    row("Полная история, без риск-гейтов", runs["full_history_no_risk_gates"]),
])

md = f"""# PHASE 6A.1 — BACKTEST INTEGRATION REPORT

**Статус: PASS.** `run_backtest` переведён на Unified Trading Core (исходный commit 3ec7369).
Торговая логика в `engine.py` удалена: решения, сайзинг, деньги, состояния позиции и риска, исполнение —
только через компоненты ядра. Отрицательный результат ожидаем: NO EDGE FOUND сохраняется, LIVE_GATE закрыт.

## 1. Доказательства фактической интеграции

Файл `src/hats/backtesting/engine.py` (300 строк, 47 обращений к ядру):

| Компонент | Использование в run_backtest |
|---|---|
| TradeDecisionEngine | `engine.entry()` — первый вход 50%; `engine.add()` — добор 50%; `engine.exit_on_stop()` — выход по стопу; `engine.stop_after_add()` — безубыток; `_size()` делегирует `engine.size_target()` |
| PortfolioLedger | `ledger.apply_fill()` — **единственная** точка изменения позиции и денег; `ledger.equity()`, `ledger.free_margin()`, `ledger.avg_price`, `ledger.qty` |
| PositionStateMachine | `psm.on_decision()`, `psm.on_fill()`, `psm.state`, `psm.adds_done` (FLAT → ENTRY_PENDING → POSITION_50 → ADD_PENDING → POSITION_100 → EXIT_PENDING → FLAT) |
| RiskStateMachine | `risk.evaluate()` на каждом закрытии бара (equity mtm, peak, day/week anchors, emergency), `risk.allows_new_risk()` |
| HistoricalFillAdapter | `adapter.fill()` — исполнение на открытии следующего бара (+1 тик slippage); `adapter.fill_at()` — стоп/гэп/end_of_data |

Собственной логики входа, размера позиции, стопа или учёта PnL в engine.py не осталось
(`_size` — тонкая обёртка над `TradeDecisionEngine.size_target`, сохранена для старых тестов).
Ядро также покрыто golden replay (6A): одинаковые события → одинаковые трассы.

## 2. Изменения интерфейсов (обратная совместимость)

- `run_backtest(df, long_score, short_score, atr_series, cfg)` — вызов без изменений; добавлены
  keyword-only `confirm_long_score`, `confirm_short_score`, `kill_switch`.
- `BacktestConfig` += `add_min_profit_pct=0.25`, `confirm_score=None` (None → доборы выключены),
  `max_adds=1`. Значения `risk_pct=0.5`, `max_drawdown_pct=10`, `max_daily_loss_pct=2`,
  `max_weekly_loss_pct=5`, комиссия 0.025%/сторона, slippage 1 тик — сохранены.
- `BacktestResult` += `adds`, `fills`, `final_risk_state`. `Trade` — без изменений.
- Все исследовательские скрипты (`backtest_demo.py`, `backtest_variants.py`, `calibrate_grid.py`,
  `edge_discovery.py`) продолжают работать без правок.

Изменения поведения (задокументированы):
1. Вход — 50% таргета; `risk_pct` теперь риск полного таргета (первая половина ≈0.25%).
2. Добор 50% — только при `confirm_score` и подтверждении M15 ≥ порога и ходе >0.25%; после добора стоп → безубыток.
3. Выход по противоположному сигналу исполняется на открытии следующего бара (раньше — по close того же бара).
4. Трейлинг стартует со бара входа (раньше — со следующего).
5. Slippage 1 тик/сторона применяется в адаптере (раньше — в CostModel).
6. `RESTRICTED` (dd ≥ max_dd/2 = 5%) блокирует новые входы (раньше ограничение было только на 10%).
7. Стоп-цена считается от close сигнального бара (раньше — от цены входа).

## 3. Интеграционные тесты — `tests/test_phase6a1_integration.py` (14)

LONG и SHORT · первый вход 50% · добор 50% по M15 · отсутствие добора при профите <0.25% ·
стоп до добора · стоп после добора (безубыток) · гэп через стоп (исполнение по open) ·
недостаточная маржа (ГО-кэп) · дневной лимит · недельный лимит (HALT) · KillSwitch (EMERGENCY) ·
запрет lookahead (изменение будущих баров не меняет прошлые филлы) · повторяемость (trades/fills/equity равны) ·
отсутствие повторной обработки FillEvent (идемпотентность по `fill_id`).

## 4. Практическая проверка — IMOEXF M5, реальные данные

Конфиг: entry 65, exit 75, confirm 75, stop 1.5 ATR, trail 2 ATR, risk 0.5%, комиссия 0.025%/сторона,
slippage 1 тик, equity 400 000 ₽. Добор — по M15 (score после закрытия M15-бара, as-of без lookahead).

| Прогон | Баров | Сделок | Доборов | Комиссия, ₽ | Net PnL, ₽ | PF | MaxDD, % | Причина остановки |
|---|---|---|---|---|---|---|---|---|
{lines}

- 2940 M5: период {runs["last_2940_m5"]["period"][0][:16]} → {runs["last_2940_m5"]["period"][1][:16]}, время прогона {runs["last_2940_m5"]["seconds"]} с.
- Полная история: {runs["full_history"]["period"][0][:16]} → {runs["full_history"]["period"][1][:16]}, время прогона {runs["full_history"]["seconds"]} с.
- При default-настройках оба прогона упираются в `RESTRICTED` (dd ≥ 5%): новые входы блокируются, `HALT` (10%) не достигается.
- Без риск-гейтов (исследовательский режим) полная история даёт {runs["full_history_no_risk_gates"]["trades"]} сделок,
  {runs["full_history_no_risk_gates"]["adds"]} доборов, PF {float(str(runs["full_history_no_risk_gates"]["profit_factor"])):.3f},
  MaxDD {runs["full_history_no_risk_gates"]["max_drawdown_pct"]}% — картина та же, что в Phase 2–3.

## 5. Проверки

`pytest`: 173 passed (14 новых + 159 существующих) · `ruff check`: All checks passed · `mypy`: Success, 102 файла.

## 6. Оставшиеся ограничения

- `PaperLoop` ещё не переведён на ядро — «оба режима на общем ядре» в 6A закрыто не полностью.
- ГО по умолчанию не моделируется (`go_per_contract=None`, как и раньше); ГО-кэп проверен тестом с ГО 300 000 ₽.
- Фандинг не моделируется; учёт `funding` в ledger есть, но в бэктесте не наполняется.
- Полная история без гейтов даёт DD 99% — известно с Phase 2, не является целью задачи.

Артефакты: `reports/PHASE6A1_BACKTEST_RESULTS.json`, `scripts/phase6a1_check.py`, этот файл.
"""

(R / "PHASE6A1_BACKTEST_INTEGRATION.md").write_text(md, encoding="utf-8")
print("report written", commit)
