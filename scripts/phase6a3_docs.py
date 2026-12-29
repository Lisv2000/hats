"""Update CHANGELOG / PROJECT_STATUS / HANDOVER for Phase 6A.3 (idempotent)."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

CHANGELOG_ADD = """
## 0.17.0 — Phase 6A.3: Live trading integration (PARTIAL: mock venue verified, T-Invest sandbox not run)
- `src/hats/execution/order_state.py`: OrderState (CREATED/SUBMITTING/ACKNOWLEDGED/PARTIALLY_FILLED/FILLED/CANCEL_PENDING/CANCELLED/REJECTED/UNKNOWN),
  OrderTracker: валидация переходов, идемпотентные филы, revert_cancel, сериализация.
- `src/hats/execution/live_adapter.py`: LiveExecutionAdapter (stable client_order_id, ack != fill, UNKNOWN по таймауту без ретрая,
  sync, cancel, частичные филы), ExecutionMode (LIVE_SHADOW/SANDBOX/LIVE), fail-closed LIVE-гейт (HATS_LIVE_CONFIRM).
- `src/hats/app/live_loop.py`: LiveLoop на Unified Trading Core (без своей торговой логики), защитный стоп lifecycle,
  гейты ГО/свежести/unresolved/reconcile, атомарный persist schema 3, tick-stop.
- `scripts/phase6a3_check.py`: 3-way parity Backtest/Paper/Live(SANDBOX): 102/102/102 филов идентичны, финансы совпадают,
  LIVE_SHADOW отправил 0 заявок.
- `tests/test_phase6a3_live_integration.py`: 23 теста (order state machine + fault injection).
- pytest 217 passed; ruff clean; mypy clean (107 файлов).
- Ограничения: T-Invest sandbox не проверялся, биржевые стоп-заявки не подтверждены, fills API T-Invest отсутствует.
"""

STATUS_ADD = """## Phase 6A.3 — Live trading integration (PARTIAL, 0.17.0)
- LiveLoop на Unified Trading Core; OrderState/OrderTracker; LiveExecutionAdapter (идемпотентность, UNKNOWN без ретрая, sync).
- Режимы: LIVE_SHADOW (без заявок), SANDBOX (mock venue), LIVE (заблокирован, нужен HATS_LIVE_CONFIRM=YES).
- 3-way parity: 102/102/102 филов идентичны, финансовые показатели совпадают, shadow = 0 заявок.
- Fault injection: 23 теста (таймауты, дубли, частичные, отмена после частичного, рестарты, reconcile, неизвестное ГО, stale, kill switch).
- 217 passed, ruff clean, mypy clean (107).
- НЕ проверено: T-Invest sandbox, биржевые стоп-заявки, fills API T-Invest (LIVE остаётся закрыт).

"""

HANDOVER_ADD = """
---

## 0.9 PHASE 6A.3 — LIVE TRADING INTEGRATION (PARTIAL)

- LiveLoop (`src/hats/app/live_loop.py`) использует ядро (entry/add/exit_on_stop/stop_after_add/trail_stop), ledger — единственный источник денег;
  отдельно ведутся OrderTracker (CREATED…FILLED/CANCELLED/REJECTED/UNKNOWN), защитный стоп lifecycle, якоря риска, GO и reconcile-флаг.
- LiveExecutionAdapter: стабильные client_order_id, ack != фил, UNKNOWN при таймауте (повтор запрещён, разрешение через sync по 2 листингам),
  частичные исполнения, отмена после частичного, отклонение; LIVE требует HATS_LIVE_CONFIRM=YES (иначе LiveTradingDisabled).
- Режимы: LIVE_SHADOW (решения, 0 заявок), SANDBOX (mock venue), LIVE (заблокирован). Реальные заявки не отправлялись.
- 3-way parity (1200 баров M5, ГО 2172): 102/102/102 филов идентичны, financials_identical = true, shadow 0 заявок.
- Fault injection: 23 теста; всего 217 passed; ruff clean; mypy clean (107).
- Ограничения (PARTIAL): T-Invest sandbox не использовался; биржевые стоп-заявки не подтверждены (стоп loop-managed);
  нет fills API T-Invest (LIVE закрыт); вариационная маржа/клиринг не моделируются.

Следующий шаг — Phase 6A.4 (политика RESTRICTED/HALT и доработка риск-гейтов).
"""


def main() -> int:
    cl = ROOT / "CHANGELOG.md"
    text = cl.read_text(encoding="utf-8")
    if "0.17.0" not in text:
        cl.write_text(text + CHANGELOG_ADD, encoding="utf-8")

    st = ROOT / "PROJECT_STATUS.md"
    text = st.read_text(encoding="utf-8")
    if "6A.3" not in text:
        st.write_text(text.replace("## Ограничения", STATUS_ADD + "## Ограничения", 1), encoding="utf-8")

    hp = ROOT / "reports" / "HANDOVER_FOR_SENIOR_MODEL.md"
    text = hp.read_text(encoding="utf-8")
    if "PHASE 6A.3" not in text:
        hp.write_text(text + HANDOVER_ADD, encoding="utf-8")
    print("docs updated")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
