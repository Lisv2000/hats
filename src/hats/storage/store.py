"""SQLite WAL state store.

Conventions (ADR-0004):
- Decimal values are stored as TEXT (exact);
- timestamps are stored as ISO-8601 UTC strings ending in "Z";
- one connection guarded by a re-entrant lock (safe to use from async code via to_thread).
"""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from hats.core.models import (
    Fill,
    Order,
    OrderStatus,
    OrderType,
    Position,
    Side,
)

_SCHEMA_V1 = """
CREATE TABLE IF NOT EXISTS schema_version (
    version    INTEGER PRIMARY KEY,
    applied_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ts_utc       TEXT NOT NULL,
    level        TEXT NOT NULL,
    event        TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts_utc);
CREATE TABLE IF NOT EXISTS orders (
    order_id        TEXT PRIMARY KEY,
    client_order_id TEXT NOT NULL UNIQUE,
    symbol          TEXT NOT NULL,
    side            TEXT NOT NULL,
    order_type      TEXT NOT NULL,
    quantity        INTEGER NOT NULL,
    price           TEXT,
    stop_price      TEXT,
    status          TEXT NOT NULL,
    filled_quantity TEXT NOT NULL DEFAULT '0',
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS fills (
    fill_id    TEXT PRIMARY KEY,
    order_id   TEXT NOT NULL,
    symbol     TEXT NOT NULL,
    side       TEXT NOT NULL,
    quantity   TEXT NOT NULL,
    price      TEXT NOT NULL,
    commission TEXT NOT NULL,
    ts_utc     TEXT NOT NULL,
    FOREIGN KEY (order_id) REFERENCES orders(order_id)
);
CREATE INDEX IF NOT EXISTS idx_fills_ts ON fills(ts_utc);
CREATE TABLE IF NOT EXISTS positions (
    symbol     TEXT PRIMARY KEY,
    quantity   TEXT NOT NULL,
    avg_price  TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    realized_pnl TEXT NOT NULL DEFAULT '0'
);
CREATE TABLE IF NOT EXISTS equity (
    id      INTEGER PRIMARY KEY AUTOINCREMENT,
    ts_utc  TEXT NOT NULL,
    equity  TEXT NOT NULL,
    note    TEXT
);
CREATE TABLE IF NOT EXISTS config_versions (
    version   TEXT PRIMARY KEY,
    loaded_at TEXT NOT NULL,
    payload   TEXT NOT NULL
);
"""

MIGRATIONS: tuple[tuple[int, str], ...] = ((1, _SCHEMA_V1),)


def _utc_str(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat()


def _parse_dt(value: str) -> datetime:
    return datetime.fromisoformat(value).astimezone(UTC)


def dumps_json(payload: Mapping[str, Any] | None) -> str:
    return json.dumps(dict(payload or {}), ensure_ascii=False, default=str)


def loads_json(text: str | None) -> dict[str, Any]:
    if not text:
        return {}
    data: dict[str, Any] = json.loads(text)
    return data


class StateStore:
    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self._path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._migrate()

    # ------------------------------------------------------------------ props
    @property
    def path(self) -> Path:
        return self._path

    def journal_mode(self) -> str:
        with self._lock:
            row = self._conn.execute("PRAGMA journal_mode").fetchone()
        return str(row[0]).lower() if row else ""

    def schema_version(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT MAX(version) FROM schema_version").fetchone()
        return int(row[0]) if row and row[0] is not None else 0

    # --------------------------------------------------------------- migration
    def _migrate(self) -> None:
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_version (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        for version, script in MIGRATIONS:
            row = self._conn.execute("SELECT 1 FROM schema_version WHERE version=?", (version,)).fetchone()
            if row:
                continue
            self._conn.executescript(script)
            self._conn.execute(
                "INSERT INTO schema_version(version, applied_at) VALUES (?, ?)",
                (version, _utc_str(datetime.now(UTC))),
            )
            self._conn.commit()

    # ------------------------------------------------------------------ events
    def append_event(
        self,
        event: str,
        payload: Mapping[str, Any] | None = None,
        *,
        level: str = "INFO",
        ts: datetime | None = None,
    ) -> int:
        ts = ts or datetime.now(UTC)
        with self._lock, self._conn:
            cur = self._conn.execute(
                "INSERT INTO events(ts_utc, level, event, payload_json) VALUES (?, ?, ?, ?)",
                (_utc_str(ts), level, event, dumps_json(payload)),
            )
            return int(cur.lastrowid) if cur.lastrowid is not None else 0

    def list_events(self, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, ts_utc, level, event, payload_json FROM events ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [
            {
                "id": r["id"],
                "ts_utc": r["ts_utc"],
                "level": r["level"],
                "event": r["event"],
                "payload": loads_json(r["payload_json"]),
            }
            for r in rows
        ]

    # ------------------------------------------------------------------ orders
    def upsert_order(self, order: Order) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO orders(order_id, client_order_id, symbol, side, order_type, quantity,
                                   price, stop_price, status, filled_quantity, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(order_id) DO UPDATE SET
                    price=excluded.price, stop_price=excluded.stop_price, status=excluded.status,
                    filled_quantity=excluded.filled_quantity, updated_at=excluded.updated_at
                """,
                (
                    order.order_id,
                    order.client_order_id,
                    order.symbol,
                    order.side.value,
                    order.order_type.value,
                    order.quantity,
                    str(order.price) if order.price is not None else None,
                    str(order.stop_price) if order.stop_price is not None else None,
                    order.status.value,
                    str(order.filled_quantity),
                    _utc_str(order.created_at),
                    _utc_str(order.updated_at),
                ),
            )

    def _row_to_order(self, r: sqlite3.Row) -> Order:
        return Order(
            order_id=str(r["order_id"]),
            client_order_id=str(r["client_order_id"]),
            symbol=str(r["symbol"]),
            side=Side(r["side"]),
            order_type=OrderType(r["order_type"]),
            quantity=int(r["quantity"]),
            price=Decimal(r["price"]) if r["price"] is not None else None,
            stop_price=Decimal(r["stop_price"]) if r["stop_price"] is not None else None,
            status=OrderStatus(r["status"]),
            filled_quantity=Decimal(r["filled_quantity"]),
            created_at=_parse_dt(r["created_at"]),
            updated_at=_parse_dt(r["updated_at"]),
        )

    def get_order(self, order_id: str) -> Order | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM orders WHERE order_id = ?", (order_id,)).fetchone()
        return self._row_to_order(row) if row else None

    def get_order_by_client_id(self, client_order_id: str) -> Order | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM orders WHERE client_order_id = ?", (client_order_id,)
            ).fetchone()
        return self._row_to_order(row) if row else None

    def list_orders(self, *, limit: int = 500) -> list[Order]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM orders ORDER BY created_at DESC LIMIT ?", (limit,)
            ).fetchall()
        return [self._row_to_order(r) for r in rows]

    # ------------------------------------------------------------------- fills
    def add_fill(self, fill: Fill) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """INSERT INTO fills(fill_id, order_id, symbol, side, quantity, price, commission, ts_utc)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    fill.fill_id,
                    fill.order_id,
                    fill.symbol,
                    fill.side.value,
                    str(fill.quantity),
                    str(fill.price),
                    str(fill.commission),
                    _utc_str(fill.ts),
                ),
            )

    def list_fills(self, *, limit: int = 500) -> list[Fill]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM fills ORDER BY ts_utc DESC LIMIT ?", (limit,)
            ).fetchall()
        return [
            Fill(
                fill_id=str(r["fill_id"]),
                order_id=str(r["order_id"]),
                symbol=str(r["symbol"]),
                side=Side(r["side"]),
                quantity=Decimal(r["quantity"]),
                price=Decimal(r["price"]),
                commission=Decimal(r["commission"]),
                ts=_parse_dt(r["ts_utc"]),
            )
            for r in rows
        ]

    def fills_for_order(self, order_id: str) -> list[Fill]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM fills WHERE order_id = ?", (order_id,)).fetchall()
        return [
            Fill(
                fill_id=str(r["fill_id"]),
                order_id=str(r["order_id"]),
                symbol=str(r["symbol"]),
                side=Side(r["side"]),
                quantity=Decimal(r["quantity"]),
                price=Decimal(r["price"]),
                commission=Decimal(r["commission"]),
                ts=_parse_dt(r["ts_utc"]),
            )
            for r in rows
        ]

    # --------------------------------------------------------------- positions
    def upsert_position(self, pos: Position) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO positions(symbol, quantity, avg_price, updated_at, realized_pnl)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(symbol) DO UPDATE SET
                    quantity=excluded.quantity, avg_price=excluded.avg_price,
                    updated_at=excluded.updated_at, realized_pnl=excluded.realized_pnl
                """,
                (
                    pos.symbol,
                    str(pos.quantity),
                    str(pos.avg_price),
                    _utc_str(pos.updated_at),
                    str(pos.realized_pnl),
                ),
            )

    def get_position(self, symbol: str) -> Position | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM positions WHERE symbol = ?", (symbol,)).fetchone()
        if not row:
            return None
        return Position(
            symbol=str(row["symbol"]),
            quantity=Decimal(row["quantity"]),
            avg_price=Decimal(row["avg_price"]),
            updated_at=_parse_dt(row["updated_at"]),
            realized_pnl=Decimal(row["realized_pnl"]),
        )

    def list_positions(self) -> list[Position]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM positions ORDER BY symbol").fetchall()
        return [
            Position(
                symbol=str(r["symbol"]),
                quantity=Decimal(r["quantity"]),
                avg_price=Decimal(r["avg_price"]),
                updated_at=_parse_dt(r["updated_at"]),
                realized_pnl=Decimal(r["realized_pnl"]),
            )
            for r in rows
        ]

    # ------------------------------------------------------------------ equity
    def add_equity(self, ts: datetime, equity: Decimal, note: str | None = None) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO equity(ts_utc, equity, note) VALUES (?, ?, ?)",
                (_utc_str(ts), str(equity), note),
            )

    def list_equity(self, *, limit: int = 1000) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT ts_utc, equity, note FROM equity ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [{"ts_utc": r["ts_utc"], "equity": Decimal(r["equity"]), "note": r["note"]} for r in rows]

    # ---------------------------------------------------------- config history
    def save_config_version(self, version: str, loaded_at: datetime, payload: Mapping[str, Any]) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT OR REPLACE INTO config_versions(version, loaded_at, payload) VALUES (?, ?, ?)",
                (version, _utc_str(loaded_at), json.dumps(dict(payload), ensure_ascii=False, default=str)),
            )

    def list_config_versions(self) -> Iterable[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT version, loaded_at, payload FROM config_versions ORDER BY loaded_at DESC"
            ).fetchall()
        return [
            {"version": r["version"], "loaded_at": r["loaded_at"], "payload": loads_json(r["payload"])}
            for r in rows
        ]

    def close(self) -> None:
        with self._lock:
            self._conn.close()
