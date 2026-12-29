#!/usr/bin/env python3
"""Phase 6A.2 golden replay parity: run_backtest vs PaperLoop on identical bars/signals/config.

Both contours receive the same M5 candles, the same precomputed M5 scores / ATR / M15 confirmations
and the same risk configuration. The paper loop is driven bar-by-bar with a fake clock set to the
bar close time (the moment a live loop would evaluate the closed bar).

Writes reports/PHASE6A2_PARITY_RESULTS.json.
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

from hats.app.paper_loop import LoopSettings, PaperLoop, SignalSnapshot  # noqa: E402
from hats.backtesting import BacktestConfig, run_backtest  # noqa: E402
from hats.broker.base import Broker  # noqa: E402
from hats.broker.paper import PaperBroker  # noqa: E402
from hats.core.clock import FakeClock  # noqa: E402
from hats.core.config import load_config  # noqa: E402
from hats.core.models import Candle, Instrument, Timeframe  # noqa: E402
from hats.core.trading_core import Action, FillEvent  # noqa: E402
from hats.indicators import atr as atr_indicator  # noqa: E402
from hats.storage.store import StateStore  # noqa: E402
from hats.strategy import WEIGHTS_M5, WEIGHTS_M15, component_signals, score_series  # noqa: E402

INSTRUMENT = Instrument(symbol="IMOEXF", figi="FUTIMOEXF000", ticker="IMOEXF", class_code="SPBFUT", lot=1,
                        min_price_increment=Decimal("0.5"), point_value=Decimal("10"))
N_BARS = 1500
WARMUP = 59


def load(tf: str) -> pd.DataFrame:
    raw = pd.read_parquet(ROOT / "data" / "candles" / f"IMOEXF_{tf}.parquet")
    df = pd.DataFrame(
        {
            "open": raw["open"].astype(float).to_numpy(),
            "high": raw["high"].astype(float).to_numpy(),
            "low": raw["low"].astype(float).to_numpy(),
            "close": raw["close"].astype(float).to_numpy(),
            "volume": raw["volume"].astype(float).to_numpy(),
            "volume_buy": raw["volume_buy"].astype(float).to_numpy(),
            "volume_sell": raw["volume_sell"].astype(float).to_numpy(),
        },
        index=pd.to_datetime(raw["open_time"], utc=True),
    ).sort_index()
    return df[~df.index.duplicated(keep="last")]


def to_candles(df: pd.DataFrame, tf: Timeframe) -> list[Candle]:
    out: list[Candle] = []
    for ts, row in df.iterrows():
        out.append(Candle("IMOEXF", tf, ts.to_pydatetime(), Decimal(str(row["open"])), Decimal(str(row["high"])),
                          Decimal(str(row["low"])), Decimal(str(row["close"])), Decimal(str(row["volume"])),
                          Decimal(str(row["volume_buy"])), Decimal(str(row["volume_sell"]))))
    return out


class HistMarket(Broker):
    """Serves only candles that are already closed at `now` (open_time < now)."""

    name = "hist"

    def __init__(self, m5: list[Candle], m15: list[Candle]) -> None:
        self._m5 = m5
        self._m15 = m15
        self._price = Decimal(str(m5[-1].close))

    def set_price(self, price: Decimal) -> None:
        self._price = price

    async def get_instrument(self, symbol: str) -> Instrument:
        return INSTRUMENT

    async def get_candles(self, symbol: str, timeframe: Timeframe, start: datetime, end: datetime) -> list[Candle]:
        """Only bars that are closed at `end`: a bar is closed after its full duration."""
        src = self._m5 if timeframe is Timeframe.M5 else self._m15
        duration = timedelta(minutes=5 if timeframe is Timeframe.M5 else 15)
        return [c for c in src if start <= c.open_time and c.open_time + duration <= end]

    async def get_last_price(self, symbol: str) -> Decimal:
        return self._price

    async def get_order_book(self, symbol: str, depth: int = 5) -> Any:
        raise NotImplementedError

    async def get_positions(self) -> Any:
        raise NotImplementedError

    async def get_orders(self) -> Any:
        raise NotImplementedError

    async def get_stop_orders(self) -> Any:
        raise NotImplementedError

    async def place_order(self, request: Any) -> Any:
        raise NotImplementedError

    async def cancel_order(self, order_id: str) -> bool:
        raise NotImplementedError


def sig_tuple(f: FillEvent) -> tuple[str, str, int, str, str]:
    return f.action.value, f.side, f.qty, str(f.price), str(f.fee)


def run_paper(df5: pd.DataFrame, df15: pd.DataFrame, s5: dict[datetime, tuple[float, float, Decimal]],
              s15: dict[datetime, tuple[float, float]]) -> tuple[list[FillEvent], list[dict[str, str]], list[dict[str, Any]]]:
    m5 = to_candles(df5, Timeframe.M5)
    m15 = to_candles(df15, Timeframe.M15)
    market = HistMarket(m5, m15)
    tmp = Path(tempfile.mkdtemp(prefix="hats_parity_"))
    store = StateStore(tmp / "state.sqlite")
    clock = FakeClock(df5.index[WARMUP].to_pydatetime() + timedelta(minutes=5))
    broker = PaperBroker(store, clock, {"IMOEXF": INSTRUMENT}, market_data=market, slippage_ticks=0)

    def signal_fn(frame: pd.DataFrame) -> SignalSnapshot:
        ts = frame.index[-1].to_pydatetime()
        long_s, short_s, atr_v = s5[ts]
        return SignalSnapshot(long_s, short_s, atr_v)

    def m15_fn(frame: pd.DataFrame) -> tuple[float, float]:
        return s15[frame.index[-1].to_pydatetime()]

    cfg = load_config(ROOT / "config" / "default.yaml")
    loop = PaperLoop(cfg=cfg, broker=broker, store=store, clock=clock,
                     settings=LoopSettings(starting_equity=Decimal("400000"), max_quantity=20, cooldown_minutes=60),
                     signal_fn=signal_fn, m15_score_fn=m15_fn, state_path=tmp / "loop_state.json")

    snapshots: list[dict[str, str]] = []
    reports: list[dict[str, Any]] = []

    async def drive() -> None:
        for i in range(WARMUP, len(df5)):
            # trading data has gaps (nights/weekends): pin the clock to each bar's close time
            clock.set(df5.index[i].to_pydatetime() + timedelta(minutes=5))
            # the first price available after the close of bar i is the open of bar i+1
            nxt = df5["open"].iloc[i + 1] if i + 1 < len(df5) else df5["close"].iloc[i]
            broker.set_price("IMOEXF", Decimal(str(nxt)))
            rep = await loop.run_once()
            reports.append(rep)
            snapshots.append(loop.snapshot(Decimal(str(df5["close"].iloc[i]))))

    asyncio.run(drive())
    store.close()
    return loop.fills, snapshots, reports


def main() -> int:
    df5 = load("5m").iloc[-N_BARS:]
    df15 = load("15m")

    sig5 = component_signals(df5)
    long5 = score_series(sig5, WEIGHTS_M5, "LONG")
    short5 = score_series(sig5, WEIGHTS_M5, "SHORT")
    atr5 = atr_indicator(df5["high"], df5["low"], df5["close"], 14)
    sig15 = component_signals(df15)
    long15 = score_series(sig15, WEIGHTS_M15, "LONG")
    short15 = score_series(sig15, WEIGHTS_M15, "SHORT")

    s5 = {ts.to_pydatetime(): (float(long5.loc[ts]), float(short5.loc[ts]),
                               Decimal(str(float(atr5.loc[ts])))) for ts in df5.index}
    s15 = {ts.to_pydatetime(): (float(long15.loc[ts]), float(short15.loc[ts])) for ts in df15.index}

    cfg = BacktestConfig(entry_score=65.0, exit_score=75.0, confirm_score=75.0, add_min_profit_pct=0.25,
                         stop_atr=1.5, trail_atr=2.0, risk_pct=1.0, max_quantity=20,
                         commission_rate=Decimal("0.00025"), slippage_ticks=0, starting_equity=Decimal("400000"),
                         max_drawdown_pct=10.0, max_daily_loss_pct=2.0, max_weekly_loss_pct=5.0,
                         cooldown_minutes=60.0)
    win = df5.iloc[WARMUP:]
    conf_long = pd.Series(_confirm_series(df15, win.index, long15), index=win.index)
    conf_short = pd.Series(_confirm_series(df15, win.index, short15), index=win.index)
    bt = run_backtest(win, long5.iloc[WARMUP:], short5.iloc[WARMUP:], atr5.iloc[WARMUP:], cfg,
                      confirm_long_score=conf_long, confirm_short_score=conf_short, trace=True)

    pp_fills, snapshots, reports = run_paper(df5, df15, s5, s15)

    # backtest closes the last open position at the last close (end_of_data) - the paper loop does not
    bt_fills = list(bt.fills)
    trailing_close: FillEvent | None = None
    if len(bt_fills) == len(pp_fills) + 1 and bt_fills[-1].action is Action.EXIT:
        trailing_close = bt_fills[-1]
        bt_fills = bt_fills[:-1]

    bt_seq = [sig_tuple(f) for f in bt_fills]
    pp_seq = [sig_tuple(f) for f in pp_fills]
    identical_fills = bt_seq == pp_seq

    # timestamp equality: stop exits are labelled with the bar open in the backtest and with the bar close
    # time in the paper loop (the loop only learns about the hit when the bar is closed)
    ts_equal = sum(1 for a, b in zip(bt_fills, pp_fills, strict=False) if a.ts == b.ts)
    ts_shifted = sum(1 for a, b in zip(bt_fills, pp_fills, strict=False) if a.ts + timedelta(minutes=5) == b.ts)

    # state after every ENTER/ADD fill: pair the k-th such paper fill with the k-th backtest after_fill record
    after_fill = [e for e in bt.state_log if e["phase"] == "after_fill"]
    state_checks: list[dict[str, str]] = []
    mismatch_states = 0
    snap_by_fill: list[dict[str, str]] = []
    fi = 0
    for i, rep in enumerate(reports):
        while fi < len(pp_fills) and fi < sum(1 for _ in range(0)) :
            break
        # one cycle can execute at most one fill
        if rep.get("action") in ("opened", "added", "exit_stop", "exit_opposite", "emergency_exit") and fi < len(pp_fills):
            snap_by_fill.append(snapshots[i])
            fi += 1
    j = 0
    for f, snap in zip(pp_fills, snap_by_fill, strict=False):
        if f.action in (Action.ENTER, Action.ADD):
            if j < len(after_fill):
                bt_state = after_fill[j]
                fields = {"psm": snap["psm"], "qty": snap["qty"], "stop": snap["stop"],
                          "realized": snap["realized"], "fees": snap["fees"]}
                expected = {"psm": bt_state["psm"], "qty": bt_state["qty"], "stop": bt_state["stop"],
                            "realized": bt_state["realized"], "fees": bt_state["fees"]}
                ok = all(fields[k] == expected[k] for k in fields)
                if not ok:
                    mismatch_states += 1
                state_checks.append({"fill": f.action.value, "ok": str(ok), "paper": json.dumps(fields),
                                     "backtest": json.dumps(expected)})
            j += 1

    # exit reason parity
    bt_reasons = [t.reason for t in bt.trades if t.reason != "end_of_data"]
    pp_reasons = [{"exit_stop": "stop", "exit_opposite": "opposite"}.get(r.get("action", ""), "")
                  for r in reports if r.get("action") in ("exit_stop", "exit_opposite")]
    reasons_ok = bt_reasons == pp_reasons

    last_bt = [e for e in bt.state_log if e["phase"] == "end_bar"][-1]
    last_pp = snapshots[-1]
    final_ok = (last_bt["qty"] == last_pp["qty"] and last_bt["realized"] == last_pp["realized"]
                and last_bt["fees"] == last_pp["fees"] and last_bt["psm"] == last_pp["psm"])

    # --- per-fill fee parity, cumulative fees, and full financial snapshot at the last closed bar
    fees_bt = [f.fee for f in bt_fills]
    fees_pp = [f.fee for f in pp_fills]
    fees_identical = fees_bt == fees_pp
    cum_bt: list[Decimal] = []
    cum_pp: list[Decimal] = []
    acc = Decimal("0")
    for v in fees_bt:
        acc += v
        cum_bt.append(acc)
    acc = Decimal("0")
    for v in fees_pp:
        acc += v
        cum_pp.append(acc)
    cumulative_identical = cum_bt == cum_pp
    bt_fin = {"qty": last_bt["qty"], "avg": last_bt["avg"], "realized": last_bt["realized"],
              "unrealized": last_bt["unrealized"], "fees": last_bt["fees"], "funding": last_bt["funding"],
              "cash": last_bt["cash"], "equity": last_bt["equity"], "used_margin": last_bt["used_margin"],
              "free_margin": last_bt["free_margin"], "psm": last_bt["psm"]}
    pp_fin = {k: last_pp[k] for k in bt_fin}
    fin_mismatch = {k: {"backtest": bt_fin[k], "paper": pp_fin[k]} for k in bt_fin if bt_fin[k] != pp_fin[k]}
    financial_identical = not fin_mismatch

    # --- timing audit of the shifted fills
    shifted = [(a, b) for a, b in zip(bt_fills, pp_fills, strict=False) if a.ts != b.ts]
    timing = {
        "fills_with_shift": len(shifted),
        "shift_minutes": 5,
        "all_shifted_are_exits": all(a.action is Action.EXIT for a, _ in shifted),
        "prices_identical_for_shifted": all(a.price == b.price for a, b in shifted),
        "backtest_fill_time": "execution bar open_time (stop level is checked against that bar's low/high)",
        "paper_fill_time": "bar close time (the loop only sees the closed bar; stop level is the same, set before the bar)",
        "max_abs_price_diff_shifted": str(max((abs(a.price - b.price) for a, b in shifted), default=Decimal("0"))),
    }

    out = {
        "bars": int(len(win)),
        "period": [str(win.index[0]), str(win.index[-1])],
        "config": {"entry_score": 65.0, "exit_score": 75.0, "confirm_score": 75.0, "risk_pct": 1.0,
                   "max_quantity": 20, "stop_atr": 1.5, "trail_atr": 2.0, "commission_rate": "0.00025",
                   "slippage_ticks": 0, "cooldown_minutes": 60.0},
        "backtest": {"fills": len(bt_fills), "trades": len(bt.trades), "adds": bt.adds,
                     "fees": str(sum(fees_bt, Decimal("0"))),
                     "fees_including_end_of_data_close": str(sum((t.fees for t in bt.trades), Decimal("0"))),
                     "final_equity": str(bt.final_equity), "halted": bt.halted, "financials": bt_fin},
        "paper": {"fills": len(pp_fills), "adds": sum(1 for f in pp_fills if f.action is Action.ADD),
                  "fees": last_pp["fees"], "realized": last_pp["realized"], "psm": last_pp["psm"],
                  "financials": pp_fin},
        "parity": {
            "fills_identical": identical_fills,
            "fees_per_fill_identical": fees_identical,
            "cumulative_fees_identical": cumulative_identical,
            "cumulative_fees_last": str(cum_bt[-1]) if cum_bt else "0",
            "financial_identical": financial_identical,
            "financial_mismatch": fin_mismatch,
            "timing_audit": timing,
            "ts_equal": ts_equal, "ts_shifted_by_bar_close": ts_shifted,
            "state_checks": len(state_checks), "state_mismatches": mismatch_states,
            "exit_reasons_identical": reasons_ok,
            "final_state_identical": final_ok,
            "backtest_end_of_data_close_fill": str(trailing_close) if trailing_close else None,
            "fills_compared": len(bt_fills),
            "samples": state_checks[:5],
        },
        "paper_reports": {},
    }
    actions: dict[str, int] = {}
    for r in reports:
        actions[r.get("action", "?")] = actions.get(r.get("action", "?"), 0) + 1
    out["paper_reports"]["actions"] = actions
    if not identical_fills:
        for k, (a, b) in enumerate(zip(bt_seq, pp_seq, strict=False)):
            if a != b:
                out["paper_reports"]["first_fill_mismatch"] = {"index": k, "backtest": a, "paper": b}
                break
    if not reasons_ok:
        out["paper_reports"]["reason_mismatch"] = {"backtest": bt_reasons[:20], "paper": pp_reasons[:20]}

    path = ROOT / "reports" / "PHASE6A2_PARITY_RESULTS.json"
    path.write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(out["parity"], ensure_ascii=False, indent=1)[:2500])
    print("backtest", out["backtest"])
    print("paper", out["paper"])
    print("actions", actions)
    return 0 if (identical_fills and fees_identical and cumulative_identical and financial_identical
                 and mismatch_states == 0 and reasons_ok and final_ok) else 1


def _confirm_series(df15: pd.DataFrame, index: pd.DatetimeIndex, score: pd.Series) -> list[float]:
    """M15 score available only after the M15 bar closes (as-of, no lookahead)."""
    avail = pd.Series(score.to_numpy(), index=score.index + pd.Timedelta(minutes=15))
    avail = avail[~avail.index.duplicated()].sort_index()
    # the M5 bar evaluates its signal at its close (open_time + 5 minutes), not at its open
    return [float(v) for v in avail.reindex(index + pd.Timedelta(minutes=5), method="ffill").to_numpy()]


if __name__ == "__main__":
    raise SystemExit(main())
