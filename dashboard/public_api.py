"""A small read-only API for other programs: /api/v1/...

It is off until API_TOKEN is set in .env. Every request must then carry that token, either as
`Authorization: Bearer <token>` or as `X-API-Key: <token>`. Nothing here changes anything, and the
shapes are kept smaller and steadier than the ones the page itself uses.

On the hosted site the Google sign-in sits in front of everything, so this path also has to be let
through there (oauth2-proxy `--skip-auth-route=^/api/v1/`). Until both are done it answers nobody.
"""
from __future__ import annotations

import hmac
import os
import time

from fastapi import APIRouter, Depends, HTTPException, Request

QUOTE_FIELDS = ("symbol", "price", "change", "change_pct", "prev_close", "time", "stale", "delayed", "proxy", "source")
STORY_FIELDS = ("id", "title", "summary", "kind", "tier", "tickers", "topics", "outlets", "count", "first", "last", "tone", "lead")
SIGNAL_FIELDS = ("id", "kind", "tone", "title", "detail", "score", "symbol", "story_id", "url")
ALERT_FIELDS = ("id", "monitor", "kind", "at", "title", "detail", "symbol", "story_id", "url")


def _pick(row: dict | None, fields) -> dict | None:
    return None if row is None else {k: row.get(k) for k in fields if row.get(k) is not None}


def require_token(request: Request) -> None:
    want = os.environ.get("API_TOKEN", "")
    if len(want) < 16:
        raise HTTPException(503, "The read-only API is off. Set API_TOKEN (16 characters or more) in .env to turn it on.")
    auth = request.headers.get("authorization", "")
    got = auth[7:] if auth.lower().startswith("bearer ") else request.headers.get("x-api-key", "")
    if not got or not hmac.compare_digest(got.encode(), want.encode()):
        raise HTTPException(401, "Missing or wrong API token.")


def build_router(store, cfg: dict, tiles, signals, brief) -> APIRouter:
    """`tiles()` gives the market strip, `signals()` the current signals, `brief()` the daily brief."""
    r = APIRouter(prefix="/api/v1", dependencies=[Depends(require_token)])

    @r.get("")
    def index():
        return {"name": "Blackumber read-only API", "version": 1, "now": time.time(),
                "endpoints": ["/api/v1/summary", "/api/v1/markets", "/api/v1/quotes?symbols=AAPL,MSFT", "/api/v1/stories?limit=20&kind=Earnings",
                              "/api/v1/signals", "/api/v1/brief", "/api/v1/alerts", "/api/v1/calendar"]}

    def markets_now():
        return [{"label": m["label"], "symbol": m["symbol"], "unit": m.get("unit"), "quote": _pick(m.get("quote"), QUOTE_FIELDS)} for m in tiles()]

    @r.get("/markets")
    def markets():
        return {"now": time.time(), "markets": markets_now()}

    @r.get("/quotes")
    def quotes(symbols: str | None = None):
        have = store.get("quotes", {})
        want = [s.strip().upper() for s in symbols.split(",") if s.strip()][:100] if symbols else sorted(have)
        return {"now": time.time(), "quotes": {s: _pick(have[s], QUOTE_FIELDS) for s in want if s in have},
                "unknown": [s for s in want if s not in have]}

    @r.get("/stories")
    def stories(limit: int = 20, kind: str | None = None, ticker: str | None = None, topic: str | None = None):
        rows = store.get("stories", [])
        if kind:
            rows = [s for s in rows if (s.get("kind") or "").lower() == kind.lower()]
        if ticker:
            rows = [s for s in rows if ticker.upper() in s.get("tickers", [])]
        if topic:
            rows = [s for s in rows if topic.lower() in [t.lower() for t in s.get("topics", [])]]
        return {"now": time.time(), "stories": [_pick(s, STORY_FIELDS) for s in rows[: max(1, min(limit, 100))]]}

    @r.get("/signals")
    def signal_list():
        return {"now": time.time(), "signals": [_pick(s, SIGNAL_FIELDS) for s in signals()]}

    @r.get("/brief")
    def daily_brief():
        return brief()

    @r.get("/alerts")
    def alerts(limit: int = 50):
        return {"now": time.time(), "alerts": [_pick(a, ALERT_FIELDS) for a in store.get("alerts", [])[: max(1, min(limit, 200))]]}

    @r.get("/calendar")
    def calendar():
        return {"now": time.time(), "events": store.get("calendar", [])}

    @r.get("/summary")
    def summary():
        b = brief()
        return {"now": time.time(), "headline": b.get("headline"), "lines": b.get("lines"), "markets": markets_now(),
                "signals": [_pick(s, SIGNAL_FIELDS) for s in signals()[:10]],
                "stories": [_pick(s, STORY_FIELDS) for s in store.get("stories", [])[:10]]}

    return r
