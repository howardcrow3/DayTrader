"""Split- and dividend-adjusted daily bars from Tiingo, used for delisted names.

Tiingo's end-of-day endpoint keeps prices for tickers that later delisted
(SIVB, FRC, BBBY...), which Alpaca's free feed drops. It needs TIINGO_API_KEY,
the same free key the dashboard uses. The free plan allows 500 different
tickers a month, shared with the dashboard, so the lab spends at most
monthly_budget of them (tracked in the store) and leaves the rest alone.

A ticker that was reused by a newer company returns the newer company's rows
too; Tiingo has no point-in-time ticker map on the free plan, so the source
is recorded and these fills only cover symbols Alpaca has nothing for.
"""
from __future__ import annotations

import logging
import time

import httpx
import pandas as pd

URL = "https://api.tiingo.com/tiingo/daily/{t}/prices"
COLUMNS = ["date", "symbol", "open", "high", "low", "close", "volume"]
log = logging.getLogger("lab.tiingo")


def parse(symbol: str, payload: list) -> pd.DataFrame:
    rows = []
    for r in payload or []:
        close = r.get("adjClose", r.get("close"))
        if close is None:
            continue
        rows.append((str(r["date"])[:10], symbol,
                     float(r.get("adjOpen", r.get("open")) or close),
                     float(r.get("adjHigh", r.get("high")) or close),
                     float(r.get("adjLow", r.get("low")) or close),
                     float(close),
                     float(r.get("adjVolume", r.get("volume")) or 0.0)))
    return pd.DataFrame(rows, columns=COLUMNS)


def bars(symbol: str, token: str, start: str = "2016-01-01", http: httpx.Client | None = None,
         tries: int = 3, wait: float = 5.0) -> pd.DataFrame | None:
    """All adjusted bars since start; an empty frame if Tiingo has none; None if it kept failing."""
    http = http or httpx.Client(timeout=60)
    for attempt in range(tries):
        try:
            r = http.get(URL.format(t=symbol.lower()),
                         params={"startDate": start, "format": "json", "resampleFreq": "daily"},
                         headers={"Authorization": f"Token {token}"})
            if r.status_code == 404:
                return pd.DataFrame(columns=COLUMNS)
            r.raise_for_status()
            return parse(symbol, r.json()).sort_values("date").reset_index(drop=True)
        except (httpx.HTTPError, ValueError, KeyError) as e:
            if attempt == tries - 1:
                log.warning("tiingo: skipping %s after repeated failures: %s", symbol, str(e)[:200])
                return None
            time.sleep(wait * 2 ** attempt)
    return None
