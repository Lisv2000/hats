"""Dependency-free dashboard: collect state from the store + JSON and render one HTML file.

Sections: status/freshness, equity cards (equity, P&L, day/week/drawdown), SVG equity curve,
open positions, recent fills, loop state/stop, mode and instrument.
"""

from __future__ import annotations

import html
import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from hats.storage.store import StateStore


@dataclass
class DashboardData:
    generated_at: datetime
    mode: str
    symbol: str
    equity_points: list[tuple[datetime, Decimal]]
    positions: list[dict[str, str]]
    fills: list[dict[str, str]]
    orders_count: int
    loop_state: dict[str, Any]
    risk: dict[str, str]
    status: str
    stale_age_seconds: float | None
    max_age_seconds: float


def _parse_ts(value: str) -> datetime:
    from hats.storage.store import _parse_dt

    return _parse_dt(value)


def collect(
    store: StateStore,
    loop_state: dict[str, Any] | None,
    *,
    now: datetime,
    mode: str = "PAPER",
    symbol: str = "IMOEXF",
    starting_equity: Decimal = Decimal("0"),
    max_age_seconds: float = 600.0,
    equity_limit: int = 3000,
) -> DashboardData:
    rows = list(reversed(store.list_equity(limit=equity_limit)))
    points = [(_parse_ts(r["ts_utc"]), Decimal(r["equity"])) for r in rows]
    positions = [
        {"symbol": p.symbol, "quantity": str(p.quantity), "avg_price": str(p.avg_price),
         "realized_pnl": str(p.realized_pnl), "updated_at": p.updated_at.isoformat()}
        for p in store.list_positions()
    ]
    fills = [
        {"ts": f.ts.isoformat(), "symbol": f.symbol, "side": f.side.value, "quantity": str(f.quantity),
         "price": str(f.price), "commission": str(f.commission)}
        for f in store.list_fills(limit=15)
    ]
    state = loop_state or {}
    equity = points[-1][1] if points else Decimal("0")
    day_start = Decimal(str(state.get("day_start_equity", starting_equity)))
    week_start = Decimal(str(state.get("week_start_equity", starting_equity)))
    peak = Decimal(str(state.get("peak_equity", starting_equity)))
    risk = {
        "equity": str(equity),
        "day_pnl": str(equity - day_start),
        "week_pnl": str(equity - week_start),
        "drawdown": str(peak - equity),
    }
    age: float | None = None
    if points:
        age = max((now - points[-1][0]).total_seconds(), 0.0)
    status = "OK" if age is not None and age <= max_age_seconds else "STALE"
    return DashboardData(
        generated_at=now, mode=mode, symbol=symbol, equity_points=points, positions=positions,
        fills=fills, orders_count=len(store.list_orders()), loop_state=dict(state), risk=risk,
        status=status, stale_age_seconds=age, max_age_seconds=max_age_seconds,
    )


def _svg_equity(points: list[tuple[datetime, Decimal]], width: int = 760, height: int = 180) -> str:
    if len(points) < 2:
        return "<p style='color:#888'>Нет данных equity</p>"
    values = [float(v) for _, v in points]
    lo, hi = min(values), max(values)
    span = (hi - lo) or 1.0
    n = len(values)
    coords = []
    for i, v in enumerate(values):
        x = 10 + (width - 20) * i / (n - 1)
        y = 10 + (height - 20) * (1 - (v - lo) / span)
        coords.append(f"{x:.1f},{y:.1f}")
    polyline = " ".join(coords)
    up = values[-1] >= values[0]
    color = "#1f9d55" if up else "#d64545"
    return (
        f"<svg viewBox='0 0 {width} {height}' width='100%' height='{height}' "
        f"xmlns='http://www.w3.org/2000/svg'>"
        f"<polyline fill='none' stroke='{color}' stroke-width='2' points='{polyline}'/>"
        f"<line x1='10' y1='{height - 10}' x2='{width - 10}' y2='{height - 10}' stroke='#ccc'/>"
        f"</svg><div style='color:#888;font-size:12px'>min {lo:,.2f} · max {hi:,.2f} · "
        f"последнее {values[-1]:,.2f}</div>"
    )


def _card(title: str, value: str, color: str = "#222") -> str:
    return (f"<div class='card'><div class='t'>{html.escape(title)}</div>"
            f"<div class='v' style='color:{color}'>{html.escape(value)}</div></div>")


def render_html(data: DashboardData) -> str:
    pos_rows = "".join(
        f"<tr><td>{html.escape(p['symbol'])}</td><td>{html.escape(p['quantity'])}</td>"
        f"<td>{html.escape(p['avg_price'])}</td><td>{html.escape(p['realized_pnl'])}</td></tr>"
        for p in data.positions) or "<tr><td colspan='4' style='color:#888'>позиций нет</td></tr>"
    fill_rows = "".join(
        f"<tr><td>{html.escape(f['ts'][:19])}</td><td>{html.escape(f['side'])}</td>"
        f"<td>{html.escape(f['quantity'])}</td><td>{html.escape(f['price'])}</td>"
        f"<td>{html.escape(f['commission'])}</td></tr>"
        for f in data.fills) or "<tr><td colspan='5' style='color:#888'>сделок нет</td></tr>"
    stop_info = ""
    if isinstance(data.loop_state.get("stop"), dict):
        st = data.loop_state["stop"]
        stop_info = (f"<p>Стоп: {html.escape(str(st.get('stop_price')))} "
                     f"({html.escape(str(st.get('side')))}, вход {html.escape(str(st.get('entry_price')))})</p>")
    badge_color = "#1f9d55" if data.status == "OK" else "#d64545"
    age_txt = f"{data.stale_age_seconds:.0f} с" if data.stale_age_seconds is not None else "нет данных"
    return f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><title>HATS dashboard — {html.escape(data.symbol)}</title>
<style>
body{{font-family:system-ui,Segoe UI,Arial,sans-serif;margin:24px;color:#222;background:#fafafa}}
h1{{font-size:20px;margin:0 0 4px}} .sub{{color:#777;font-size:13px;margin-bottom:16px}}
.badge{{display:inline-block;padding:2px 8px;border-radius:10px;color:#fff;background:{badge_color};font-size:12px}}
.cards{{display:flex;gap:12px;flex-wrap:wrap;margin:16px 0}}
.card{{background:#fff;border:1px solid #e5e5e5;border-radius:8px;padding:10px 14px;min-width:140px}}
.card .t{{color:#777;font-size:12px}} .card .v{{font-size:18px;font-weight:600;margin-top:4px}}
table{{border-collapse:collapse;background:#fff;margin:8px 0 20px;font-size:13px}}
th,td{{border:1px solid #e5e5e5;padding:4px 8px;text-align:left}} th{{background:#f2f2f2}}
section{{margin-bottom:8px}} h2{{font-size:15px;margin:18px 0 6px}}
</style></head><body>
<h1>HATS · {html.escape(data.symbol)} · режим {html.escape(data.mode)}</h1>
<div class="sub">сформировано {data.generated_at.strftime('%Y-%m-%d %H:%M:%S UTC')} · обновление {age_txt}
· <span class="badge">{data.status}</span></div>
<div class="cards">
{_card('Equity', data.risk.get('equity', '0'))}
{_card('PnL за день', data.risk.get('day_pnl', '0'), '#1f9d55' if Decimal(data.risk.get('day_pnl', '0')) >= 0 else '#d64545')}
{_card('PnL за неделю', data.risk.get('week_pnl', '0'), '#1f9d55' if Decimal(data.risk.get('week_pnl', '0')) >= 0 else '#d64545')}
{_card('Просадка от пика', data.risk.get('drawdown', '0'))}
{_card('Сделок (ордеров)', str(data.orders_count))}
</div>
<h2>Equity</h2>
{_svg_equity(data.equity_points)}
<h2>Открытые позиции</h2>
<table><tr><th>Инструмент</th><th>Кол-во</th><th>Средняя</th><th>Realized</th></tr>{pos_rows}</table>
{stop_info}
<p>Доборов сделано: {html.escape(str(data.loop_state.get('adds_done', 0)))}, цель: {html.escape(str(data.loop_state.get('target_qty', 0)))}</p>
<h2>Последние сделки</h2>
<table><tr><th>Время</th><th>Сторона</th><th>Кол-во</th><th>Цена</th><th>Комиссия</th></tr>{fill_rows}</table>
</body></html>"""


def load_loop_state(path: str | Path | None) -> dict[str, Any]:
    if path is None or not Path(path).exists():
        return {}
    try:
        loaded = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return loaded if isinstance(loaded, dict) else {}


def default_stale_window() -> timedelta:
    return timedelta(minutes=10)
