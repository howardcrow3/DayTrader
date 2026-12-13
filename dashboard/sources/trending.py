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


GOOGLE_NEWS_URL = "https://news.google.com/rss/search"
FINNHUB_NEWS_URL = "https://finnhub.io/api/v1/company-news"
PUBLISHER = re.compile(r"\s+[-|]\s+[^-|]{2,40}$")     # Google appends " - Publisher" to every headline


def google_query(symbol: str, company: str | None = None) -> str:
    """Search words for one stock. The company name keeps a short ticker from matching ordinary words."""
    return f'"{company}" {symbol} stock' if company else f"{symbol} stock"


def tidy_google(items: list[dict], symbol: str, now: float, hours: float = 48, keep: int = 12) -> list[dict]:
    """Recent items only, publisher moved from the headline into the summary, stamped with the stock."""
    out = []
    for i in sorted(items, key=lambda i: -i["published"]):
        if now - i["published"] > hours * 3600:
            continue
        m = PUBLISHER.search(i["title"])
        publisher = m.group(0).strip(" -|") if m else ""
        title = i["title"][: m.start()] if m else i["title"]
        out.append({**i, "title": title, "summary": f"via {publisher}" if publisher else "", "tickers": sorted(set(i["tickers"]) | {symbol})})
        if len(out) >= keep:
            break
    return out


async def fetch_google_news(client: httpx.AsyncClient, symbol: str, company: str | None = None) -> bytes:
    resp = await client.get(GOOGLE_NEWS_URL, params={"q": google_query(symbol, company), "hl": "en-US", "gl": "US", "ceid": "US:en"})
    resp.raise_for_status()
    return resp.content


def parse_finnhub_news(rows, symbol: str, source: str, topics: dict, now: float, hours: float = 48, keep: int = 12) -> list[dict]:
    from .news import clean, item_id, tag_topics
    out = []
    for r in rows if isinstance(rows, list) else []:
        title, when = clean(r.get("headline"), 300), r.get("datetime")
        if not title or not isinstance(when, (int, float)) or now - when > hours * 3600:
            continue
        summary = clean(r.get("summary"))
        via = f"via {r['source']}" if r.get("source") else ""
        out.append({"id": item_id(r.get("url") or "", title), "source": source, "title": title, "link": r.get("url") or "",
                    "summary": " · ".join(x for x in (via, summary) if x)[:400], "published": min(float(when), now),
                    "topics": tag_topics(f"{title} {summary}", topics), "tickers": [symbol]})
    out.sort(key=lambda i: -i["published"])
    return out[:keep]


async def fetch_finnhub_news(client: httpx.AsyncClient, symbol: str, token: str, today, days: int = 3):
    import datetime as dt
    resp = await client.get(FINNHUB_NEWS_URL, params={"symbol": symbol, "from": (today - dt.timedelta(days=days)).isoformat(),
                                                      "to": today.isoformat(), "token": token})
    resp.raise_for_status()
    return resp.json()


async def fetch_trending(client: httpx.AsyncClient, count: int = 25) -> list[str]:
    resp = await client.get(TRENDING_URL, params={"count": count})
    resp.raise_for_status()
    return parse_trending(resp.json())


async def fetch_headlines(client: httpx.AsyncClient, symbol: str) -> bytes:
    resp = await client.get(HEADLINES_URL, params={"s": symbol, "region": "US", "lang": "en-US"})
    resp.raise_for_status()
    return resp.content
