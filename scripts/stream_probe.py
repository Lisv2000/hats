"""Read-only T-Invest MarketDataStream probe (runs in .venv_sdk). Writes raw messages to JSONL."""

from __future__ import annotations

import json
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

TOKEN_FILE = r"C:/Users/Vas/moex-telegram-bot/vector_entry/v8/config.json"
OUT = Path(__file__).resolve().parents[1] / "reports" / "stream_sample.jsonl"


def main() -> int:
    token = str(json.loads(Path(TOKEN_FILE).read_text(encoding="utf-8"))["token"])
    from t_tech.invest import Client
    from t_tech.invest.schemas import LastPriceInstrument, OrderBookInstrument

    out: list[dict[str, object]] = []
    try:
        with Client(token) as client:
            svc = getattr(client, "services", client)
            mds = svc.create_market_data_stream()
            mds.last_price.subscribe([LastPriceInstrument(figi="FUTIMOEXF000")])
            mds.order_book.subscribe([OrderBookInstrument(figi="FUTIMOEXF000", depth=5)])
            t0 = time.time()
            for resp in mds:
                rec: dict[str, object] = {"receive_time": datetime.now(UTC).isoformat(),
                                          "kind": resp.WhichOneof("payload") if hasattr(resp, "WhichOneof") else "",
                                          "raw": str(resp)[:2000]}
                out.append(rec)
                if time.time() - t0 > 10 or len(out) >= 20:
                    break
    except Exception as exc:  # noqa: BLE001
        out.append({"error": f"{type(exc).__name__}: {exc}"[:500],
                    "receive_time": datetime.now(UTC).isoformat()})
    OUT.parent.mkdir(exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as fh:
        for r in out:
            fh.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
    print("messages:", len(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
