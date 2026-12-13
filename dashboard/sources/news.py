"""Headlines from RSS/Atom feeds, tagged by topic keywords."""
from __future__ import annotations

import calendar
import hashlib
import html
import os
import re
import time

import feedparser
import httpx

PLAIN_AGENT = "blackumber-dashboard/1.0 (news reader)"
TAG_RE = re.compile(r"<[^>]+>")
TICKER_RE = re.compile(r"(?:\$|\b(?:NYSE|NASDAQ|Nasdaq):\s?)([A-Z]{1,5}(?:\.[A-Z])?)\b")


def clean(text: str | None, limit: int = 400) -> str:
    text = html.unescape(TAG_RE.sub(" ", text or ""))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit] + ("…" if len(text) > limit else "")


def tag_topics(text: str, topics: dict[str, list[str]]) -> list[str]:
    low = f" {text.lower()} "
    return [name for name, words in topics.items() if any(w.lower() in low for w in words)]


def item_id(link: str, title: str) -> str:
    return hashlib.sha1((link or title).encode()).hexdigest()[:16]


def parse_feed(content: bytes | str, source: str, topics: dict[str, list[str]], now: float | None = None) -> list[dict]:
    now = now or time.time()
    parsed = feedparser.parse(content)
    items = []
    for e in parsed.entries:
        title = clean(e.get("title"), 300)
        if not title:
            continue
        link = e.get("link", "")
        when = e.get("published_parsed") or e.get("updated_parsed")
        published = calendar.timegm(when) if when else now
        published = min(published, now)  # some feeds post-date items
        summary = clean(e.get("summary") or e.get("description"))
        text = f"{title} {summary}"
        items.append({
            "id": item_id(link, title),
            "source": source,
            "title": title,
            "link": link,
            "summary": summary,
            "published": published,
            "topics": tag_topics(text, topics),
            "tickers": sorted(set(TICKER_RE.findall(text))),
        })
    return items


async def fetch_feed(client: httpx.AsyncClient, feed: dict, topics: dict) -> list[dict]:
    # plain = true in config.toml: send an ordinary client name. Some government sites refuse a browser-like one from a server.
    agent = PLAIN_AGENT if feed.get("plain") else os.environ.get("SEC_USER_AGENT") if feed.get("sec") else None
    if feed.get("sec") and not agent:
        raise RuntimeError("SEC_USER_AGENT is not set, and the SEC refuses requests without it")
    resp = await client.get(feed["url"], headers={"User-Agent": agent} if agent else None)
    resp.raise_for_status()
    items = parse_feed(resp.content, feed["name"], topics)
    for i in items:   # a feed can tag everything it carries ("World"), whatever the words say
        i["topics"] = list(dict.fromkeys(list(feed.get("tags", [])) + i["topics"]))
    return items
