"""Event-driven backtest over closed bars.

Signal from bar i-1 (its close) is executed at bar i open (no lookahead).
Stops are checked intrabar with the conservative assumption that the stop is hit
when low<=stop (LONG) or high>=stop (SHORT). Trailing uses the bar's extreme.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import cast

import numpy as np
import pandas as pd

from hats.backtesting.fill_simulator import CostModel


@dataclass(frozen=True)
class BacktestConfig:
    point_value: Decimal = Decimal("10")
    tick_size: Decimal = Decimal("0.5")
    commission_rate: Decimal = Decimal("0.00025")
    slippage_ticks: int = 1
    stop_atr: float = 1.5
    trail_atr: float = 2.0
    entry_score: float = 65.0
    exit_score: float = 75.0
    starting_equity: Decimal = Decimal("400000")
    risk_pct: float = 0.5
    max_quantity: int = 40
    max_drawdown_pct: float | None = 10.0  # halt new entries once DD from peak reaches this % (RISK_POLICY)
    max_daily_loss_pct: float | None = 2.0
    max_weekly_loss_pct: float | None = 5.0
    go_per_contract: Decimal | None = None  # initial margin per contract (ГО); None -> not modelled
    margin_buffer: float = 1.25


@dataclass
class Trade:
    side: str
    entry_time: datetime
    exit_time: datetime
    entry_price: Decimal
    exit_price: Decimal
    quantity: int
    pnl: Decimal
    fees: Decimal
    reason: str
    bars: int


@dataclass
class BacktestResult:
    trades: list[Trade] = field(default_factory=list)
    equity_curve: pd.Series = field(default_factory=pd.Series)
    final_equity: Decimal = Decimal("0")
    starting_equity: Decimal = Decimal("0")
    halted: bool = False  # True if the drawdown limit stopped new entries


def _size(equity: Decimal, stop_distance: Decimal, cfg: BacktestConfig) -> int:
    if stop_distance <= 0 or equity <= 0:
        return 0
    budget = equity * Decimal(str(cfg.risk_pct)) / Decimal("100")
    per_contract = stop_distance * cfg.point_value
    if per_contract <= 0:
        return 0
    qty = int(budget // per_contract)
    # no forced 1-lot floor: if the risk budget cannot pay for one contract -> no trade
    qty = min(qty, cfg.max_quantity)
    if cfg.go_per_contract is not None and cfg.go_per_contract > 0:
        cap = int(equity // (cfg.go_per_contract * Decimal(str(cfg.margin_buffer))))
        qty = max(min(qty, cap), 0)
    return qty


def run_backtest(
    df: pd.DataFrame,
    long_score: pd.Series,
    short_score: pd.Series,
    atr_series: pd.Series,
    cfg: BacktestConfig | None = None,
) -> BacktestResult:
    cfg = cfg or BacktestConfig()
    cost = CostModel(cfg.commission_rate, cfg.slippage_ticks, cfg.tick_size)
    equity = cfg.starting_equity
    eq_points: list[float] = []
    trades: list[Trade] = []

    pos: dict[str, object] | None = None
    peak = cfg.starting_equity
    halted = False
    blocked_day = False
    blocked_week = False
    cur_day: object = None
    cur_week: str | None = None
    day_anchor = cfg.starting_equity
    week_anchor = cfg.starting_equity
    n = len(df)
    for i in range(1, n):
        row = df.iloc[i]
        bar_time = df.index[i]

        if pos is not None:
            side = str(pos["side"])
            stop = Decimal(str(pos["stop"]))
            qty = int(str(pos["qty"]))
            entry = Decimal(str(pos["entry"]))
            hit = float(row["low"]) <= float(stop) if side == "LONG" else float(row["high"]) >= float(stop)
            if hit:
                exit_px = cost.fill_price(stop, "SELL" if side == "LONG" else "BUY", is_entry=False)
                fee = Decimal(str(pos["fee"])) + cost.commission(exit_px, qty, cfg.point_value)
                sign = Decimal("1") if side == "LONG" else Decimal("-1")
                pnl = (exit_px - entry) * cfg.point_value * Decimal(qty) * sign - fee
                equity += pnl
                trades.append(
                    Trade(side, cast(datetime, pos["entry_time"]), bar_time, entry, exit_px, qty, pnl, fee, "stop",
                          i - int(str(pos["entry_i"])))
                )
                pos = None
            else:
                atr_v = float(atr_series.iloc[i]) if np.isfinite(atr_series.iloc[i]) else 0.0
                if atr_v > 0:
                    if side == "LONG":
                        cand = Decimal(str(row["high"])) - Decimal(str(cfg.trail_atr * atr_v))
                        stop = max(stop, cand)
                    else:
                        cand = Decimal(str(row["low"])) + Decimal(str(cfg.trail_atr * atr_v))
                        stop = min(stop, cand)
                    pos["stop"] = str(stop)
                # opposite confirmation exit at close
                ls_i = float(short_score.iloc[i]) if np.isfinite(short_score.iloc[i]) else np.nan
                if side == "LONG" and ls_i >= cfg.exit_score:
                    exit_px = cost.fill_price(Decimal(str(row["close"])), "SELL", is_entry=False)
                    fee = Decimal(str(pos["fee"])) + cost.commission(exit_px, qty, cfg.point_value)
                    pnl = (exit_px - entry) * cfg.point_value * Decimal(qty) - fee
                    equity += pnl
                    trades.append(Trade(side, cast(datetime, pos["entry_time"]), bar_time, entry, exit_px, qty, pnl, fee,
                                        "opposite", i - int(str(pos["entry_i"]))))
                    pos = None

        if pos is None and i >= 2 and not halted and not blocked_day and not blocked_week:
            atr_prev = float(atr_series.iloc[i - 1]) if np.isfinite(atr_series.iloc[i - 1]) else 0.0
            ls = float(long_score.iloc[i - 1]) if np.isfinite(long_score.iloc[i - 1]) else np.nan
            ss = float(short_score.iloc[i - 1]) if np.isfinite(short_score.iloc[i - 1]) else np.nan
            side = ""
            if np.isfinite(ls) and ls >= cfg.entry_score and (not np.isfinite(ss) or ls >= ss):
                side = "LONG"
            elif np.isfinite(ss) and ss >= cfg.entry_score:
                side = "SHORT"
            if side and atr_prev > 0:
                entry_px = cost.fill_price(Decimal(str(row["open"])), "BUY" if side == "LONG" else "SELL",
                                            is_entry=True)
                stop_dist = Decimal(str(cfg.stop_atr * atr_prev))
                stop_px = entry_px - stop_dist if side == "LONG" else entry_px + stop_dist
                qty = _size(equity, stop_dist, cfg)
                if qty > 0:
                    fee = cost.commission(entry_px, qty, cfg.point_value)
                    pos = {"side": side, "entry": str(entry_px), "stop": str(stop_px), "qty": qty,
                           "entry_time": bar_time, "entry_i": i, "fee": str(fee)}
        # mark-to-market equity (realised + unrealised)
        if pos is not None:
            q_ = int(str(pos["qty"]))
            e_ = Decimal(str(pos["entry"]))
            sgn = Decimal("1") if str(pos["side"]) == "LONG" else Decimal("-1")
            unreal = (Decimal(str(row["close"])) - e_) * cfg.point_value * Decimal(q_) * sgn
        else:
            unreal = Decimal("0")
        mtm = equity + unreal
        day_key = bar_time.date()
        week_key = bar_time.strftime("%G-%V")
        if cur_day != day_key:
            cur_day, day_anchor, blocked_day = day_key, mtm, False
        if cur_week != week_key:
            cur_week, week_anchor, blocked_week = week_key, mtm, False
        if (cfg.max_daily_loss_pct is not None and day_anchor > 0
                and float((day_anchor - mtm) / day_anchor * Decimal("100")) >= cfg.max_daily_loss_pct):
            blocked_day = True
        if (cfg.max_weekly_loss_pct is not None and week_anchor > 0
                and float((week_anchor - mtm) / week_anchor * Decimal("100")) >= cfg.max_weekly_loss_pct):
            blocked_week = True
        if equity > peak:
            peak = equity
        if (cfg.max_drawdown_pct is not None and peak > 0
                and float((peak - equity) / peak * Decimal("100")) >= cfg.max_drawdown_pct):
            halted = True
        eq_points.append(float(mtm))

    # close any remaining position at the last close
    if pos is not None:
        side = str(pos["side"])
        entry = Decimal(str(pos["entry"]))
        qty = int(str(pos["qty"]))
        last_close = Decimal(str(df.iloc[-1]["close"]))
        exit_px = cost.fill_price(last_close, "SELL" if side == "LONG" else "BUY", is_entry=False)
        fee = Decimal(str(pos["fee"])) + cost.commission(exit_px, qty, cfg.point_value)
        sign = Decimal("1") if side == "LONG" else Decimal("-1")
        pnl = (exit_px - entry) * cfg.point_value * Decimal(qty) * sign - fee
        equity += pnl
        trades.append(Trade(side, cast(datetime, pos["entry_time"]), df.index[-1], entry, exit_px, qty, pnl, fee,
                            "end_of_data", n - int(str(pos["entry_i"]))))

    curve = pd.Series(eq_points, index=df.index[1:])
    return BacktestResult(trades=trades, equity_curve=curve, final_equity=equity,
                          starting_equity=cfg.starting_equity, halted=halted)
