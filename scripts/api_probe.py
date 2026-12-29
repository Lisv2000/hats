#!/usr/bin/env python3
"""Stage-0 API capability probe (READ-ONLY, no orders).

Проверяет фактические возможности T-Invest REST API для IMOEXF:
- инструмент (FIGI, тикер, лот, шаг, ГО, класс),
- какие интервалы свечей реально отвечают и что означают номера интервалов,
- глубину истории по интересующим ТФ,
- last price, order book, trading status,
- чтение заявок/стопов/операций (read-only),
- доступность песочницы,
- компоненты индекса IMOEX (breadth),
- выходные сессии.

Токен: env T_INVEST_TOKEN, либо локальный файл из env HATS_TOKEN_FILE (не печатается).
Результат: docs/api_probe.json + краткий вывод в stdout.
"""
import json
import os
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://invest-public-api.tinkoff.ru/rest"
CA = str(ROOT / "config" / "certs" / "ru_ca_bundle.pem")
OUT = ROOT / "docs" / "api_probe.json"

SVC_INSTR = "tinkoff.public.invest.api.contract.v1.InstrumentsService"
SVC_MARKET = "tinkoff.public.invest.api.contract.v1.MarketDataService"
SVC_ORDERS = "tinkoff.public.invest.api.contract.v1.OrdersService"
SVC_STOP = "tinkoff.public.invest.api.contract.v1.StopOrdersService"
SVC_OPER = "tinkoff.public.invest.api.contract.v1.OperationsService"
SVC_USERS = "tinkoff.public.invest.api.contract.v1.UsersService"
SVC_SANDBOX = "tinkoff.public.invest.api.contract.v1.SandboxService"


def load_token() -> str:
    tok = os.environ.get("T_INVEST_TOKEN", "").strip()
    if tok:
        return tok
    path = os.environ.get("HATS_TOKEN_FILE", r"C:/Users/Vas/moex-telegram-bot/vector_entry/v8/config.json")
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)["token"].strip()


TOKEN = load_token()
HEADERS = {"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json", "Accept": "application/json"}
_client = httpx.Client(verify=CA, timeout=40.0)


def call(service: str, method: str, body: dict | None = None, retries: int = 2) -> dict:
    url = f"{BASE}/{service}/{method}"
    last = None
    for attempt in range(retries + 1):
        try:
            r = _client.post(url, json=body or {}, headers=HEADERS)
            if r.status_code == 429:
                time.sleep(1.5 * (attempt + 1))
                last = {"http": 429}
                continue
            data = r.json() if r.content else {}
            if r.status_code >= 400:
                return {"_error": data.get("message") or data.get("description") or data, "_http": r.status_code}
            return data
        except Exception as e:  # noqa: BLE001
            last = {"_error": f"{type(e).__name__}: {e}"}
            time.sleep(1.0)
    return last or {"_error": "unknown"}


def qfloat(q: dict | None) -> float:
    if not q:
        return 0.0
    return float(q.get("units", 0) or 0) + float(q.get("nano", 0) or 0) / 1e9


def main() -> None:
    res: dict = {"probed_at_utc": datetime.now(UTC).isoformat(timespec="seconds")}

    # 1) accounts
    acc = call(SVC_USERS, "GetAccounts")
    res["accounts"] = [{"id": a.get("id"), "type": a.get("type"), "status": a.get("status"),
                        "openedDate": a.get("openedDate")} for a in acc.get("accounts", [])] if "accounts" in acc else acc

    # 2) instrument
    fnd = call(SVC_INSTR, "FindInstrument", {"query": "IMOEXF"})
    res["find_imoexf"] = [{"ticker": i.get("ticker"), "figi": i.get("figi"), "classCode": i.get("classCode"),
                           "instrumentKind": i.get("instrumentKind"), "apiTradeAvailableFlag": i.get("apiTradeAvailableFlag"),
                           "uid": i.get("uid")} for i in fnd.get("instruments", [])] if "instruments" in fnd else fnd

    fut = call(SVC_INSTR, "Futures")
    futs = [f for f in fut.get("instruments", []) if (f.get("ticker") or "").upper() == "IMOEXF"]
    res["futures_imoexf"] = [{k: f.get(k) for k in (
        "figi", "ticker", "classCode", "lot", "basicAssetSize", "minPriceIncrement",
        "initialMarginOnBuy", "initialMarginOnSell", "expirationDate", "firstTradeDate",
        "tradingStatus", "apiTradeAvailableFlag", "shortEnabledFlag", "dLong", "dShort",
        "countryOfRisk", "currency", "name")} for f in futs] if "instruments" in fut else fut

    figi = None
    if res["futures_imoexf"]:
        figi = res["futures_imoexf"][0]["figi"]
    elif isinstance(res.get("find_imoexf"), list) and res["find_imoexf"]:
        figi = res["find_imoexf"][0].get("figi")
    res["figi_used"] = figi

    if not figi:
        print("IMOEXF FIGI not found:", json.dumps(res, ensure_ascii=False)[:2000])
        OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
        return

    # 3) interval semantics: probe intervals 1..13 on a short recent window
    now = datetime.now(UTC)
    frm = (now - timedelta(days=20)).strftime("%Y-%m-%dT%H:%M:%SZ")
    till = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    intervals: dict = {}
    for iv in range(1, 14):
        d = call(SVC_MARKET, "GetCandles", {"figi": figi, "from": frm, "to": till, "interval": iv})
        if "candles" in d:
            cs = d["candles"]
            if cs:
                t0 = cs[0].get("time", "")[:19]
                t1 = cs[-1].get("time", "")[:19]
                # median spacing minutes to infer interval meaning
                ts = [datetime.fromisoformat(c["time"].replace("Z", "+00:00")) for c in cs[:60]]
                diffs = sorted({round((b - a).total_seconds() / 60) for a, b in zip(ts, ts[1:], strict=False)})
                intervals[iv] = {"n": len(cs), "first": t0, "last": t1, "spacing_min": diffs[:4]}
            else:
                intervals[iv] = {"n": 0}
        else:
            intervals[iv] = {"_error": d.get("_error", d), "_http": d.get("_http")}
    res["intervals_probe_20d"] = intervals

    # 3b) short intervals: max request period is small -> retry with 2-day / 1-day windows
    for iv in (1, 2, 6, 7, 8):
        for days in (2, 1):
            f0 = (now - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
            d = call(SVC_MARKET, "GetCandles", {"figi": figi, "from": f0, "to": till, "interval": iv})
            if "candles" in d and d["candles"]:
                cs = d["candles"]
                ts = [datetime.fromisoformat(c["time"].replace("Z", "+00:00")) for c in cs[:80]]
                diffs = sorted({round((b - a).total_seconds() / 60) for a, b in zip(ts, ts[1:], strict=False)})
                res["intervals_probe_20d"][iv] = {"n": len(cs), "first": cs[0].get("time", "")[:19],
                                                  "last": cs[-1].get("time", "")[:19], "window_days": days,
                                                  "spacing_min": diffs[:5]}
                break
            res["intervals_probe_20d"][iv] = {"_error": d.get("_error", "no candles"), "_http": d.get("_http"), "window_days": days}

    # 4) history depth for key intervals (1,2,3,5(=hour?),9(=day?)) — probe dates
    def has_candles(interval: int, day: str, win_days: int = 4) -> bool:
        d0 = datetime.fromisoformat(day + "T00:00:00+00:00")
        d1 = d0 + timedelta(days=win_days)
        r = call(SVC_MARKET, "GetCandles", {"figi": figi, "from": d0.strftime("%Y-%m-%dT%H:%M:%SZ"),
                                           "to": d1.strftime("%Y-%m-%dT%H:%M:%SZ"), "interval": interval})
        return bool(r.get("candles"))

    probe_dates = ["2013-06-10", "2016-06-10", "2019-06-10", "2020-06-10", "2021-06-10", "2022-06-10",
                   "2023-01-10", "2023-07-10", "2023-11-01", "2023-11-15", "2024-01-10", "2024-06-10", "2025-06-10"]
    depth: dict = {}
    for iv, name, wd in ((1, "1min", 1), (2, "5min", 4), (3, "15min", 4), (4, "60min", 4), (5, "day", 4)):
        found = {}
        for day in probe_dates:
            try:
                found[day] = has_candles(iv, day, wd)
            except Exception as e:  # noqa: BLE001
                found[day] = f"err {type(e).__name__}"
        depth[name] = found
    res["history_depth"] = depth

    # 5) last price / order book / trading status
    res["last_prices"] = call(SVC_MARKET, "GetLastPrices", {"figi": [figi]})
    res["order_book"] = call(SVC_MARKET, "GetOrderBook", {"figi": figi, "depth": 5})
    res["trading_status"] = call(SVC_MARKET, "GetTradingStatus", {"figi": figi})

    # 6) read-only account state (counts only, no secrets)
    accs = res.get("accounts") if isinstance(res.get("accounts"), list) else []
    acc_id = os.environ.get("T_INVEST_ACCOUNT_ID") or (accs[0]["id"] if accs else None)
    res["account_id_used"] = acc_id
    if acc_id:
        o = call(SVC_ORDERS, "GetOrders", {"accountId": acc_id})
        res["orders"] = {"n": len(o.get("orders", [])) if "orders" in o else None, "error": o.get("_error")}
        s = call(SVC_STOP, "GetStopOrders", {"accountId": acc_id})
        res["stop_orders"] = {"n": len(s.get("stopOrders", [])) if "stopOrders" in s else None, "error": s.get("_error")}
        op = call(SVC_OPER, "GetOperations", {"accountId": acc_id,
                                              "from": "2026-12-01T00:00:00+03:00", "to": "2026-12-29T23:59:59+03:00"})
        res["operations_dec"] = {"n": len(op.get("operations", [])) if "operations" in op else None, "error": op.get("_error")}
        p = call(SVC_OPER, "GetPortfolio", {"accountId": acc_id})
        res["portfolio"] = {"positions": [(x.get("figi"), x.get("ticker"), qfloat(x.get("quantity"))) for x in p.get("positions", [])],
                            "error": p.get("_error")}

    # 7) sandbox availability
    sb = call(SVC_SANDBOX, "GetSandboxAccounts")
    res["sandbox_accounts"] = {"ok": "accounts" in sb, "n": len(sb.get("accounts", [])) if "accounts" in sb else None,
                               "error": sb.get("_error"), "http": sb.get("_http")}

    # 8) IMOEX index components (breadth inputs)
    sb2 = call(SVC_INSTR, "ShareBy", {"instrumentId": "IMOEX", "id_type": "INSTRUMENT_ID_TYPE_INDEX"})
    res["imoex_components"] = {"n": len(sb2.get("shares", [])) if "shares" in sb2 else None, "error": sb2.get("_error")}
    # 8b) last trades (aggressor side) availability
    lt = call(SVC_MARKET, "GetLastTrades", {"figi": figi, "from": (now - timedelta(hours=6)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                            "to": till})
    res["last_trades"] = {"n": len(lt.get("trades", [])) if "trades" in lt else None,
                          "sample": lt.get("trades", [])[:2], "error": lt.get("_error")}
    # 8c) instruments: shares list? (for breadth) - just count
    sh = call(SVC_INSTR, "Shares")
    res["shares_total"] = {"n": len(sh.get("instruments", [])) if "instruments" in sh else None, "error": sh.get("_error")}

    # 9) weekend session presence for the last weekend (2026-12-26, Sat)
    wk = call(SVC_MARKET, "GetCandles", {"figi": figi, "from": "2026-12-26T00:00:00Z", "to": "2026-12-27T00:00:00Z", "interval": 2})
    res["weekend_2026_12_26"] = {"n": len(wk.get("candles", [])) if "candles" in wk else None, "error": wk.get("_error")}

    OUT.write_text(json.dumps(res, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=1, default=str)[:6000])


if __name__ == "__main__":
    main()
