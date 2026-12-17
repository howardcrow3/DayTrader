"""Daily bars from Alpaca's free market data plan.

The free "Basic" plan serves historical bars from 2016 (all exchanges, SIP) as
long as the request ends more than 15 minutes ago, at up to 200 calls a minute.
Bars are split- and dividend-adjusted (adjustment=all).

The asset list includes inactive (delisted) symbols; whether Alpaca still has
their bars is what `python -m lab check-delisted` finds out.
"""
from __future__ import annotations

import logging
import re
import time

import httpx
import pandas as pd

DATA = "https://data.alpaca.markets/v2/stocks/bars"
ASSETS = "https://paper-api.alpaca.markets/v2/assets"
COLUMNS = ["date", "symbol", "open", "high", "low", "close", "volume"]
# Real tickers only: the asset list also carries CUSIP-like ids (0029900E0)
# that make the bars endpoint reject a whole batch.
TICKER = re.compile(r"^[A-Z][A-Z.\-]{0,9}$")
log = logging.getLogger("lab.alpaca")


def valid(symbol: str) -> bool:
    return bool(TICKER.match(symbol))


def headers(key: str, secret: str) -> dict:
    return {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret}


def to_alpaca(symbol: str) -> str:
    return symbol.replace("-", ".")


def from_alpaca(symbol: str) -> str:
    return symbol.replace(".", "-")


def parse_bars(payload: dict) -> pd.DataFrame:
    rows = []
    for sym, bars in (payload.get("bars") or {}).items():
        for b in bars or []:
            rows.append((b["t"][:10], from_alpaca(sym), b["o"], b["h"], b["l"], b["c"], b["v"]))
    return pd.DataFrame(rows, columns=COLUMNS)


def parse_assets(payload: list) -> pd.DataFrame:
    rows = [(from_alpaca(a["symbol"]), a.get("name") or "", a.get("exchange") or "", a.get("status") or "",
             bool(a.get("tradable"))) for a in payload
            if a.get("class", "us_equity") == "us_equity" and valid(a.get("symbol", ""))]
    return pd.DataFrame(rows, columns=["symbol", "name", "exchange", "status", "tradable"])


class Client:
    def __init__(self, key: str, secret: str, per_minute: int = 180, http: httpx.Client | None = None):
        if not key or not secret:
            raise SystemExit("Set ALPACA_KEY_ID and ALPACA_SECRET_KEY (free Alpaca paper account).")
        self.http = http or httpx.Client(headers=headers(key, secret), timeout=60)
        self.gap = 60.0 / per_minute
        self._last = 0.0

    def _get(self, url: str, params: dict):
        wait = self._last + self.gap - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        for attempt in range(5):
            self._last = time.monotonic()
            r = self.http.get(url, params=params)
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(2 ** attempt * 5)
                continue
            r.raise_for_status()
            return r.json()
        r.raise_for_status()

    def assets(self, status: str) -> pd.DataFrame:
        return parse_assets(self._get(ASSETS, {"status": status, "asset_class": "us_equity"}))

    def bars(self, symbols: list[str], start: str, end: str, adjustment: str = "all") -> pd.DataFrame:
        """Bars for a batch; a batch the API rejects (400) is split until the bad symbols are found and skipped.

        adjustment: "all" (split and dividend adjusted, the lab's default) or "raw" (as traded, for the lake)."""
        symbols = [s for s in symbols if valid(to_alpaca(s))]
        if not symbols:
            return pd.DataFrame(columns=COLUMNS)
        try:
            return self._bars(symbols, start, end, adjustment)
        except httpx.HTTPStatusError as e:
            if e.response.status_code != 400:
                raise
            if len(symbols) == 1:
                log.warning("skipping %s: %s", symbols[0], e.response.text[:200])
                return pd.DataFrame(columns=COLUMNS)
            mid = len(symbols) // 2
            return pd.concat([self.bars(symbols[:mid], start, end, adjustment),
                              self.bars(symbols[mid:], start, end, adjustment)],
                             ignore_index=True)

    def _bars(self, symbols: list[str], start: str, end: str, adjustment: str = "all") -> pd.DataFrame:
        frames, token = [], None
        params = {"symbols": ",".join(to_alpaca(s) for s in symbols), "timeframe": "1Day", "start": start,
                  "end": end, "adjustment": adjustment, "feed": "sip", "limit": 10000}
        while True:
            if token:
                params["page_token"] = token
            payload = self._get(DATA, params)
            frames.append(parse_bars(payload))
            token = payload.get("next_page_token")
            if not token:
                break
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=COLUMNS)
