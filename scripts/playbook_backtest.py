"""HATS Practical Trading System — бэктест S1/S2/S3/Adaptive через Unified Trading Core."""

from __future__ import annotations

import json
import sys
from dataclasses import asdict, is_dataclass
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hats.backtesting.engine import BacktestConfig, run_backtest  # noqa: E402
from hats.strategy import playbook as pb  # noqa: E402

DATA = Path(__file__).resolve().parents[1] / "data" / "candles" / "IMOEXF_5m.parquet"
OUT = Path(__file__).resolve().parents[1] / "reports"
HOLDOUT = pd.Timestamp("2026-07-01").date()
TICK = 0.5
TARGETS = {"base_009": 0.0009, "stress_015": 0.0015}


def load() -> pd.DataFrame:
    d = pd.read_parquet(DATA)
    d["ts"] = pd.to_datetime(d["open_time"], utc=True)
    for c in ("open", "high", "low", "close", "volume"):
        d[c] = pd.to_numeric(d[c], errors="coerce").astype(float)
    d = d[d["is_complete"]].drop_duplicates("ts").set_index("ts").sort_index()
    d = d[d.index.tz_convert("Europe/Moscow").date < HOLDOUT]
    return d[["open", "high", "low", "close", "volume"]]


def cfg_for(target_pct: float, avg_price: float, **over) -> BacktestConfig:
    from dataclasses import replace
    slip = 2 * TICK / avg_price
    comm = Decimal(str(round(max((target_pct - slip) / 2.0, 0.0), 8)))
    opts = {"commission_rate": comm, "slippage_ticks": 1, "stop_atr": 1.5, "trail_atr": 2.0,
                "entry_score": 65.0, "exit_score": 75.0, "starting_equity": Decimal("400000"),
                "risk_pct": 1.0, "max_quantity": 40, "max_drawdown_pct": 10.0, "max_daily_loss_pct": 2.0,
                "max_weekly_loss_pct": 5.0, "go_per_contract": Decimal("2172"), "add_min_profit_pct": 0.25,
                "confirm_score": 65.0, "max_adds": 1, "cooldown_minutes": 60.0}
    opts.update(over)
    return replace(BacktestConfig(), **opts)


def trade_frame(res) -> pd.DataFrame:
    rows = []
    for t in res.trades:
        d = asdict(t) if is_dataclass(t) else dict(vars(t))
        rows.append(d)
    return pd.DataFrame(rows) if rows else pd.DataFrame()


def metrics(res, cfg: BacktestConfig, tf: pd.DataFrame) -> dict:
    eq = res.equity_curve if isinstance(res.equity_curve, pd.Series) else pd.Series(res.equity_curve)
    net = float(eq.iloc[-1]) - float(cfg.starting_equity)
    peak = eq.cummax()
    dd = float(((eq - peak) / peak).min() * 100)
    daily = eq.resample("1D").last().dropna().pct_change().dropna()
    sharpe = float(daily.mean() / daily.std() * np.sqrt(252)) if len(daily) > 5 and daily.std() > 0 else 0.0
    tr = trade_frame(res)
    out = {"net": round(net, 2), "trades": int(len(tr)), "adds": int(getattr(res, "adds", 0)),
           "maxdd_pct": round(dd, 2), "sharpe": round(sharpe, 2),
           "final_risk_state": str(getattr(res, "final_risk_state", ""))}
    if len(tr):
        pnl_col = next((c for c in ("pnl", "net_pnl", "realized_pnl", "net") if c in tr.columns), None)
        if pnl_col:
            x = tr[pnl_col].astype(float).to_numpy()
            w, ls = x[x > 0].sum(), -x[x <= 0].sum()
            rng = np.random.default_rng(13)
            bs = np.array([x[rng.integers(0, len(x), len(x))].mean() for _ in range(1200)])
            out.update({"pf": round(float(w / ls), 3) if ls > 0 else None,
                        "win_rate": round(float((x > 0).mean() * 100), 1),
                        "expectancy": round(float(x.mean()), 2),
                        "ci_low": round(float(np.quantile(bs, 0.025)), 2),
                        "ci_high": round(float(np.quantile(bs, 0.975)), 2)})
        out["trade_fields"] = list(tr.columns)
    return out


def svg(curves: dict[str, pd.Series], title: str, path: Path) -> None:
    w, h = 860, 240
    vals = np.concatenate([c.to_numpy(float) for c in curves.values()])
    lo, hi = float(np.nanmin(vals)), float(np.nanmax(vals))
    colors = ["#1f77b4", "#d62728", "#2ca02c", "#9467bd"]
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}"><rect width="{w}" height="{h}" fill="white"/>',
             f'<text x="8" y="14" font-family="Arial" font-size="12">{title}</text>']
    for k, (nm, c) in enumerate(curves.items()):
        v = c.to_numpy(float)
        step = max(1, len(v) // 700)
        xs = np.linspace(50, w - 20, len(v))
        pts = " ".join(f"{x:.1f},{30 + (h - 50) * (1 - (val - lo) / max(hi - lo, 1e-6)):.1f}"
                       for x, val in zip(xs[::step], v[::step], strict=False))
        parts.append(f'<polyline fill="none" stroke="{colors[k % 4]}" stroke-width="1.2" points="{pts}"/>')
        parts.append(f'<text x="{w - 190}" y="{30 + 14 * k}" font-family="Arial" font-size="11" fill="{colors[k % 4]}">{nm}</text>')
    parts.append(f'<text x="6" y="34" font-family="Arial" font-size="10">{hi:.0f}</text>')
    parts.append(f'<text x="6" y="{h - 10}" font-family="Arial" font-size="10">{lo:.0f}</text>')
    parts.append("</svg>")
    path.write_text("\n".join(parts), encoding="utf-8")


def main() -> None:
    df = load()
    avg_price = float(df["close"].mean())
    atr_s = pb.atr(df, 14)
    conf_lo, conf_sh = pb.m15_confirm(df)
    variants = {"S1 Trend": pb.s1_trend(df), "S2 Breakout": pb.s2_breakout(df),
                "S3 MeanRev": pb.s3_meanreversion(df), "HATS Adaptive": pb.adaptive(df)}
    rg = pb.regime(df)
    rows, curves = [], {}
    for tname, target in TARGETS.items():
        cfg = cfg_for(target, avg_price)
        for name, (lo, sh) in variants.items():
            res = run_backtest(df, lo, sh, atr_s, cfg, confirm_long_score=conf_lo, confirm_short_score=conf_sh)
            m = metrics(res, cfg, df)
            m.update({"variant": name, "cost_setting": tname, "commission_rate": float(cfg.commission_rate)})
            rows.append(m)
            if tname == "base_009":
                curves[name] = res.equity_curve if isinstance(res.equity_curve, pd.Series) else pd.Series(res.equity_curve)
    # ablation @0.09%: без доборов и без трейлинга
    cfg = cfg_for(0.0009, avg_price)
    for label, over in (("Adaptive: no add", {"max_adds": 0}),
                        ("Adaptive: no trail", {"trail_atr": 99.0}),
                        ("S1: no add", {"max_adds": 0})):
        lo, sh = variants["HATS Adaptive" if label.startswith("Adaptive") else "S1 Trend"]
        res = run_backtest(df, lo, sh, atr_s, cfg_for(0.0009, avg_price, **over),
                           confirm_long_score=conf_lo, confirm_short_score=conf_sh)
        m = metrics(res, cfg, df)
        m.update({"variant": label, "cost_setting": "base_009", "commission_rate": float(cfg.commission_rate)})
        rows.append(m)
    out = pd.DataFrame(rows)
    keep = [c for c in ("variant", "cost_setting", "trades", "adds", "net", "pf", "win_rate", "expectancy",
                        "ci_low", "ci_high", "maxdd_pct", "sharpe", "final_risk_state") if c in out.columns]
    out[keep].to_csv(OUT / "PLAYBOOK_BACKTEST.csv", index=False)
    svg(curves, "HATS Practical: equity @0.09% (400k start)", OUT / "PLAYBOOK_EQUITY.svg")
    reg = rg.value_counts().to_dict()
    (OUT / "PLAYBOOK_SUMMARY.json").write_text(json.dumps(
        {"avg_price": avg_price, "regimes": reg, "rows": out[keep].to_dict("records"),
         "bars": int(len(df)), "from": str(df.index[0]), "to": str(df.index[-1])},
        ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(out[keep].to_string(index=False))
    print("regimes:", reg, "bars:", len(df), df.index[0], df.index[-1])
    print("trade_fields:", rows[0].get("trade_fields"))


if __name__ == "__main__":
    main()
