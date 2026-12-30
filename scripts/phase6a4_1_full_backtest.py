"""Phase 6A.4.1 — full development backtest (data <= 2026-06-30) with trade-event counters.

Uses the ORIGINAL HATS scoring (component_signals + WEIGHTS_M5/WEIGHTS_M15) via run_backtest.
Writes reports/PHASE6A41_FULL_BACKTEST.json and .md. Holdout is never touched.
"""

from __future__ import annotations

import json
import sys
from zoneinfo import ZoneInfo
from collections import Counter
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hats.backtesting.engine import BacktestConfig, run_backtest  # noqa: E402
from hats.core.config import load_config  # noqa: E402
from hats.indicators import atr as atr_indicator  # noqa: E402
from hats.strategy import WEIGHTS_M5, WEIGHTS_M15, component_signals, score_series  # noqa: E402

DATA = ROOT / "data" / "candles" / "IMOEXF_5m.parquet"
OUT = ROOT / "reports"
HOLDOUT = pd.Timestamp("2026-07-01").date()
CAPITAL = 400_000.0


def load() -> pd.DataFrame:
    raw = pd.read_parquet(DATA)
    df = pd.DataFrame(
        {c: raw[c].astype(float).to_numpy()
         for c in ("open", "high", "low", "close", "volume")},
        index=pd.DatetimeIndex(pd.to_datetime(raw["open_time"], utc=True)),
    ).sort_index()
    df = df[~df.index.duplicated(keep="last")]
    return df[df.index.tz_convert("Europe/Moscow").date < HOLDOUT]


def main() -> int:
    app = load_config(ROOT / "config" / "default.yaml")
    df = load()
    # volume_buy/volume_sell are zero before 2025 in the cache: the scoring CVD falls back
    # to the signed-volume proxy when those columns are absent (same code path).
    sig = component_signals(df)
    long_s = score_series(sig, WEIGHTS_M5, "LONG")
    short_s = score_series(sig, WEIGHTS_M5, "SHORT")
    m15 = df.resample("15min", label="left", closed="left").agg(
        {"open": "first", "high": "max", "low": "min", "close": "last", "volume": "sum"}).dropna()
    sig15 = component_signals(m15)
    c15l = score_series(sig15, WEIGHTS_M15, "LONG")
    c15s = score_series(sig15, WEIGHTS_M15, "SHORT")
    c15l.index = c15l.index + pd.Timedelta(minutes=15)
    c15s.index = c15s.index + pd.Timedelta(minutes=15)
    conf_long = c15l.reindex(df.index, method="ffill")
    conf_short = c15s.reindex(df.index, method="ffill")
    atr = atr_indicator(df["high"], df["low"], df["close"], 14)

    cfg = BacktestConfig(
        entry_score=float(app.scaling.entry_score), exit_score=75.0,
        stop_atr=float(app.risk.stop_loss_atr), trail_atr=float(app.risk.trailing_stop_atr),
        risk_pct=float(app.risk.max_trade_risk_pct), max_quantity=40,
        commission_rate=Decimal("0.00025"), slippage_ticks=1,
        go_per_contract=Decimal("20000"), margin_buffer=1.25,
        confirm_score=float(app.scaling.confirmation_score),
        max_drawdown_pct=float(app.risk.max_drawdown_pct),
        max_daily_loss_pct=float(app.risk.max_daily_loss_pct),
        max_weekly_loss_pct=float(app.risk.max_weekly_loss_pct),
        cooldown_minutes=0.0,
    )
    res = run_backtest(df, long_s, short_s, atr, cfg, confirm_long_score=conf_long,
                       confirm_short_score=conf_short, trace=True)

    trades = list(res.trades)
    eq = res.equity_curve if isinstance(res.equity_curve, pd.Series) else pd.Series(res.equity_curve)
    if not isinstance(res.equity_curve, pd.Series):  # keep original timestamps when present
        eq = pd.Series(np.asarray(eq, dtype=float), index=df.index[:len(eq)])
    final = float(res.final_equity)
    net = final - CAPITAL
    peak = eq.cummax()
    dd = float(((eq - peak) / peak).min() * 100)
    daily = eq.resample("1D").last().dropna().pct_change().dropna()
    sharpe = float(daily.mean() / daily.std() * np.sqrt(252)) if len(daily) > 5 and daily.std() > 0 else 0.0
    dn = daily[daily < 0]
    sortino = float(daily.mean() / dn.std() * np.sqrt(252)) if len(dn) > 5 and dn.std() > 0 else 0.0

    pnl_col = "pnl" if hasattr(trades[0], "pnl") else None
    pnls = [float(t.pnl) for t in trades] if pnl_col else []
    wins = [p for p in pnls if p > 0]
    loss = [p for p in pnls if p <= 0]
    pf = float(sum(wins) / -sum(loss)) if loss and sum(wins) > 0 else 0.0
    def _cls(t) -> str:
        r = str(t.reason)
        if r == "stop":
            return "breakeven" if abs(float(t.exit_price) - float(t.entry_price)) < 0.01 * float(t.entry_price) else "stop"
        if r == "opposite":
            return "opposite"
        if r in ("end_of_data", "time"):
            return "end_of_data"
        return r
    reasons = Counter(_cls(t) for t in trades)
    msk = lambda x: x.astimezone(ZoneInfo("Europe/Moscow")).date()  # noqa: E731
    overnight = sum(1 for t in trades if msk(t.entry_time) != msk(t.exit_time))
    end_bars = [e for e in (res.state_log or []) if e.get("phase") == "end_bar"]
    risk_states = Counter(e.get("risk") for e in end_bars)
    first_restr = next((e for e in end_bars if e.get("risk") == "RESTRICTED"), None)
    if first_restr is not None:
        first_restr = {k: first_restr.get(k) for k in
                       ("ts", "event_ts", "risk", "lifetime_dd", "epoch_dd", "daily_loss", "weekly_loss",
                        "recovery_attempts", "recovery_loss", "restrictions", "multiplier", "qty")}
    restrictions = Counter()
    for e in (res.state_log or []):
        for code in str(e.get("restrictions", "")).replace("[", "").replace("]", "").replace("'", "").split(", "):
            if code and code != "None":
                restrictions[code] += 1

    out = {
        "period": [str(df.index[0]), str(df.index[-1])], "bars_m5": int(len(df)),
        "config": {"entry_score": cfg.entry_score, "confirm_score": cfg.confirm_score,
                   "stop_atr": cfg.stop_atr, "trail_atr": cfg.trail_atr, "risk_pct": cfg.risk_pct,
                   "max_quantity": cfg.max_quantity, "commission_rate": str(cfg.commission_rate),
                   "slippage_ticks": cfg.slippage_ticks, "go_per_contract": str(cfg.go_per_contract),
                   "margin_buffer": cfg.margin_buffer, "max_drawdown_pct": cfg.max_drawdown_pct},
        "capital_start": CAPITAL, "capital_end": round(final, 2), "net_pnl": round(net, 2),
        "return_pct": round(net / CAPITAL * 100, 3), "max_drawdown_pct": round(dd, 3),
        "profit_factor": round(pf, 3), "sharpe": round(sharpe, 2), "sortino": round(sortino, 2),
        "trades": len(trades), "adds": int(getattr(res, "adds", 0)),
        "entries": sum(1 for f in res.fills if str(getattr(f.action, "name", f.action)) == "ENTER"),
        "winning_trades": len(wins), "losing_trades": len(loss),
        "avg_win": round(sum(wins) / len(wins), 2) if wins else 0.0,
        "avg_loss": round(sum(loss) / len(loss), 2) if loss else 0.0,
        "expectancy": round(sum(pnls) / len(pnls), 2) if pnls else 0.0,
        "fees_total": round(float(getattr(res, "fees_total", 0.0)), 2),
        "fills": len(getattr(res, "fills", [])),
        "exits_by_reason": dict(reasons), "overnight_carries": overnight,
        "final_risk_state": str(getattr(res, "final_risk_state", "")),
        "risk_state_bars": dict(risk_states), "restriction_hits": dict(restrictions),
        "halted": bool(getattr(res, "halted", False)),
        "first_restricted_end_bar": first_restr,
    }
    pnl_sum = sum(pnls) if pnls else 0.0
    fee_sum = sum(float(f.fee) for f in res.fills)
    out["reconciliation"] = {
        "final_equity_minus_start_minus_pnl": round(final - CAPITAL - pnl_sum, 2),
        "fees_field_minus_fill_fees": round(float(getattr(res, "fees_total", 0.0)) - fee_sum, 2),
        "equity_curve_end_minus_final_equity": round(float(eq.iloc[-1]) - final, 2),
    }
    (OUT / "PHASE6A41_FULL_BACKTEST.json").write_text(json.dumps(out, ensure_ascii=False, indent=2),
                                                       encoding="utf-8")
    print(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
