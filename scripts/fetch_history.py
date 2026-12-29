#!/usr/bin/env python3
"""Fetch real IMOEXF history into data/candles (read-only) and validate it.

Usage:
    PYTHONPATH=src python scripts/fetch_history.py [days]
Token: env T_INVEST_TOKEN, or HATS_TOKEN_FILE (local file, not printed).
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hats.broker.tbank import TInvestBroker  # noqa: E402
from hats.core.models import Timeframe  # noqa: E402
from hats.market_data import (  # noqa: E402
    CapabilityState,
    DataCapabilityRegistry,
    HistoricalLoader,
    is_stale,
    validate_candles,
)


def load_token() -> str:
    tok = os.environ.get("T_INVEST_TOKEN", "").strip()
    if tok:
        return tok
    path = os.environ.get("HATS_TOKEN_FILE", r"C:/Users/Vas/moex-telegram-bot/vector_entry/v8/config.json")
    with open(path, encoding="utf-8") as fh:
        return str(json.load(fh)["token"]).strip()


async def main() -> int:
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 10
    end = datetime.now(UTC)
    start = end - timedelta(days=days)
    broker = TInvestBroker(
        token=load_token(),
        ca_bundle=ROOT / "config" / "certs" / "ru_ca_bundle.pem",
        mode="PAPER",
    )
    loader = HistoricalLoader(broker, ROOT / "data" / "candles", "IMOEXF")
    registry = DataCapabilityRegistry()
    try:
        for tf in (Timeframe.M5, Timeframe.M15, Timeframe.H1):
            candles = await loader.load(tf, start, end)
            rep = validate_candles(candles, tf)
            stale = is_stale(candles[-1].open_time, datetime.now(UTC), tf) if candles else True
            registry.register(
                f"candles_{tf.value}",
                CapabilityState.OK if rep.ok and not stale else CapabilityState.DEGRADED,
                f"n={rep.n} gaps={rep.gaps} largest_gap_min={rep.largest_gap_minutes} stale={stale}",
            )
            print(
                f"{tf.value}: n={rep.n} ok={rep.ok} duplicates={rep.duplicates} gaps={rep.gaps} "
                f"largest_gap_min={rep.largest_gap_minutes} first={candles[0].open_time if candles else None} "
                f"last={candles[-1].open_time if candles else None} stale={stale}"
            )
        print(json.dumps(registry.snapshot(), ensure_ascii=False, indent=1))
    finally:
        await broker.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
