"""Daily prices for delisted symbols from DoltHub's post-no-preference/stocks.

A volunteer has published daily US prices there since April 2021, recording
each day's listings as they happened, so names that later delisted should
remain. Prices are NOT split-adjusted, so they only fill symbols Alpaca has no
bars for, and the source column marks them.

The table's key starts with the date, so a query by symbol alone scans the
whole table and DoltHub's SQL API times out. Each query asks for one symbol in
one quarter (a date range the key can use, well under the 1,000-row cap).
A query that fails is retried with backoff; a symbol that still fails is
skipped and logged, never half-filled.
"""
from __future__ import annotations

import datetime as dt
import logging
import time

import httpx
import pandas as pd

API = "https://www.dolthub.com/api/v1alpha1/{db}/master"
COLUMNS = ["date", "symbol", "open", "high", "low", "close", "volume"]
log = logging.getLogger("lab.dolthub")


def _safe(symbol: str) -> str:
    if not symbol.replace("-", "").replace(".", "").isalnum():
        raise ValueError(f"bad symbol {symbol!r}")
    return symbol


def query_for(symbol: str, start: str, end: str) -> str:
    s = _safe(symbol).replace("-", ".")
    dt.date.fromisoformat(start), dt.date.fromisoformat(end)  # dates only, nothing else in the SQL
    return ("SELECT `date`, act_symbol, open, high, low, close, volume FROM ohlcv "
            f"WHERE `date` >= '{start}' AND `date` < '{end}' AND act_symbol = '{s}' LIMIT 1000")


def parse_rows(payload: dict) -> pd.DataFrame:
    if payload.get("query_execution_status") not in (None, "Success", "RowLimit"):
        raise RuntimeError(payload.get("query_execution_message") or "DoltHub query failed")
    rows = [(str(r["date"])[:10], str(r["act_symbol"]).replace(".", "-"), float(r["open"]), float(r["high"]),
             float(r["low"]), float(r["close"]), float(r["volume"])) for r in payload.get("rows") or []]
    return pd.DataFrame(rows, columns=COLUMNS)


def quarters(start: str, today: dt.date) -> list[tuple[str, str]]:
    out = []
    d = dt.date.fromisoformat(start).replace(day=1)
    d = d.replace(month=(d.month - 1) // 3 * 3 + 1)
    while d <= today:
        nxt = d.replace(year=d.year + 1, month=1) if d.month == 10 else d.replace(month=d.month + 3)
        out.append((d.isoformat(), nxt.isoformat()))
        d = nxt
    return out


def _query(http: httpx.Client, db: str, sql: str, tries: int = 3, wait: float = 5.0) -> pd.DataFrame:
    for attempt in range(tries):
        try:
            r = http.get(API.format(db=db), params={"q": sql})
            r.raise_for_status()
            return parse_rows(r.json())
        except (httpx.HTTPError, RuntimeError, ValueError) as e:
            if attempt == tries - 1:
                raise
            log.info("dolthub retry %d after: %s", attempt + 1, str(e)[:120])
            time.sleep(wait * 2 ** attempt)


def bars(symbol: str, db: str = "post-no-preference/stocks", start: str = "2016-01-01",
         http: httpx.Client | None = None, today: dt.date | None = None, wait: float = 5.0) -> pd.DataFrame | None:
    """All bars for one symbol since start, or None if DoltHub kept failing (logged, skipped)."""
    http = http or httpx.Client(timeout=120)
    frames = []
    try:
        for lo, hi in quarters(start, today or dt.date.today()):
            frames.append(_query(http, db, query_for(symbol, lo, hi), wait=wait))
    except Exception as e:
        log.warning("dolthub: skipping %s after repeated failures: %s", symbol, str(e)[:200])
        return None
    df = pd.concat(frames, ignore_index=True)
    return df.sort_values("date").reset_index(drop=True)
