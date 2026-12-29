"""T-Invest REST broker (read-only in PAPER; order placement gated by LIVE check).

Transport: https://invest-public-api.tinkoff.ru/rest/<Service>/<Method> (POST JSON).
The interval numbers below were verified empirically on 2026-12-29 (docs/api_probe.json).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx

from hats.broker.base import (
    Broker,
    BrokerAuthError,
    BrokerError,
    BrokerUnavailableError,
    InstrumentNotFoundError,
    LiveTradingDisabled,
)
from hats.broker.tbank_mapping import (
    decimal_to_quotation,
    parse_candle,
    parse_utc,
    quotation_to_decimal,
)
from hats.core.clock import Clock, SystemClock
from hats.core.models import (
    Candle,
    Instrument,
    Order,
    OrderBook,
    OrderBookLevel,
    OrderRequest,
    OrderStatus,
    OrderType,
    Position,
    Side,
    Timeframe,
)

log = logging.getLogger("hats.broker.tbank")

DEFAULT_BASE_URL = "https://invest-public-api.tinkoff.ru/rest"

SVC_INSTRUMENTS = "tinkoff.public.invest.api.contract.v1.InstrumentsService"
SVC_MARKET = "tinkoff.public.invest.api.contract.v1.MarketDataService"
SVC_ORDERS = "tinkoff.public.invest.api.contract.v1.OrdersService"
SVC_STOP = "tinkoff.public.invest.api.contract.v1.StopOrdersService"
SVC_OPERATIONS = "tinkoff.public.invest.api.contract.v1.OperationsService"
SVC_USERS = "tinkoff.public.invest.api.contract.v1.UsersService"

# Verified empirically (docs/api_probe.json, 2026-12-29)
INTERVAL_MAP: dict[Timeframe, int] = {
    Timeframe.M1: 1,
    Timeframe.M5: 2,
    Timeframe.M15: 3,
    Timeframe.H1: 4,
    Timeframe.D1: 5,
    Timeframe.M2: 6,
    Timeframe.M3: 7,
    Timeframe.M10: 8,
    Timeframe.M30: 9,
    Timeframe.H2: 10,
    Timeframe.H4: 11,
    Timeframe.W1: 12,
    Timeframe.MN1: 13,
}

# Conservative chunk sizes; the loader halves the window on "maximum request period" errors.
CHUNK_DAYS: dict[Timeframe, int] = {
    Timeframe.M1: 1,
    Timeframe.M2: 1,
    Timeframe.M3: 1,
    Timeframe.M5: 2,
    Timeframe.M10: 2,
    Timeframe.M15: 20,
    Timeframe.M30: 20,
    Timeframe.H1: 20,
    Timeframe.H2: 20,
    Timeframe.H4: 20,
    Timeframe.D1: 20,
    Timeframe.W1: 20,
    Timeframe.MN1: 20,
}


def _iso_z(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class TInvestBroker(Broker):
    name = "tinvest"

    def __init__(
        self,
        *,
        token: str,
        account_id: str | None = None,
        ca_bundle: str | Path | None = None,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = 30.0,
        max_retries: int = 3,
        mode: str = "PAPER",
        live_confirmed: bool = False,
        transport: httpx.AsyncBaseTransport | None = None,
        client: httpx.AsyncClient | None = None,
        clock: Clock | None = None,
    ) -> None:
        if not token:
            raise BrokerAuthError("T-Invest token is not configured")
        self._token = token
        self.account_id = account_id
        self._base_url = base_url.rstrip("/")
        self._max_retries = max_retries
        self._mode = mode.upper()
        self._live_confirmed = live_confirmed
        self._clock: Clock = clock or SystemClock()
        self._instruments: dict[str, Instrument] = {}
        verify: Any = str(ca_bundle) if ca_bundle else True
        self._client = client or httpx.AsyncClient(timeout=timeout, verify=verify, transport=transport)

    # ------------------------------------------------------------- transport
    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    async def _post(self, service: str, method: str, body: Mapping[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self._base_url}/{service}/{method}"
        last_error: str = "unknown"
        for attempt in range(self._max_retries + 1):
            try:
                resp = await self._client.post(url, json=dict(body or {}), headers=self._headers())
            except httpx.HTTPError as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                await asyncio.sleep(min(2.0 * (2 ** attempt), 8.0))
                continue
            if resp.status_code == 429 or resp.status_code >= 500:
                last_error = f"HTTP {resp.status_code}"
                await asyncio.sleep(min(2.0 * (2 ** attempt), 8.0))
                continue
            try:
                data: Any = resp.json() if resp.content else {}
            except ValueError:
                data = {}
            if resp.status_code in (401, 403):
                raise BrokerAuthError(f"{method}: HTTP {resp.status_code} (authentication failed)")
            if resp.status_code >= 400:
                message = ""
                if isinstance(data, dict):
                    message = str(data.get("message") or data.get("description") or "")
                raise BrokerError(f"{method}: {message or 'HTTP ' + str(resp.status_code)} (http {resp.status_code})")
            return data if isinstance(data, dict) else {}
        raise BrokerUnavailableError(f"{method}: retries exhausted ({last_error})")

    async def close(self) -> None:
        await self._client.aclose()

    # ------------------------------------------------------------ instrument
    def _parse_future(self, raw: Mapping[str, Any]) -> Instrument:
        ticker = str(raw.get("ticker") or "")
        basic = quotation_to_decimal(raw.get("basicAssetSize"))
        expiry = str(raw.get("expirationDate") or "")
        return Instrument(
            symbol=ticker,
            figi=str(raw.get("figi") or ""),
            ticker=ticker,
            class_code=str(raw.get("classCode") or ""),
            lot=int(raw.get("lot") or 1),
            min_price_increment=quotation_to_decimal(raw.get("minPriceIncrement")) or Decimal("1"),
            point_value=basic if basic > 0 else Decimal("1"),
            uid=raw.get("uid"),
            currency=str(raw.get("currency") or "RUB"),
            initial_margin_buy=quotation_to_decimal(raw.get("initialMarginOnBuy")) or None,
            initial_margin_sell=quotation_to_decimal(raw.get("initialMarginOnSell")) or None,
            is_perpetual=expiry.startswith("2099"),
        )

    async def get_instrument(self, symbol: str) -> Instrument:
        key = symbol.upper()
        if key in self._instruments:
            return self._instruments[key]
        data = await self._post(SVC_INSTRUMENTS, "Futures", {})
        for raw in data.get("instruments", []):
            if str(raw.get("ticker") or "").upper() == key:
                inst = self._parse_future(raw)
                self._instruments[key] = inst
                return inst
        raise InstrumentNotFoundError(f"instrument not found: {symbol}")

    # ---------------------------------------------------------------- candles
    async def _fetch_range(
        self, figi: str, interval: int, start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        try:
            data = await self._post(
                SVC_MARKET,
                "GetCandles",
                {"figi": figi, "from": _iso_z(start), "to": _iso_z(end), "interval": interval},
            )
        except BrokerError as exc:
            if "maximum request period" in str(exc).lower() and (end - start) > timedelta(hours=1):
                mid = start + (end - start) / 2
                left = await self._fetch_range(figi, interval, start, mid)
                right = await self._fetch_range(figi, interval, mid, end)
                return left + right
            raise
        raw_list = data.get("candles", [])
        return [c for c in raw_list if isinstance(c, dict)]

    async def get_candles(
        self, symbol: str, timeframe: Timeframe, start: datetime, end: datetime
    ) -> list[Candle]:
        if end <= start:
            return []
        inst = await self.get_instrument(symbol)
        interval = INTERVAL_MAP[timeframe]
        chunk = timedelta(days=CHUNK_DAYS[timeframe])
        out: dict[datetime, Candle] = {}
        cursor = start
        while cursor < end:
            nxt = min(cursor + chunk, end)
            for raw in await self._fetch_range(inst.figi, interval, cursor, nxt):
                candle = parse_candle(raw, symbol, timeframe)
                out[candle.open_time] = candle
            cursor = nxt
        return [out[k] for k in sorted(out)]

    async def find_figi(self, ticker: str) -> str | None:
        """Resolve a ticker to FIGI across T-Invest instrument classes (read-only)."""
        key = ticker.upper()
        for method in ("Futures", "Shares", "Currencies", "Etfs", "Bonds"):
            try:
                data = await self._post(SVC_INSTRUMENTS, method, {})
            except BrokerError:
                continue
            for raw in data.get("instruments", []):
                if str(raw.get("ticker") or "").upper() == key:
                    return str(raw.get("figi") or "")
        return None

    async def get_candles_by_figi(self, figi: str, symbol: str, timeframe: Timeframe, start: datetime,
                                  end: datetime) -> list[Candle]:
        """Candles for an explicit FIGI (index or any instrument not resolvable by ticker)."""
        if end <= start or not figi:
            return []
        interval = INTERVAL_MAP[timeframe]
        chunk = timedelta(days=CHUNK_DAYS[timeframe])
        out: dict[datetime, Candle] = {}
        cursor = start
        while cursor < end:
            nxt = min(cursor + chunk, end)
            for raw in await self._fetch_range(figi, interval, cursor, nxt):
                candle = parse_candle(raw, symbol, timeframe)
                out[candle.open_time] = candle
            cursor = nxt
        return [out[k] for k in sorted(out)]

    # ------------------------------------------------------- prices / orderbook
    async def get_last_price(self, symbol: str) -> Decimal:
        inst = await self.get_instrument(symbol)
        data = await self._post(SVC_MARKET, "GetLastPrices", {"figi": [inst.figi]})
        prices = data.get("lastPrices", [])
        if not prices:
            raise BrokerError(f"no last price for {symbol}")
        return quotation_to_decimal(prices[0].get("price"))

    async def get_order_book(self, symbol: str, depth: int = 5) -> OrderBook:
        inst = await self.get_instrument(symbol)
        data = await self._post(SVC_MARKET, "GetOrderBook", {"figi": inst.figi, "depth": depth})
        bids = tuple(
            OrderBookLevel(quotation_to_decimal(b.get("price")), Decimal(str(b.get("quantity", "0"))))
            for b in data.get("bids", [])
        )
        asks = tuple(
            OrderBookLevel(quotation_to_decimal(a.get("price")), Decimal(str(a.get("quantity", "0"))))
            for a in data.get("asks", [])
        )
        last = data.get("lastPrice")
        limit_up = data.get("limitUp")
        limit_down = data.get("limitDown")
        return OrderBook(
            symbol=symbol,
            bids=bids,
            asks=asks,
            last_price=quotation_to_decimal(last) if last else None,
            limit_up=quotation_to_decimal(limit_up) if limit_up else None,
            limit_down=quotation_to_decimal(limit_down) if limit_down else None,
            time=self._clock.now(),
        )

    # ---------------------------------------------------------------- account
    def _require_account(self) -> str:
        if not self.account_id:
            raise BrokerError("account_id is not configured")
        return self.account_id

    async def get_positions(self) -> list[Position]:
        data = await self._post(SVC_OPERATIONS, "GetPortfolio", {"accountId": self._require_account()})
        now = self._clock.now()
        out: list[Position] = []
        for p in data.get("positions", []):
            qty = quotation_to_decimal(p.get("quantity"))
            if qty == 0:
                continue
            avg_raw = p.get("averagePositionPricePt") or p.get("averagePositionPrice")
            out.append(
                Position(
                    symbol=str(p.get("ticker") or p.get("figi") or ""),
                    quantity=qty,
                    avg_price=quotation_to_decimal(avg_raw),
                    updated_at=now,
                )
            )
        return out

    async def get_orders(self) -> list[Order]:
        data = await self._post(SVC_ORDERS, "GetOrders", {"accountId": self._require_account()})
        now = self._clock.now()
        result: list[Order] = []
        for raw in data.get("orders", []):
            created = raw.get("createdAt")
            created_dt = parse_utc(str(created)) if created else now
            direction = str(raw.get("direction") or "")
            side = Side.BUY if direction.endswith("BUY") else Side.SELL
            result.append(
                Order(
                    order_id=str(raw.get("orderId") or ""),
                    client_order_id=str(raw.get("clientOrderId") or raw.get("orderId") or ""),
                    symbol=str(raw.get("ticker") or raw.get("figi") or ""),
                    side=side,
                    order_type=OrderType.LIMIT,
                    quantity=int(raw.get("lotsRequested") or 0),
                    price=quotation_to_decimal(raw.get("price") if isinstance(raw.get("price"), dict) else None) or None,
                    status=OrderStatus.NEW,
                    filled_quantity=Decimal(str(raw.get("lotsExecuted") or "0")),
                    created_at=created_dt,
                    updated_at=now,
                )
            )
        return result

    async def get_stop_orders(self) -> list[Order]:
        data = await self._post(SVC_STOP, "GetStopOrders", {"accountId": self._require_account()})
        now = self._clock.now()
        result: list[Order] = []
        for raw in data.get("stopOrders", []):
            direction = str(raw.get("direction") or "")
            side = Side.BUY if direction.endswith("BUY") else Side.SELL
            created = raw.get("createDate")
            result.append(
                Order(
                    order_id=str(raw.get("stopOrderId") or ""),
                    client_order_id=str(raw.get("stopOrderId") or ""),
                    symbol=str(raw.get("ticker") or raw.get("figi") or ""),
                    side=side,
                    order_type=OrderType.LIMIT,
                    quantity=int(raw.get("lotsRequested") or 0),
                    price=quotation_to_decimal(raw.get("price") if isinstance(raw.get("price"), dict) else None) or None,
                    stop_price=quotation_to_decimal(raw.get("stopPrice") if isinstance(raw.get("stopPrice"), dict) else None),
                    status=OrderStatus.NEW,
                    filled_quantity=Decimal("0"),
                    created_at=parse_utc(str(created)) if created else now,
                    updated_at=now,
                )
            )
        return result

    # ---------------------------------------------------------------- trading
    def _ensure_live_allowed(self) -> None:
        if self._mode != "LIVE" or not self._live_confirmed:
            raise LiveTradingDisabled(
                "order placement is disabled: LIVE mode is not authorised "
                f"(mode={self._mode!r}, live_confirmed={self._live_confirmed})"
            )

    async def place_order(self, request: OrderRequest) -> Order:
        self._ensure_live_allowed()
        inst = await self.get_instrument(request.symbol)
        body: dict[str, Any] = {
            "accountId": self._require_account(),
            "figi": inst.figi,
            "quantity": str(request.quantity),
            "direction": "ORDER_DIRECTION_BUY" if request.side is Side.BUY else "ORDER_DIRECTION_SELL",
            "orderType": "ORDER_TYPE_MARKET" if request.order_type is OrderType.MARKET else "ORDER_TYPE_LIMIT",
            "orderId": request.client_order_id,
        }
        if request.order_type is OrderType.LIMIT and request.price is not None:
            body["price"] = decimal_to_quotation(request.price)
        data = await self._post(SVC_ORDERS, "PostOrder", body)
        now = self._clock.now()
        return Order(
            order_id=str(data.get("orderId") or request.client_order_id),
            client_order_id=request.client_order_id,
            symbol=request.symbol,
            side=request.side,
            order_type=request.order_type,
            quantity=request.quantity,
            price=request.price,
            stop_price=request.stop_price,
            status=OrderStatus.NEW,
            created_at=now,
            updated_at=now,
        )

    async def cancel_order(self, order_id: str) -> bool:
        self._ensure_live_allowed()
        await self._post(SVC_ORDERS, "CancelOrder", {"accountId": self._require_account(), "orderId": order_id})
        return True
