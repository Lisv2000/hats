#!/usr/bin/env python3
"""Offline PAPER replay: drive PaperLoop over cached M5 candles bar by bar.

Uses the real default_signal_fn (score + ATR on closed bars), the paper broker and a JSON
state file. No network, no LIVE. Writes reports/paper_replay.json.
"""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hats.app import LoopSettings, PaperLoop  # noqa: E402
from hats.broker.base import Broker  # noqa: E402
from hats.broker.paper import PaperBroker  # noqa: E402
from hats.core.clock import FakeClock  # noqa: E402
from hats.core.config import load_config  # noqa: E402
from hats.core.models import Candle, Instrument, Timeframe  # noqa: E402
from hats.storage.store import StateStore  # noqa: E402

INSTRUMENT = Instrument(symbol="IMOEXF", figi="FUTIMOEXF000", ticker="IMOEXF", class_code="SPBFUT", lot=1,
                        min_price_increment=Decimal("0.5"), point_value=Decimal("10"))


def _to_m15(candles: list[Candle]) -> list[Candle]:
    """Aggregate M5 candles into 15-minute buckets (server-side resample for the replay)."""
    out: list[Candle] = []
    bucket: list[Candle] = []

    def flush(items: list[Candle]) -> None:
        if not items:
            return
        out.append(Candle("IMOEXF", Timeframe.M15, items[0].open_time, items[0].open,
                          max(c.high for c in items), min(c.low for c in items), items[-1].close,
                          sum((c.volume for c in items), Decimal("0")),
                          sum((c.volume_buy or Decimal("0") for c in items), Decimal("0")),
                          sum((c.volume_sell or Decimal("0") for c in items), Decimal("0")), True))

    key: datetime | None = None
    for c in candles:
        k = c.open_time.replace(minute=(c.open_time.minute // 15) * 15, second=0, microsecond=0)
        if key is None or k != key:
            flush(bucket)
            bucket = []
            key = k
        bucket.append(c)
    flush(bucket)
    return out


class ReplayMarket(Broker):
    name = "replay"

    def __init__(self, candles: list[Candle], now: datetime) -> None:
        self._candles = candles
        self._m15 = _to_m15(candles)
        self._now = now
        self._price = candles[0].close

    def set_now(self, now: datetime, price: Decimal) -> None:
        self._now = now
        self._price = price

    async def get_instrument(self, symbol: str) -> Instrument:
        return INSTRUMENT

    async def get_candles(self, symbol: str, timeframe: Timeframe, start: datetime, end: datetime) -> list[Candle]:
        lo = self._now - (end - start)
        if timeframe is Timeframe.M15:
            return [c for c in self._m15
                    if lo <= c.open_time <= end and c.open_time + timedelta(minutes=15) <= self._now]
        return [c for c in self._candles
                if lo <= c.open_time <= end and c.open_time + timedelta(minutes=5) <= self._now]

    async def get_last_price(self, symbol: str) -> Decimal:
        return self._price

    async def get_order_book(self, symbol: str, depth: int = 5):  # type: ignore[no-untyped-def]
        raise NotImplementedError

    async def get_positions(self):  # type: ignore[no-untyped-def]
        raise NotImplementedError

    async def get_orders(self):  # type: ignore[no-untyped-def]
        raise NotImplementedError

    async def get_stop_orders(self):  # type: ignore[no-untyped-def]
        raise NotImplementedError

    async def place_order(self, request):  # type: ignore[no-untyped-def]
        raise NotImplementedError

    async def cancel_order(self, order_id: str) -> bool:
        raise NotImplementedError


def _candles_from_parquet(limit: int) -> list[Candle]:
    raw = pd.read_parquet(ROOT / "data" / "candles" / "IMOEXF_5m.parquet").tail(limit)
    out: list[Candle] = []
    for r in raw.itertuples(index=False):
        out.append(Candle(
            "IMOEXF", Timeframe.M5, datetime.fromisoformat(str(r.open_time)), Decimal(str(r.open)),
            Decimal(str(r.high)), Decimal(str(r.low)), Decimal(str(r.close)), Decimal(str(r.volume)),
            Decimal(str(r.volume_buy)), Decimal(str(r.volume_sell)), True))
    return out


async def main(limit: int = 1200) -> int:
    cfg = load_config(ROOT / "config" / "default.yaml")
    candles = _candles_from_parquet(limit)
    first = candles[0].open_time
    clock = FakeClock(first + timedelta(minutes=5))
    store_path = ROOT / "data" / "paper_replay.sqlite"
    if store_path.exists():
        store_path.unlink()
    state_path = ROOT / "data" / "paper_replay_state.json"
    if state_path.exists():
        state_path.unlink()
    store = StateStore(store_path)
    market = ReplayMarket(candles, clock.now())
    broker = PaperBroker(store, clock, {"IMOEXF": INSTRUMENT}, market_data=market,
                         slippage_ticks=1, commission_rate=Decimal("0.00025"))
    settings = LoopSettings(starting_equity=Decimal("400000"), cooldown_minutes=60, entry_timeframe=ENTRY_TF,
                            exit_on_opposite_m15=EXIT_OPP)
    loop = PaperLoop(cfg=cfg, broker=broker, store=store, clock=clock, settings=settings,
                     state_path=state_path)

    actions: dict[str, int] = {}
    events: list[dict[str, object]] = []
    realized_prev = Decimal("0")
    cycle_added = False
    cycle_results: dict[str, list[Decimal]] = {"with_add": [], "without_add": []}
    for i in range(60, len(candles)):
        c = candles[i]
        now = c.open_time + timedelta(minutes=5)
        clock._now = now  # noqa: SLF001 - replay advances the fake clock bar by bar
        market.set_now(now, c.close)
        broker.set_price("IMOEXF", c.close)
        rep = await loop.run_once()
        act = str(rep["action"])
        actions[act] = actions.get(act, 0) + 1
        if act == "opened":
            cycle_added = False
        elif act == "added":
            cycle_added = True
        elif act in ("exit_stop", "emergency_exit"):
            positions_now = await broker.get_positions()
            realized_now = sum((p.realized_pnl for p in positions_now), Decimal("0"))
            delta = realized_now - realized_prev
            realized_prev = realized_now
            cycle_results["with_add" if cycle_added else "without_add"].append(delta)
            events.append({"time": now.isoformat(), **rep, "realized": str(delta), "had_add": cycle_added})
        elif act == "opened":
            events.append({"time": now.isoformat(), **rep})

    positions = await broker.get_positions()
    realized = sum((p.realized_pnl for p in positions), Decimal("0"))
    buckets = {k: {"n": len(v), "total": str(sum(v, Decimal("0")))} for k, v in cycle_results.items()}
    summary = {
        "bars": len(candles) - 60,
        "entry_timeframe": ENTRY_TF,
        "exit_on_opposite_m15": EXIT_OPP,
        "period": [str(candles[0].open_time), str(candles[-1].open_time)],
        "actions": actions,
        "trades": events,
        "cycle_results_by_add": buckets,
        "realized_pnl": str(realized),
        "final_equity": str(settings.starting_equity + realized),
        "note": "offline PAPER replay with uncalibrated hypothesis params; not a live result",
    }
    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports" / "paper_replay.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2,
                                                                   default=str), encoding="utf-8")
    print(json.dumps({k: v for k, v in summary.items() if k != "trades"}, ensure_ascii=False, indent=1))
    print("trades:", len(events))
    store.close()
    return 0


ENTRY_TF = sys.argv[2].upper() if len(sys.argv) > 2 else "M5"
EXIT_OPP = (sys.argv[3] != "0") if len(sys.argv) > 3 else True

if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(int(sys.argv[1]) if len(sys.argv) > 1 else 1200)))
