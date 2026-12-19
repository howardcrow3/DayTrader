"""Economic series from FRED.

With FRED_API_KEY set (free at https://fredaccount.stlouisfed.org/apikey), series come from the
official API. Without it we fall back to the keyless fredgraph.csv download, which FRED's CDN has
refused with "403 Access Denied" to scripts since about 2026-12-18, home connections included.
"""
from __future__ import annotations

import asyncio
import csv
import datetime as dt
import io
import os
import time

import httpx

CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv"
API_URL = "https://api.stlouisfed.org/fred/series/observations"
KEY_ENV = "FRED_API_KEY"
API_MIN_GAP = 0.6  # seconds between API calls: FRED allows 120 requests a minute per key
CSV_403_HINT = (f"FRED refused the keyless CSV download (403); set {KEY_ENV} "
                "(free at fredaccount.stlouisfed.org/apikey)")

_next_slot = 0.0  # monotonic time the next API call may start


def parse_csv(text: str) -> list[tuple[str, float]]:
    """Parse fredgraph.csv into [(YYYY-MM-DD, value)], skipping missing ('.') values."""
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return []
    out = []
    for row in rows[1:]:  # header is DATE or observation_date, then the series id
        if len(row) < 2 or row[1] in ("", "."):
            continue
        try:
            out.append((row[0], float(row[1])))
        except ValueError:
            continue
    return out


def transform(obs: list[tuple[str, float]], kind: str, scale: float = 1.0) -> list[tuple[str, float]]:
    if kind == "yoy":
        return [(d, (v / obs[i - 12][1] - 1) * 100) for i, (d, v) in enumerate(obs) if i >= 12 and obs[i - 12][1]]
    if kind == "change":
        return [(d, (v - obs[i - 1][1]) * scale) for i, (d, v) in enumerate(obs) if i >= 1]
    return [(d, v * scale) for d, v in obs]


def summarize(item: dict, obs: list[tuple[str, float]]) -> dict:
    """Build the card for one macro indicator."""
    series = transform(obs, item.get("transform", "level"), item.get("scale", 1.0))
    latest = series[-1] if series else None
    prior = series[-2] if len(series) > 1 else None
    year_ago = None
    if latest:
        target = dt.date.fromisoformat(latest[0]) - dt.timedelta(days=365)
        for d, v in reversed(series):
            if dt.date.fromisoformat(d) <= target + dt.timedelta(days=3):
                year_ago = (d, v)
                break
    return {
        "label": item["label"],
        "fred": item["fred"],
        "unit": item.get("unit", ""),
        "decimals": item.get("decimals", 1),
        "note": item.get("note", ""),
        "group": item.get("group"),
        "latest": latest,
        "prior": prior,
        "year_ago": year_ago,
        "series": series,
    }


def parse_api(payload: dict) -> list[tuple[str, float]]:
    """Parse the API's observations JSON into [(YYYY-MM-DD, value)], skipping missing ('.') values."""
    out = []
    for row in payload.get("observations") or []:
        try:
            out.append((row["date"], float(row["value"])))
        except (KeyError, TypeError, ValueError):
            continue
    return out


async def _pace() -> None:
    """Space API calls out so a full refresh stays under FRED's per-minute limit."""
    global _next_slot
    now = time.monotonic()
    slot = max(now, _next_slot)
    _next_slot = slot + API_MIN_GAP  # reserved before awaiting, so concurrent callers queue up
    if slot > now:
        await asyncio.sleep(slot - now)


async def _fetch_api(client: httpx.AsyncClient, series_id: str, start: str, key: str) -> list[tuple[str, float]]:
    params = {"series_id": series_id, "api_key": key, "file_type": "json", "observation_start": start}
    for attempt in range(3):
        await _pace()
        resp = await client.get(API_URL, params=params,
                                headers={"User-Agent": f"python-httpx/{httpx.__version__}"})
        if resp.status_code == 429 and attempt < 2:
            await asyncio.sleep(5 * (attempt + 1))
            continue
        if resp.status_code >= 400:
            # Never let the URL (it carries the key) reach logs or the health page.
            try:
                msg = resp.json().get("error_message", "")
            except ValueError:
                msg = ""
            raise RuntimeError(f"FRED API {resp.status_code} for {series_id}: {msg}".rstrip(": "))
        return parse_api(resp.json())
    raise RuntimeError(f"FRED API kept answering 429 for {series_id}")


async def fetch_series(client: httpx.AsyncClient, series_id: str, start: str) -> list[tuple[str, float]]:
    key = os.environ.get(KEY_ENV)
    if key:
        return await _fetch_api(client, series_id, start, key)
    # FRED's CDN stalls browser-like user agents coming from cloud servers; a plain client UA is served.
    resp = await client.get(CSV_URL, params={"id": series_id, "cosd": start},
                            headers={"User-Agent": f"python-httpx/{httpx.__version__}"})
    if resp.status_code == 403:
        raise RuntimeError(CSV_403_HINT)
    resp.raise_for_status()
    return parse_csv(resp.text)


async def fetch_chart(client: httpx.AsyncClient, series_id: str, symbol: str, rng: str) -> dict:
    """End-of-day index history from FRED for the detail chart (no intraday)."""
    back = {"1d": 14, "5d": 14, "1mo": 35, "6mo": 185, "1y": 370, "5y": 5 * 366, "max": 40 * 366}.get(rng, 370)
    start = (dt.date.today() - dt.timedelta(days=back)).isoformat()
    obs = await fetch_series(client, series_id, start)
    if not obs:
        raise ValueError(f"no FRED data for {series_id}")
    points = [[dt.datetime.fromisoformat(d).replace(hour=21, tzinfo=dt.timezone.utc).timestamp(), v] for d, v in obs]
    price = points[-1][1]
    prev = points[-2][1] if len(points) > 1 else None
    return {"symbol": symbol, "name": None, "price": price, "prev_close": prev,
            "change": price - prev if prev else None, "change_pct": (price - prev) / prev * 100 if prev else None,
            "currency": None, "time": points[-1][0], "high": None, "low": None, "volume": None,
            "points": points, "source": "fred", "delayed": True, "as_of": obs[-1][0], "range": rng}
