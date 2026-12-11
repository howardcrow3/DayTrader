"""Stocks that are moving in the news.

Combines Yahoo's trending-tickers list (driven by what people are reading and
searching) with ticker mentions in the stored headlines, so the set rotates
on its own as the news changes.
"""
from __future__ import annotations

import re

import httpx

TRENDING_URL = "https://query1.finance.yahoo.com/v1/finance/trending/US"
HEADLINES_URL = "https://feeds.finance.yahoo.com/rss/2.0/headline"

# Exclude indices, futures, currencies and crypto: the market strip covers those.
NOT_A_STOCK = re.compile(r"[\^=]|-USD$|\.X$")


def parse_trending(payload: dict) -> list[str]:
    result = ((payload.get("finance") or {}).get("result") or [{}])[0] or {}
    return [q["symbol"] for q in result.get("quotes", []) if q.get("symbol")]


def rank(yahoo: list[str], mention_counts: dict[str, int], exclude: set[str], limit: int) -> list[dict]:
    """Score = Yahoo rank points + 2 per headline mention. Returns [{symbol, score, mentions, yahoo_rank}]."""
    scores: dict[str, dict] = {}
    for i, sym in enumerate(yahoo):
        if NOT_A_STOCK.search(sym) or sym in exclude:
            continue
        scores[sym] = {"symbol": sym, "yahoo_rank": i + 1, "mentions": 0, "score": max(len(yahoo) - i, 1)}
    for sym, n in mention_counts.items():
        if NOT_A_STOCK.search(sym) or sym in exclude:
            continue
        s = scores.setdefault(sym, {"symbol": sym, "yahoo_rank": None, "mentions": 0, "score": 0})
        s["mentions"] = n
        s["score"] += 2 * n
    ordered = sorted(scores.values(), key=lambda s: (-s["score"], s["symbol"]))
    return ordered[:limit]


async def fetch_trending(client: httpx.AsyncClient, count: int = 25) -> list[str]:
    resp = await client.get(TRENDING_URL, params={"count": count})
    resp.raise_for_status()
    return parse_trending(resp.json())


async def fetch_headlines(client: httpx.AsyncClient, symbol: str) -> bytes:
    resp = await client.get(HEADLINES_URL, params={"s": symbol, "region": "US", "lang": "en-US"})
    resp.raise_for_status()
    return resp.content
