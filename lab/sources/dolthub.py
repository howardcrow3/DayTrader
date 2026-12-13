"""Daily prices for delisted symbols from DoltHub's post-no-preference/stocks.

A volunteer has published daily US prices there since April 2021, recording
each day's listings as they happened, so names that later delisted should
remain. Prices are NOT split-adjusted, so they only fill symbols Alpaca has no
bars for, and the source column marks them.

The SQL API returns at most 1,000 rows per query, so queries page with OFFSET.
"""
from __future__ import annotations

import httpx
import pandas as pd

API = "https://www.dolthub.com/api/v1alpha1/{db}/master"
PAGE = 1000


def _safe(symbol: str) -> str:
    if not symbol.replace("-", "").replace(".", "").isalnum():
        raise ValueError(f"bad symbol {symbol!r}")
    return symbol


def query_for(symbol: str, offset: int) -> str:
    s = _safe(symbol).replace("-", ".")
    return ("SELECT `date`, act_symbol, open, high, low, close, volume FROM ohlcv "
            f"WHERE act_symbol = '{s}' ORDER BY `date` LIMIT {PAGE} OFFSET {offset}")


def parse_rows(payload: dict) -> pd.DataFrame:
    if payload.get("query_execution_status") not in (None, "Success", "RowLimit"):
        raise RuntimeError(payload.get("query_execution_message") or "DoltHub query failed")
    rows = [(str(r["date"])[:10], str(r["act_symbol"]).replace(".", "-"), float(r["open"]), float(r["high"]),
             float(r["low"]), float(r["close"]), float(r["volume"])) for r in payload.get("rows") or []]
    return pd.DataFrame(rows, columns=["date", "symbol", "open", "high", "low", "close", "volume"])


def bars(symbol: str, db: str = "post-no-preference/stocks", http: httpx.Client | None = None) -> pd.DataFrame:
    http = http or httpx.Client(timeout=120)
    frames, offset = [], 0
    while True:
        r = http.get(API.format(db=db), params={"q": query_for(symbol, offset)})
        r.raise_for_status()
        df = parse_rows(r.json())
        frames.append(df)
        if len(df) < PAGE:
            break
        offset += PAGE
    return pd.concat(frames, ignore_index=True)
