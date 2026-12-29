#!/usr/bin/env python3
"""Phase 5 cross-market hypotheses: H15 Fair Basis Deviation, H14 Futures/Index Lead-Lag, H19 Cross-Asset."""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from hats.market_data.cross_market import asof_available, stale_mask  # noqa: E402

R = ROOT / "reports"
SRC = ROOT / "data" / "candles"
COST_PCT = 200.0 * 0.00025 + 100.0 * (2.0 * 0.5 / 2100.0)  # ~0.0976% round trip
H = (1, 3, 6, 12, 24, 48, 96)


def load(name: str) -> pd.DataFrame:
    raw = pd.read_parquet(SRC / name)
    d = pd.DataFrame({c: raw[c].astype(float).to_numpy() for c in ("open", "high", "low", "close", "volume")},
                     index=pd.to_datetime(raw["open_time"], utc=True)).sort_index()
    return d[~d.index.duplicated(keep="last")]


def non_overlap(pos: np.ndarray, h: int) -> np.ndarray:
    keep: list[int] = []
    last = -10**9
    for p in pos:
        if p >= last + h:
            keep.append(int(p))
            last = int(p)
    return np.asarray(keep, dtype=np.int64)


def stats(pos: np.ndarray, gross: np.ndarray, h: int, label: str) -> dict[str, object] | None:
    p = non_overlap(pos[np.isfinite(gross[pos])], h)
    if len(p) < 30:
        return None
    g = gross[p]
    net = g - COST_PCT
    t = float(net.mean() / (net.std(ddof=1) / math.sqrt(len(net))))
    return {"hypothesis": label, "h_bars": h, "n": len(p), "gross": float(g.mean()), "net": float(net.mean()),
            "t": t, "p_one": float(0.5 * math.erfc(t / math.sqrt(2.0))),
            "ci_lo": float(net.mean() - 1.96 * net.std(ddof=1) / math.sqrt(len(net))),
            "ci_hi": float(net.mean() + 1.96 * net.std(ddof=1) / math.sqrt(len(net)))}


def main() -> int:
    fut = load("IMOEXF_5m.parquet")
    if not (SRC / "IMOEX_5m.parquet").exists():
        print("IMOEX data missing")
        return 1
    idx = load("IMOEX_5m.parquet")

    # as-of alignment: IMOEX bar becomes known 5 minutes after its open_time
    idx_close = asof_available(fut.index, idx["close"], pd.Timedelta(minutes=5))
    idx_open = asof_available(fut.index, idx["open"], pd.Timedelta(minutes=5))
    stale = stale_mask(fut.index, idx["close"], pd.Timedelta(minutes=5), pd.Timedelta(minutes=30))
    ok = idx_close.notna() & ~stale & (idx_close > 0)

    frame = pd.DataFrame({"fut_close": fut["close"], "fut_open": fut["open"], "idx_close": idx_close,
                          "idx_open": idx_open, "ok": ok}, index=fut.index)
    frame["basis_pct"] = (frame["fut_close"] / frame["idx_close"] - 1.0) * 100.0
    b = frame["basis_pct"].where(ok)
    frame["basis_z"] = (b - b.rolling(60, min_periods=30).mean()) / b.rolling(60, min_periods=30).std(ddof=0)
    frame["idx_ret"] = np.log(frame["idx_close"] / frame["idx_close"].shift(1)) * 100.0
    frame["fut_ret"] = np.log(frame["fut_close"] / frame["fut_close"].shift(1)) * 100.0
    frame.to_parquet(R / "CROSS_MARKET_DATA.parquet")

    close = fut["close"].to_numpy(dtype=float)
    opn = fut["open"].to_numpy(dtype=float)
    n = len(fut)
    entry = np.concatenate([opn[1:], [np.nan]])
    fwd = {}
    for h in H:
        a = np.full(n, np.nan)
        m = np.arange(n) + h < n
        a[m] = (close[np.arange(n)[m] + h] / entry[m] - 1.0) * 100.0
        fwd[h] = a

    rows: list[dict[str, object]] = []
    # H15 Fair Basis Deviation: rich futures (z>2) -> SHORT, cheap (z<-2) -> LONG
    z = frame["basis_z"].to_numpy(dtype=float)
    long_pos = np.flatnonzero(np.nan_to_num(z, nan=0.0) <= -2.0)
    short_pos = np.flatnonzero(np.nan_to_num(z, nan=0.0) >= 2.0)
    for h in H:
        for side, pos in (("LONG", long_pos), ("SHORT", short_pos)):
            g = fwd[h] * (1.0 if side == "LONG" else -1.0)
            st = stats(pos, g, h, f"H15 {side}")
            if st:
                rows.append(st)
    # H14 Lead-Lag: IMOEX moves strongly and futures lag -> trade futures in the same direction
    ir = frame["idx_ret"].to_numpy(dtype=float)
    fr = frame["fut_ret"].to_numpy(dtype=float)
    sig = np.nanstd(ir)
    lead_long = np.flatnonzero((ir > 2.0 * sig) & (fr < 0.5 * sig))
    lead_short = np.flatnonzero((ir < -2.0 * sig) & (fr > -0.5 * sig))
    for h in H:
        for side, pos in (("LONG", lead_long), ("SHORT", lead_short)):
            g = fwd[h] * (1.0 if side == "LONG" else -1.0)
            st = stats(pos, g, h, f"H14 {side}")
            if st:
                rows.append(st)
    res = pd.DataFrame(rows)
    if len(res):
        # BH correction
        p = res["p_one"].to_numpy()
        order = np.argsort(p)
        adj = p[order] * len(p) / np.arange(1, len(p) + 1)
        adj = np.minimum.accumulate(adj[::-1])[::-1]
        out = np.empty(len(p))
        out[order] = np.clip(adj, 0, 1)
        res["p_bh"] = out
    res.to_parquet(R / "CROSS_MARKET_RESULTS.parquet", index=False)

    # lead-lag correlations
    lead_lag = {}
    for k in range(0, 4):
        if k == 0:
            lead_lag["corr(idx_t, fut_t)"] = float(np.corrcoef(ir, fr)[0, 1])
        else:
            lead_lag[f"corr(idx_t, fut_t+{k})"] = float(pd.Series(ir).corr(pd.Series(fr).shift(-k)))
            lead_lag[f"corr(fut_t, idx_t+{k})"] = float(pd.Series(fr).corr(pd.Series(ir).shift(-k)))
    res.to_parquet(R / "CROSS_MARKET_RESULTS.parquet", index=False)
    (R / "cross_market.json").write_text(json.dumps(
        {"bars_fut": n, "bars_imoex": len(idx), "aligned_share": float(ok.mean()),
         "lead_lag": lead_lag, "rows": int(len(res)),
         "positive_net": int((res["net"] > 0).sum()) if len(res) else 0,
         "min_p_bh": float(res["p_bh"].min()) if len(res) else None}, ensure_ascii=False, indent=2),
        encoding="utf-8")
    print(res.sort_values("net", ascending=False).head(12).to_string(index=False))
    print(json.dumps(lead_lag, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
