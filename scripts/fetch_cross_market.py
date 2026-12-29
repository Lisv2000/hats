#!/usr/bin/env python3
"""Phase 5: fetch IMOEX index + cross-asset history into data/candles.

Usage: PYTHONPATH=src python scripts/fetch_cross_market.py [imoex|others|all]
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
from hats.market_data import HistoricalLoader  # noqa: E402

IMOEX_FIGI = "BBG00KDWPPW2"
OTHER_TICKERS = ["MIX", "IMOEXDIV", "SBER", "GAZP", "LKOH", "SI", "CNY", "BR", "RTS"]


def load_token() -> str:
    tok = os.environ.get("T_INVEST_TOKEN", "").strip()
    if tok:
        return tok
    path = os.environ.get("HATS_TOKEN_FILE", r"C:/Users/Vas/moex-telegram-bot/vector_entry/v8/config.json")
    with open(path, encoding="utf-8") as fh:
        return str(json.load(fh)["token"]).strip()


async def fetch_one(broker: TInvestBroker, name: str, figi: str, tfs: tuple[Timeframe, ...],
                    start: datetime, end: datetime) -> dict[str, object]:
    loader = HistoricalLoader(broker, ROOT / "data" / "candles", name)
    out: dict[str, object] = {"symbol": name, "figi": figi, "timeframes": {}}
    for tf in tfs:
        try:
            candles = await broker.get_candles_by_figi(figi, name, tf, start, end)
            path = loader.write_cache(tf, candles)
            out["timeframes"][tf.value] = {"rows": len(candles),
                                           "first": candles[0].open_time.isoformat() if candles else None,
                                           "last": candles[-1].open_time.isoformat() if candles else None,
                                           "path": str(path.name)}
            print(f"{name} {tf.value}: n={len(candles)} {out['timeframes'][tf.value]['first']} .. "
                  f"{out['timeframes'][tf.value]['last']}")
        except Exception as exc:  # noqa: BLE001
            out["timeframes"][tf.value] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
            print(f"{name} {tf.value}: ERROR {type(exc).__name__}: {exc}"[:300])
    return out


async def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "all"
    end = datetime.now(UTC)
    broker = TInvestBroker(token=load_token(), ca_bundle=ROOT / "config" / "certs" / "ru_ca_bundle.pem",
                           mode="PAPER")
    report: list[dict[str, object]] = []
    try:
        if mode in ("imoex", "all"):
            r = await fetch_one(broker, "IMOEX", IMOEX_FIGI, (Timeframe.M5, Timeframe.M15, Timeframe.H1),
                                end - timedelta(days=1050), end)
            report.append(r)
        if mode in ("others", "all"):
            for ticker in OTHER_TICKERS:
                figi = await broker.find_figi(ticker)
                if not figi:
                    report.append({"symbol": ticker, "status": "NOT_FOUND_BY_TICKER"})
                    print(ticker, "NOT FOUND")
                    continue
                r = await fetch_one(broker, ticker, figi, (Timeframe.M5,), end - timedelta(days=400), end)
                r["status"] = "OK"
                report.append(r)
        # moved: 5m twice -> fix duplicates above
    finally:
        await broker.close()
    (ROOT / "reports" / "data_acquisition.json").write_text(
        json.dumps({"fetched_at": end.isoformat(), "results": report}, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8")
    print("saved reports/data_acquisition.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
