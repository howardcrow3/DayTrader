"""Economic series from FRED's public CSV download (no API key needed)."""
from __future__ import annotations

import csv
import datetime as dt
import io

import httpx

CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv"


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


async def fetch_series(client: httpx.AsyncClient, series_id: str, start: str) -> list[tuple[str, float]]:
    # FRED's CDN stalls browser-like user agents coming from cloud servers; a plain client UA is served.
    resp = await client.get(CSV_URL, params={"id": series_id, "cosd": start},
                            headers={"User-Agent": f"python-httpx/{httpx.__version__}"})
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
