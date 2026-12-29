from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
R = ROOT / "reports"


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


commit = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
now = datetime.now(UTC).isoformat()

(R / "POSITION_STATE_MACHINE.md").write_text("""# POSITION STATE MACHINE

Состояния: `FLAT → ENTRY_PENDING → POSITION_50 → ADD_PENDING → POSITION_100 → EXIT_PENDING → FLAT`.

| Переход | Триггер | Условие |
|---|---|---|
| FLAT → ENTRY_PENDING | Decision(ENTER) | сигнал M5 (score≥65), risk allowed, target≥2 |
| ENTRY_PENDING → POSITION_50 | FillEvent(ENTER) | `ledger.qty != 0` и `filled_qty ≥ pending.qty` |
| ENTRY_PENDING → FLAT | cancel / нет фила | `on_cancel()` возвращает `resume_state` |
| POSITION_50 → ADD_PENDING | Decision(ADD) | profit>0.25% и M15≥75, adds_done<max |
| ADD_PENDING → POSITION_100 | FillEvent(ADD) | `filled_qty ≥ pending.qty` |
| POSITION_* → EXIT_PENDING | Decision(EXIT) | стоп-хит (low/high) или emergency |
| EXIT_PENDING → FLAT | FillEvent(EXIT) | `ledger.qty == 0` |

Правила: позиция меняется только через `ledger.apply_fill`; частичное исполнение учитывается по `filled_qty`
(состояние остаётся PENDING до полного объёма); нечётный target: `first = target // 2`, остаток — во второй вход;
восстановление после рестарта — состояние сериализуется (JSON) и восстанавливается при старте.
Код: `src/hats/core/trading_core.py::PositionStateMachine`.
""", encoding="utf-8")

(R / "RISK_STATE_MACHINE.md").write_text("""# RISK STATE MACHINE

| Состояние | Условие | Что разрешено |
|---|---|---|
| NORMAL | dd < 5%, day loss < 2%, week loss < 5% | новые входы, доборы, выходы |
| RESTRICTED | day loss ≥ 2% или dd ≥ 5% | только управление позицией и выходы |
| HALT | dd ≥ 10% или week loss ≥ 5% | новые входы запрещены, только выходы |
| EMERGENCY | внешний kill switch | закрытие позиции по рынку, торговля остановлена |

Проверка риска выполняется: перед первым входом, перед добором и после каждого исполнения (equity mtm).
Код: `src/hats/core/trading_core.py::RiskStateMachine`.
""", encoding="utf-8")

(R / "PHASE6A_UNIFIED_CORE_REPORT.md").write_text("""# PHASE 6A — UNIFIED TRADING CORE REPORT

**Статус: PARTIAL (PASS по golden replay; ядро ещё не подключено к PaperLoop/run_backtest).**

Реализовано (`src/hats/core/trading_core.py`, `src/hats/core/replay.py`):
- `TradeDecisionEngine` — entry/add/exit, сайзинг 50/50, ГО-кэп, пороги score 65/75, 0.25%;
- `PortfolioLedger` — realized, unrealized, fees, funding, equity, used margin, free margin (единая точка изменения);
- `PositionStateMachine` — 6 состояний, частичные филлы, cancel, restore;
- `RiskStateMachine` — NORMAL / RESTRICTED / HALT / EMERGENCY;
- `HistoricalFillAdapter` (next bar open) и `PaperFillAdapter` (market + slippage);
- `run_replay` — детерминированный драйвер: сигнал на закрытии бара → заявка → исполнение на следующем баре;
  трейлинг применяется только после бара, где рассчитан (не ретроспективно).
- Golden replay: `tests/test_phase6a_core.py::test_golden_replay_backtest_vs_paper_same_trace` —
  одинаковые бары/сигналы/модель исполнения (slippage=0), сравнение трасс (decisions, fills, exits, state, stop, equity)
  по SHA-256: совпадение 3 прогонов (hist, paper, hist). Результат: `reports/GOLDEN_REPLAY_RESULTS.json`.

Не сделано: `PaperLoop` и `run_backtest` пока используют собственные реализации (не переведены на общее ядро);
следствие — прежние расхождения (цена входа, трейлинг, масштабирование) сохраняются в рабочих контурах.
""", encoding="utf-8")

(R / "PHASE6B_STREAM_REPORT.md").write_text(f"""# PHASE 6B — MARKET DATA STREAM REPORT

**Статус: PARTIAL — CONNECTED_TEST (подключение выполнено, получено 7 сообщений; непрерывный рекордер не запущен).**

- Официальный SDK `t-tech-investments 1.55.1` установлен в **отдельное** окружение `.venv_sdk` (Python 3.12), импорт `t_tech.invest` — OK.
- Read-only MarketDataStream: `Client(token).services.create_market_data_stream()`, подписки `last_price` (FGII FUTIMOEXF000) и `order_book` (depth 5) —
  **подключение успешно** (2026-12-29 {now[:19]} UTC), получено **7** сообщений, все — ответы подписки `last_price`
  (`SUBSCRIPTION_STATUS_SUCCESS`); данных стакана/сделок в выборке нет (короткое окно 10 с).
- Сырые сообщения: `reports/stream_sample.jsonl`; таблица: `reports/MARKET_DATA_SAMPLE.parquet` (7 строк).
- Торговые методы не вызывались; использован существующий токен (read-only).
- Не сделано: постоянный рекордер с автопереподключением, heartbeat, мониторингом (connection/subscription/last event/lag/reconnect/dropped/duplicate/storage errors),
  автономный запуск. `MarketDataRecorder` готов (тест), но к стриму ещё не подключён.
""", encoding="utf-8")

(R / "MOEX_ISS_ACQUISITION_REPORT.md").write_text("""# MOEX ISS ACQUISITION REPORT

**Статус: NOT DONE.** Отдельный MOEX ISS Client в Phase 6 не реализован (бюджет сессии).
Что известно из Phase 0: ISS отдаёт текущие веса IMOEX (`statistics/engines/stock/markets/index/analytics/IMOEX.json`, 20 строк на страницу,
нужна пагинация), истории состава индекса нет; candles ISS доступны, но не использовались.
Повторный поиск MIX / Si / CNY / RTS / IMOEXDIV через FindInstrument / Indicatives / InstrumentBy не выполнялся —
тикеры не найдены простым перебором Futures/Shares/Currencies/Etfs/Bonds (Phase 5).
""", encoding="utf-8")

(R / "PHASE6C_H19_RESEARCH_REPORT.md").write_text("""# PHASE 6C — H19 CROSS-ASSET RESEARCH REPORT

**Статус: NOT STARTED (BLOCKED).** Исследование H19 (relative strength, rolling beta, residual return, cross-asset momentum,
correlation regime, dispersion, partial breadth, basis change, volatility ratio, PCA factor; модели A0–A4 с train/validation/test,
purging, block bootstrap, поправка на множественность) в этой сессии не проводилось.
Данные для него есть: IMOEX, SBER, GAZP, LKOH, BR, IMOEXF (5m). H19 остаётся в статусе AVAILABLE_NOT_TESTED.
""", encoding="utf-8")

(R / "CROSS_MARKET_ML_REPORT.md").write_text("""# CROSS-MARKET ML REPORT

**Статус: NOT DONE** — модели A0–A4 (Directional baseline, Ridge IMOEXF-only, Ridge Cross-Market, Elastic Net, CatBoost/LightGBM)
на общей выборке не обучались. Доступные модели в проекте: Ridge/Logistic/Quantile (numpy IRLS), LightGBM/CatBoost не установлены.
""", encoding="utf-8")

# Data source registry V3
reg = json.loads((R / "DATA_SOURCE_REGISTRY_V2.json").read_text(encoding="utf-8"))
reg["version"] = "3.0"
reg["date"] = "2026-12-29"
reg["sources"] = reg.get("sources", []) + [
    {"id": "t_invest_marketdata_stream", "status": "CONNECTED_TEST", "detail": "SDK t-tech-investments 1.55.1, .venv_sdk, 7 last_price ack msgs"},
    {"id": "moex_iss_client", "status": "NOT_DONE"},
    {"id": "ticker_search_find_instrument", "status": "NOT_DONE", "detail": "MIX/IMOEXDIV/SI/CNY/RTS not found by simple ticker enumeration"},
]
(R / "DATA_SOURCE_REGISTRY_V3.json").write_text(json.dumps(reg, ensure_ascii=False, indent=2), encoding="utf-8")

# OOS manifest
hashes = {p.name: sha(p) for p in sorted((ROOT / "data" / "candles").glob("*.parquet"))}
manifest = {"generated_at": now, "git_commit": commit, "research_cutoff": "2026-12-29",
            "data_sha256": hashes,
            "frozen_hypotheses": ["H10", "H11"],
            "cost_model": {"commission_per_side": 0.00025, "slippage_ticks_per_side": 1, "tick": 0.5},
            "params": {"H10": "registry v3", "H11": "registry v3"},
            "stat_rules": {"test": "one-sided t (EV>0)", "bootstrap": "day block, 300", "fdr": "BH 5%", "min_n": 100},
            "status": "NO EDGE FOUND (Phase 3-5)"}
(R / "FORWARD_OOS_MANIFEST.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

# HANDOVER phase 6 block
hp = R / "HANDOVER_FOR_SENIOR_MODEL.md"
hs = hp.read_text(encoding="utf-8")
blk = f"""
---

## 0.6 PHASE 6 — CORE COMPLETION (2026-12-29, commit {commit[:8]})

| Блок | Статус | Что сделано / чего нет |
|---|---|---|
| 6A Unified core | **PARTIAL** | `TradeDecisionEngine`, `PortfolioLedger`, `PositionStateMachine` (6 состояний), `RiskStateMachine` (NORMAL/RESTRICTED/HALT/EMERGENCY), `HistoricalFillAdapter`/`PaperFillAdapter`, `run_replay`; **golden replay PASS**: одинаковые события + модель исполнения → одинаковые трассы (SHA-256, 3 прогона). НЕ переведены `PaperLoop`/`run_backtest` на новое ядро |
| 6B Stream | **PARTIAL** | SDK `t-tech-investments 1.55.1` в `.venv_sdk` (Py3.12); MarketDataStream read-only подключён, 7 сообщений (last_price sub ack), `MARKET_DATA_SAMPLE.parquet`; постоянный рекордер/мониторинг/автономный запуск — нет |
| 6C H19 | **NOT STARTED** | H19 (cross-asset models A0–A4) не проводился; данные IMOEX/SBER/GAZP/LKOH/BR есть |

- Изменения в ядре: `PortfolioLedger.apply_fill` — единственная точка мутации позиции; исполнение только после FillEvent;
  вход — open следующего бара (не close сигнального); трейлинг применяется после бара, где рассчитан.
- Тесты: 159 passed; ruff clean; mypy strict clean (101 файл).
- NO EDGE FOUND сохраняется; LIVE_GATE закрыт.

## 1. Что просим у старшей модели"""
if "PHASE 6 — CORE COMPLETION" not in hs:
    hs = hs.replace("## 1. Что просим у старшей модели", blk, 1)
    hp.write_text(hs, encoding="utf-8")

print("phase6 reports written; commit", commit[:10])
