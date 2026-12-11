"""Real-time stock/ETF quotes from Alpaca's free market data plan (IEX feed).

Needs ALPACA_KEY_ID and ALPACA_SECRET_KEY from a free Alpaca account.
The free plan covers US stocks and ETFs from IEX only (no indices or futures).
"""
from __future__ import annotations

import datetime as dt

import httpx

BASE = "https://data.alpaca.markets/v2/stocks"


def _ts(iso: str | None) -> float | None:
    if not iso:
        return None
    return dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def to_alpaca(symbol: str) -> str:
    return symbol.replace("-", ".")  # BRK-B -> BRK.B


def parse_snapshots(payload: dict, bars: dict | None = None) -> dict:
    snaps = payload.get("snapshots", payload)  # older responses are keyed by symbol at top level
    bars = (bars or {}).get("bars", {}) if bars else {}
    out = {}
    for sym, s in snaps.items():
        if not s:
            continue
        trade = s.get("latestTrade") or {}
        daily = s.get("dailyBar") or {}
        prev_bar = s.get("prevDailyBar") or {}
        price = trade.get("p") or daily.get("c")
        prev = prev_bar.get("c")
        change = pct = None
        if price is not None and prev:
            change = price - prev
            pct = change / prev * 100
        points = [[_ts(b["t"]), b["c"]] for b in bars.get(sym, [])]
        out[sym.replace(".", "-")] = {
            "symbol": sym.replace(".", "-"),
            "name": None,
            "price": price,
            "prev_close": prev,
            "change": change,
            "change_pct": pct,
            "currency": "USD",
            "time": _ts(trade.get("t")),
            "high": daily.get("h"),
            "low": daily.get("l"),
            "volume": daily.get("v"),
            "points": points,
            "source": "alpaca-iex",
            "delayed": False,
        }
    return out


async def fetch_quotes(client: httpx.AsyncClient, symbols: list[str], key_id: str, secret: str) -> tuple[dict, dict]:
    headers = {"APCA-API-KEY-ID": key_id, "APCA-API-SECRET-KEY": secret}
    syms = ",".join(to_alpaca(s) for s in symbols)
    snap = await client.get(f"{BASE}/snapshots", params={"symbols": syms, "feed": "iex"}, headers=headers)
    snap.raise_for_status()
    start = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=20)).isoformat()
    bars_payload = None
    try:
        b = await client.get(
            f"{BASE}/bars",
            params={"symbols": syms, "timeframe": "5Min", "start": start, "feed": "iex", "limit": 10000},
            headers=headers,
        )
        b.raise_for_status()
        bars_payload = b.json()
    except httpx.HTTPError:
        pass  # sparkline is optional
    quotes = parse_snapshots(snap.json(), bars_payload)
    errors = {s: "no data" for s in symbols if s not in quotes}
    return quotes, errors
