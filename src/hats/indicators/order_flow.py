"""Order-flow indicators: order book imbalance, CVD proxy helpers."""

from __future__ import annotations

from hats.core.models import OrderBook


def order_book_imbalance(book: OrderBook, levels: int = 5) -> float:
    """Normalised depth imbalance in [-1, 1]: +1 = all bid, -1 = all ask."""
    bid_qty = sum((float(lvl.quantity) for lvl in book.bids[:levels]), 0.0)
    ask_qty = sum((float(lvl.quantity) for lvl in book.asks[:levels]), 0.0)
    total = bid_qty + ask_qty
    if total <= 0:
        return 0.0
    return (bid_qty - ask_qty) / total
