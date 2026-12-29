"""Report helpers: markdown tables and the final verdict string."""

from __future__ import annotations

import pandas as pd


def markdown_table(df: pd.DataFrame, cols: list[str], float_cols: set[str] | None = None,
                   floatfmt: str = "{:.4f}") -> str:
    float_cols = float_cols or set()
    if df.empty:
        return "_нет строк_"
    lines = ["| " + " | ".join(cols) + " |", "|" + "|".join(["---"] * len(cols)) + "|"]
    for _, row in df.iterrows():
        cells = []
        for c in cols:
            v = row[c]
            if c in float_cols and isinstance(v, (int, float)):
                cells.append(floatfmt.format(v))
            else:
                cells.append(str(v))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def verdict(results: pd.DataFrame, alpha: float = 0.05, min_obs: int = 100) -> str:
    """Return 'NO EDGE FOUND' unless some (hypothesis, side, horizon) passes net EV > 0 with BH p < alpha."""
    if results.empty:
        return "NO EDGE FOUND"
    sig = results[(results["p_bh"] < alpha) & (results["n"] >= min_obs) & (results["net"] > 0)]
    if sig.empty:
        return "NO EDGE FOUND"
    best = sig.sort_values("net", ascending=False).iloc[0]
    return (f"EDGE CANDIDATE: {best['hypothesis']} {best['side']} h={int(best['horizon'])} "
            f"net={best['net']:.4f}% p_bh={best['p_bh']:.4g} n={int(best['n'])}")
