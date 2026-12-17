"""SQLite cache: a key/value table for snapshots and a table for news items."""
from __future__ import annotations

import json
import functools
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS cache (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS news (
    id TEXT PRIMARY KEY,
    source TEXT NOT NULL,
    title TEXT NOT NULL,
    link TEXT,
    summary TEXT,
    published REAL NOT NULL,
    topics TEXT NOT NULL DEFAULT '[]',
    tickers TEXT NOT NULL DEFAULT '[]',
    first_seen REAL
);
CREATE INDEX IF NOT EXISTS news_published ON news(published DESC);
"""


def _locked(fn):
    @functools.wraps(fn)
    def inner(self, *args, **kwargs):
        with self._lock:
            return fn(self, *args, **kwargs)
    return inner


class Store:
    """One connection shared by the refresh loops and the request threads, so every method takes the lock:
    two threads inside the same sqlite3 connection at once raise "bad parameter or other API misuse"."""

    def __init__(self, path: Path | str):
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        # first_seen: when this server first stored the item. The news archive (lake/news.py) uses it as the
        # time the public could know the headline, since feeds can backdate `published`. Older databases lack it.
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(news)")}
        if "first_seen" not in cols:
            self.conn.execute("ALTER TABLE news ADD COLUMN first_seen REAL")
        self.conn.execute("CREATE INDEX IF NOT EXISTS news_first_seen ON news(first_seen)")
        self.conn.commit()

    # key/value -----------------------------------------------------------
    @_locked
    def put(self, key: str, value) -> None:
        self.conn.execute(
            "INSERT INTO cache(key, value, updated_at) VALUES(?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (key, json.dumps(value), time.time()),
        )
        self.conn.commit()

    @_locked
    def get(self, key: str, default=None):
        row = self.conn.execute("SELECT value FROM cache WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    @_locked
    def updated_at(self, key: str) -> float | None:
        row = self.conn.execute("SELECT updated_at FROM cache WHERE key=?", (key,)).fetchone()
        return row["updated_at"] if row else None

    # news ----------------------------------------------------------------
    @_locked
    def add_news(self, items: list[dict]) -> int:
        """Insert new items; returns how many were new."""
        now = time.time()
        before = self.conn.total_changes
        self.conn.executemany(
            "INSERT OR IGNORE INTO news(id, source, title, link, summary, published, topics, tickers, first_seen) "
            "VALUES(:id, :source, :title, :link, :summary, :published, :topics, :tickers, :first_seen)",
            [
                {**i, "topics": json.dumps(i.get("topics", [])), "tickers": json.dumps(i.get("tickers", [])),
                 "first_seen": now}
                for i in items
            ],
        )
        self.conn.commit()
        return self.conn.total_changes - before

    @_locked
    def prune_news(self, keep_days: float, max_items: int) -> None:
        cutoff = time.time() - keep_days * 86400
        self.conn.execute("DELETE FROM news WHERE published < ?", (cutoff,))
        self.conn.execute(
            "DELETE FROM news WHERE id NOT IN (SELECT id FROM news ORDER BY published DESC LIMIT ?)",
            (max_items,),
        )
        self.conn.commit()

    @_locked
    def list_news(self, limit: int = 200, topic: str | None = None, source: str | None = None) -> list[dict]:
        rows = self.conn.execute("SELECT * FROM news ORDER BY published DESC").fetchall()
        out = []
        for r in rows:
            item = dict(r)
            item["topics"] = json.loads(item["topics"])
            item["tickers"] = json.loads(item["tickers"])
            if topic and topic not in item["topics"]:
                continue
            if source and item["source"] != source:
                continue
            out.append(item)
            if len(out) >= limit:
                break
        return out
