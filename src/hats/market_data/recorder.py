"""Market data recorder (READ ONLY): append-only parquet, event/receive time, dedupe, lag control.

No trading calls exist in this module; it only stores what a read-only poller returns.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd

KEY_COLUMNS = ("source", "kind", "symbol", "event_time")


def _utc_now() -> datetime:
    return datetime.now(UTC)


class MarketDataRecorder:
    """Stores snapshots/rows to `<root>/<kind>.parquet` with dedupe by (source, kind, symbol, event_time)."""

    def __init__(self, root: str | Path, *, max_lag_seconds: float = 5.0) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.max_lag_seconds = max_lag_seconds
        self.stats: dict[str, int] = {"written": 0, "duplicates": 0, "late": 0, "rows_in": 0}

    def _path(self, kind: str) -> Path:
        return self.root / f"{kind}.parquet"

    def record(self, rows: list[dict[str, Any]], *, kind: str, source: str) -> int:
        """Append rows; each row needs `symbol` and `event_time` (ISO-8601 UTC)."""
        if not rows:
            return 0
        now = _utc_now()
        prepared: list[dict[str, Any]] = []
        for r in rows:
            row = dict(r)
            row["kind"] = kind
            row["source"] = source
            row["receive_time"] = now.isoformat()
            ev = pd.Timestamp(row["event_time"])
            if ev.tzinfo is None:
                raise ValueError("event_time must be timezone-aware (UTC)")
            lag = (now - ev.to_pydatetime()).total_seconds()
            row["lag_seconds"] = lag
            if lag > self.max_lag_seconds:
                self.stats["late"] += 1
            prepared.append(row)
        new = pd.DataFrame(prepared)
        path = self._path(kind)
        if path.exists():
            old = pd.read_parquet(path)
            before = len(old)
            combined = pd.concat([old, new], ignore_index=True)
        else:
            before = 0
            combined = new
        combined = combined.drop_duplicates(subset=list(KEY_COLUMNS), keep="first")
        added = len(combined) - before
        self.stats["duplicates"] += max(len(prepared) - added, 0)
        self.stats["written"] += added
        self.stats["rows_in"] += len(prepared)
        combined.to_parquet(path, index=False)
        return added

    def read(self, kind: str) -> pd.DataFrame:
        path = self._path(kind)
        if not path.exists():
            return pd.DataFrame()
        return pd.read_parquet(path)

    def quality_report(self) -> dict[str, Any]:
        out: dict[str, Any] = {"stats": dict(self.stats), "kinds": {}}
        for path in sorted(self.root.glob("*.parquet")):
            df = pd.read_parquet(path)
            lags = df["lag_seconds"].astype(float) if "lag_seconds" in df else pd.Series(dtype=float)
            out["kinds"][path.stem] = {
                "rows": int(len(df)),
                "late_share": float((lags > self.max_lag_seconds).mean()) if len(lags) else 0.0,
                "max_lag_seconds": float(lags.max()) if len(lags) else 0.0,
                "gaps_over_max_lag": int((lags > self.max_lag_seconds).sum()),
            }
        return out
