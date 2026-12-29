#!/usr/bin/env python3
"""Phase 6A.3 — three-way Golden Replay parity: Backtest vs PaperLoop vs LiveLoop (SANDBOX, mock venue).

Same M5 bars, same precomputed scores/ATR/M15 confirmations, same config and the same deterministic fill model
(slippage 0, commission 0.025%/side). LiveLoop runs in SANDBOX mode against the same PaperBroker mock venue
with tick_stop disabled and staleness gates disabled, so that only the trading logic is compared.

Writes reports/PHASE6A3_PARITY_RESULTS.json.
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

import phase6a2_check as H  # noqa: E402

from hats.app.live_loop import LiveLoop, LiveSettings  # noqa: E402
from hats.app.paper_loop import SignalSnapshot  # noqa: E402
from hats.broker.paper import PaperBroker  # noqa: E402
from hats.core.clock import FakeClock  # noqa: E402
from hats.core.config import load_config  # noqa: E402
from hats.core.models import Instrument, Timeframe  # noqa: E402
from hats.core.trading_core import Action, FillEvent  # noqa: E402
from hats.storage.store import StateStore  # noqa: E402

GO = Decimal("2172.0")
INSTRUMENT = Instrument(symbol="IMOEXF", figi="FUTIMOEXF000", ticker="IMOEXF", class_code="SPBFUT", lot=1,
                        min_price_increment=Decimal("0.5"), point_value=Decimal("10"),
                        initial_margin_buy=GO)
N_BARS = 1200
WARMUP = 59


def run_live(df5: pd.DataFrame, df15: pd.DataFrame, s5: dict[datetime, tuple[float, float, Decimal]],
             s15: dict[datetime, tuple[float, float]], mode: str = "SANDBOX") -> tuple[list[FillEvent], list[dict[str, str]]]:
    H.INSTRUMENT = INSTRUMENT
    market = H.HistMarket(H.to_candles(df5, Timeframe.M5), H.to_candles(df15, Timeframe.M15))
    tmp = Path(tempfile.mkdtemp(prefix="hats_live_parity_"))
    store = StateStore(tmp / "state.sqlite")
    clock = FakeClock(df5.index[WARMUP].to_pydatetime() + timedelta(minutes=5))
    broker = PaperBroker(store, clock, {"IMOEXF": INSTRUMENT}, market_data=market, slippage_ticks=0)

    def signal_fn(frame: pd.DataFrame) -> SignalSnapshot:
        long_s, short_s, atr_v = s5[frame.index[-1].to_pydatetime()]
        return SignalSnapshot(long_s, short_s, atr_v)

    def m15_fn(frame: pd.DataFrame) -> tuple[float, float]:
        return s15[frame.index[-1].to_pydatetime()]

    cfg = load_config(ROOT / "config" / "default.yaml")
    loop = LiveLoop(cfg=cfg, broker=broker, clock=clock, store=store,
                    settings=LiveSettings(mode=mode, max_quantity=20, cooldown_minutes=60, tick_stop=False,
                                          max_data_age_min=1e9, max_go_age_min=1e9, max_account_age_min=1e9),
                    signal_fn=signal_fn, m15_score_fn=m15_fn, state_path=tmp / "live_state.json")

    snaps: list[dict[str, str]] = []

    async def drive() -> None:
        for i in range(WARMUP, len(df5)):
            clock.set(df5.index[i].to_pydatetime() + timedelta(minutes=5))
            nxt = df5["open"].iloc[i + 1] if i + 1 < len(df5) else df5["close"].iloc[i]
            broker.set_price("IMOEXF", Decimal(str(nxt)))
            await loop.run_once()
            snaps.append(loop.snapshot(Decimal(str(df5["close"].iloc[i]))))

    asyncio.run(drive())
    store.close()
    return loop.fills, snaps


def main() -> int:
    H.INSTRUMENT = INSTRUMENT
    df5 = H.load("5m").iloc[-N_BARS:]
    df15 = H.load("15m")
    sig5 = H.component_signals(df5)
    long5 = H.score_series(sig5, H.WEIGHTS_M5, "LONG")
    short5 = H.score_series(sig5, H.WEIGHTS_M5, "SHORT")
    atr5 = H.atr_indicator(df5["high"], df5["low"], df5["close"], 14)
    sig15 = H.component_signals(df15)
    long15 = H.score_series(sig15, H.WEIGHTS_M15, "LONG")
    short15 = H.score_series(sig15, H.WEIGHTS_M15, "SHORT")
    s5 = {ts.to_pydatetime(): (float(long5.loc[ts]), float(short5.loc[ts]),
                               Decimal(str(float(atr5.loc[ts])))) for ts in df5.index}
    s15 = {ts.to_pydatetime(): (float(long15.loc[ts]), float(short15.loc[ts])) for ts in df15.index}

    cfg = H.BacktestConfig(entry_score=65.0, exit_score=75.0, confirm_score=75.0, add_min_profit_pct=0.25,
                           stop_atr=1.5, trail_atr=2.0, risk_pct=1.0, max_quantity=20,
                           commission_rate=Decimal("0.00025"), slippage_ticks=0,
                           starting_equity=Decimal("400000"), max_drawdown_pct=10.0, max_daily_loss_pct=2.0,
                           max_weekly_loss_pct=5.0, cooldown_minutes=60.0, go_per_contract=GO)
    win = df5.iloc[WARMUP:]
    cl = pd.Series(H._confirm_series(df15, win.index, long15), index=win.index)
    cs = pd.Series(H._confirm_series(df15, win.index, short15), index=win.index)
    bt = H.run_backtest(win, long5.iloc[WARMUP:], short5.iloc[WARMUP:], atr5.iloc[WARMUP:], cfg,
                        confirm_long_score=cl, confirm_short_score=cs, trace=True)

    pp_fills, snaps_paper, _ = H.run_paper(df5, df15, s5, s15)
    lv_fills, snaps_live = run_live(df5, df15, s5, s15)
    lv_shadow_fills, _ = run_live(df5, df15, s5, s15, mode="LIVE_SHADOW")

    bt_fills = list(bt.fills)
    if len(bt_fills) == len(pp_fills) + 1 and bt_fills[-1].action is Action.EXIT:
        bt_fills = bt_fills[:-1]  # synthetic end_of_data close of the backtest

    def seq(fills: list[FillEvent]) -> list[tuple[str, str, int, str, str]]:
        return [H.sig_tuple(f) for f in fills]

    paper_live_equal = seq(pp_fills) == seq(lv_fills)
    bt_live_equal = seq(bt_fills) == seq(lv_fills)
    fees_live = [f.fee for f in lv_fills]
    cum_live = [sum(fees_live[: k + 1], Decimal("0")) for k in range(len(fees_live))]

    last_bt = [e for e in bt.state_log if e["phase"] == "end_bar"][-1]
    fin_keys = ["qty", "realized", "unrealized", "fees", "funding", "cash", "equity", "used_margin", "free_margin"]
    fin_bt = {k: last_bt[k] for k in fin_keys}
    fin_pp = {k: snaps_paper[-1][k] for k in fin_keys}
    fin_lv = {k: snaps_live[-1][k] for k in fin_keys}
    fin_equal = fin_bt == fin_pp == fin_lv

    out: dict[str, Any] = {
        "bars": int(len(win)),
        "period": [str(win.index[0]), str(win.index[-1])],
        "config": {"entry_score": 65.0, "exit_score": 75.0, "confirm_score": 75.0, "risk_pct": 1.0,
                   "max_quantity": 20, "stop_atr": 1.5, "trail_atr": 2.0, "commission_rate": "0.00025",
                   "slippage_ticks": 0, "cooldown_minutes": 60.0, "go_per_contract": str(GO)},
        "fills": {"backtest": len(bt_fills), "paper": len(pp_fills), "live_sandbox": len(lv_fills),
                  "live_shadow": len(lv_shadow_fills)},
        "parity": {
            "backtest_vs_live_fills_identical": bt_live_equal,
            "paper_vs_live_fills_identical": paper_live_equal,
            "backtest_vs_paper_fills_identical": seq(bt_fills) == seq(pp_fills),
            "financials_identical": fin_equal,
            "financials": {"backtest": fin_bt, "paper": fin_pp, "live": fin_lv},
            "live_shadow_sent_no_orders": len(lv_shadow_fills) == 0,
            "cumulative_fees_live_last": str(cum_live[-1]) if cum_live else "0",
        },
    }
    path = ROOT / "reports" / "PHASE6A3_PARITY_RESULTS.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(out["parity"], ensure_ascii=False, indent=1)[:1800])
    print(out["fills"])
    ok = (bt_live_equal and paper_live_equal and fin_equal and out["parity"]["live_shadow_sent_no_orders"])
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
