#!/usr/bin/env python3
"""Build reports/dashboard.html from the state store + loop state JSON.

Usage: PYTHONPATH=src python scripts/dashboard.py [--store ...] [--state ...] [--now ISO]
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hats.dashboard import collect, load_loop_state, render_html  # noqa: E402
from hats.storage.store import StateStore  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="HATS dashboard (static HTML)")
    ap.add_argument("--store", default=str(ROOT / "data" / "paper_replay.sqlite"))
    ap.add_argument("--state", default=str(ROOT / "data" / "paper_replay_state.json"))
    ap.add_argument("--out", default=str(ROOT / "reports" / "dashboard.html"))
    ap.add_argument("--symbol", default="IMOEXF")
    ap.add_argument("--mode", default="PAPER")
    ap.add_argument("--now", default=None, help="ISO timestamp (UTC) to evaluate freshness")
    args = ap.parse_args()

    now = datetime.fromisoformat(args.now) if args.now else datetime.now(UTC)
    store = StateStore(args.store)
    state = load_loop_state(args.state)
    data = collect(store, state, now=now, mode=args.mode, symbol=args.symbol,
                   starting_equity=Decimal(str(state.get("peak_equity", "400000"))))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_html(data), encoding="utf-8")
    print(f"dashboard: {out} status={data.status} equity_points={len(data.equity_points)} "
          f"positions={len(data.positions)} fills={len(data.fills)}")
    store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
