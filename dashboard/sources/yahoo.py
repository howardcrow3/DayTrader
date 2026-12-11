"""Intraday quotes from Yahoo Finance's public chart endpoint.

Unofficial: no key, no documented limits, and Yahoo may rate-limit (HTTP 429)
or change the format. One request per symbol returns the latest price, the
previous close and a 5-minute intraday series for the sparkline.
"""
from __future__ import annotations

import asyncio

import httpx

CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"


def parse_chart(payload: dict) -> dict:
    """Turn a v8 chart response into a quote dict."""
    result = (payload.get("chart") or {}).get("result") or []
    if not result:
        err = (payload.get("chart") or {}).get("error") or {}
        raise ValueError(err.get("description") or "empty chart result")
    r = result[0]
    meta = r.get("meta", {})
    timestamps = r.get("timestamp") or []
    quote = ((r.get("indicators") or {}).get("quote") or [{}])[0]
    closes = quote.get("close") or []
    points = [[t, c] for t, c in zip(timestamps, closes) if c is not None]

    price = meta.get("regularMarketPrice")
    if price is None and points:
        price = points[-1][1]
    prev = meta.get("previousClose") or meta.get("chartPreviousClose")
    change = pct = None
    if price is not None and prev:
        change = price - prev
        pct = change / prev * 100
    return {
        "symbol": meta.get("symbol"),
        "name": meta.get("shortName") or meta.get("longName"),
        "price": price,
        "prev_close": prev,
        "change": change,
        "change_pct": pct,
        "currency": meta.get("currency"),
        "time": meta.get("regularMarketTime"),
        "high": meta.get("regularMarketDayHigh"),
        "low": meta.get("regularMarketDayLow"),
        "volume": meta.get("regularMarketVolume"),
        "points": points,
        "source": "yahoo",
        "delayed": False,
    }


async def fetch_quote(client: httpx.AsyncClient, symbol: str) -> dict:
    resp = await client.get(
        CHART_URL.format(symbol=symbol),
        params={"interval": "5m", "range": "1d", "includePrePost": "true"},
    )
    resp.raise_for_status()
    q = parse_chart(resp.json())
    q["symbol"] = symbol
    return q


async def fetch_quotes(client: httpx.AsyncClient, symbols: list[str], concurrency: int = 4) -> tuple[dict, dict]:
    """Returns ({symbol: quote}, {symbol: error message})."""
    sem = asyncio.Semaphore(concurrency)
    quotes: dict = {}
    errors: dict = {}

    async def one(sym: str):
        async with sem:
            try:
                quotes[sym] = await fetch_quote(client, sym)
            except Exception as e:  # noqa: BLE001 - report per symbol
                errors[sym] = f"{type(e).__name__}: {e}"[:200]

    await asyncio.gather(*(one(s) for s in symbols))
    return quotes, errors


# Detail view: longer history. range -> bar interval
RANGES = {"1d": "5m", "5d": "15m", "1mo": "60m", "6mo": "1d", "1y": "1d", "5y": "1wk", "max": "1mo"}


async def fetch_chart(client: httpx.AsyncClient, symbol: str, rng: str = "1d") -> dict:
    interval = RANGES.get(rng, "1d")
    resp = await client.get(
        CHART_URL.format(symbol=symbol),
        params={"interval": interval, "range": rng, "includePrePost": "false"},
    )
    resp.raise_for_status()
    q = parse_chart(resp.json())
    q["symbol"] = symbol
    q["range"] = rng
    return q
