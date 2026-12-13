"""Stock/ETF quotes from Tiingo's IEX endpoint (free plan works from cloud servers).

Needs TIINGO_API_KEY from a free Tiingo account. One request returns every
ticker asked for. Free plan limits: 50 requests an hour, 1,000 a day and
500 different tickers a month; no indices or futures.
"""
from __future__ import annotations

import datetime as dt

import httpx

URL = "https://api.tiingo.com/iex/"


def _ts(iso: str | None) -> float | None:
    if not iso:
        return None
    try:
        return dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def to_tiingo(symbol: str) -> str:
    return symbol.lower()  # BRK-B stays BRK-B; Tiingo accepts the dash form


def parse_iex(payload: list) -> dict:
    out = {}
    for row in payload or []:
        sym = (row.get("ticker") or "").upper()
        if not sym:
            continue
        price = row.get("last") or row.get("tngoLast") or row.get("mid")
        prev = row.get("prevClose")
        change = pct = None
        if price is not None and prev:
            change = price - prev
            pct = change / prev * 100
        out[sym] = {
            "symbol": sym,
            "name": None,
            "price": price,
            "prev_close": prev,
            "change": change,
            "change_pct": pct,
            "currency": "USD",
            "time": _ts(row.get("lastSaleTimestamp") or row.get("timestamp")),
            "high": row.get("high"),
            "low": row.get("low"),
            "volume": row.get("volume"),
            "points": [],
            "source": "tiingo-iex",
            "delayed": False,
        }
    return out


async def fetch_quotes(client: httpx.AsyncClient, symbols: list[str], token: str) -> tuple[dict, dict]:
    resp = await client.get(
        URL,
        params={"tickers": ",".join(to_tiingo(s) for s in symbols)},
        headers={"Authorization": f"Token {token}", "Content-Type": "application/json"},
    )
    resp.raise_for_status()
    quotes = parse_iex(resp.json())
    errors = {s: "no data" for s in symbols if s.upper() not in quotes}
    return quotes, errors


def within_symbol_budget(month_seen: dict, symbols: list[str], priority: list[str], cap: int) -> tuple[list[str], dict]:
    """Keep this month's distinct-ticker count under `cap` (Tiingo free: 500).

    `month_seen` is {"month": "YYYY-MM", "symbols": [...]} from the store.
    Priority symbols (the watchlist) are always kept; new extra symbols are
    dropped once the budget is used. Returns (symbols to fetch, updated record).
    """
    month = dt.date.today().strftime("%Y-%m")
    seen = set(month_seen.get("symbols", [])) if month_seen.get("month") == month else set()
    keep = []
    for s in symbols:
        if s in seen or s in priority or len(seen) < cap:
            seen.add(s)
            keep.append(s)
    return keep, {"month": month, "symbols": sorted(seen)}


# --- charts for the detail view ---------------------------------------------------------
DAILY_URL = "https://api.tiingo.com/tiingo/daily/{t}/prices"
IEX_PRICES_URL = "https://api.tiingo.com/iex/{t}/prices"
# range -> (endpoint, days back, resample frequency, trading days kept for intraday)
CHART_RANGES = {
    "1d": ("iex", 6, "5min", 1),
    "5d": ("iex", 9, "15min", 5),
    "1mo": ("iex", 32, "1hour", None),
    "6mo": ("daily", 183, "daily", None),
    "1y": ("daily", 366, "daily", None),
    "5y": ("daily", 5 * 366, "weekly", None),
    "max": ("daily", 40 * 366, "monthly", None),
}


def parse_prices(rows: list[dict], keep_days: int | None = None) -> tuple[list, float | None]:
    """Tiingo price rows -> ([[unix ts, close], ...], previous session's close for 1-day charts)."""
    pts = []
    for r in rows or []:
        ts, close = _ts(r.get("date")), r.get("close")
        if ts is not None and close is not None:
            pts.append([ts, close])
    prev = None
    if keep_days:
        days = sorted({dt.datetime.fromtimestamp(t, dt.timezone.utc).date() for t, _ in pts})
        if days:
            keep = set(days[-keep_days:])
            before = [p for p in pts if dt.datetime.fromtimestamp(p[0], dt.timezone.utc).date() < min(keep)]
            prev = before[-1][1] if before else None
            pts = [p for p in pts if dt.datetime.fromtimestamp(p[0], dt.timezone.utc).date() in keep]
    return pts, prev


async def fetch_chart(client: httpx.AsyncClient, symbol: str, rng: str, token: str) -> dict:
    kind, back, freq, keep = CHART_RANGES.get(rng, CHART_RANGES["1y"])
    start = (dt.date.today() - dt.timedelta(days=back)).isoformat()
    url = (IEX_PRICES_URL if kind == "iex" else DAILY_URL).format(t=to_tiingo(symbol))
    resp = await client.get(url, params={"startDate": start, "resampleFreq": freq},
                            headers={"Authorization": f"Token {token}", "Content-Type": "application/json"})
    resp.raise_for_status()
    points, prev = parse_prices(resp.json(), keep)
    if not points:
        raise ValueError(f"no Tiingo prices for {symbol}")
    price = points[-1][1]
    change = pct = None
    if prev:
        change = price - prev
        pct = change / prev * 100
    return {"symbol": symbol, "name": None, "price": price, "prev_close": prev, "change": change, "change_pct": pct,
            "currency": "USD", "time": points[-1][0], "high": None, "low": None, "volume": None,
            "points": points, "source": "tiingo", "range": rng}
