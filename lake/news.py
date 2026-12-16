"""Archive the dashboard's headlines into the lake before the dashboard prunes them.

RSS feeds carry only their latest items and the dashboard keeps a week, so every headline not
copied here is lost for good. Each run reads the dashboard's SQLite file read-only, takes the rows
stored since the last run, and writes them as one Parquet part:

  norm/news_items/year=YYYY/month=MM/part-<run time>.parquet   rows by the month of known_at
  _state/news_archive.json                                     watermark + recently archived ids

Point in time: `known_at` is the later of `published` and `first_seen` (when the dashboard first
stored the item), because feeds can backdate `published`. Rows stored before the dashboard kept
first_seen use `published` and say so in `known_at_from`.

Only headline, summary and link are kept, never article bodies. `licence` comes from lake.toml.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import sqlite3
import time
from pathlib import Path

import pandas as pd

from lab.store import Store

log = logging.getLogger("lake.news")
TABLE = "norm/news_items"
STATE = "_state/news_archive.json"
COLUMNS = ["id", "source", "title", "link", "summary", "published", "first_seen", "event_time", "known_at",
           "known_at_from", "ingested_at", "tickers", "topics", "story_id", "licence", "raw_key"]


def read_dashboard(db: Path, since: float) -> tuple[list[dict], dict]:
    """Rows stored after `since` (by first_seen, else published), and the story id of each article."""
    if not db.exists():
        raise FileNotFoundError(f"dashboard database not found: {db}")
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(news)")}
        seen = "first_seen" if "first_seen" in cols else "NULL"
        rows = [dict(r) for r in conn.execute(
            f"SELECT id, source, title, link, summary, published, topics, tickers, {seen} AS first_seen "
            f"FROM news WHERE COALESCE({seen}, published) > ? ORDER BY COALESCE({seen}, published)", (since,))]
        got = conn.execute("SELECT value FROM cache WHERE key='story_members'").fetchone()
        members = json.loads(got["value"]) if got else {}
    finally:
        conn.close()
    return rows, members


def licence_for(source: str, cfg: dict) -> str:
    return cfg.get("licence", {}).get(source, cfg.get("default_licence", "personal"))


def to_frame(rows: list[dict], members: dict, cfg: dict, now: float) -> pd.DataFrame:
    out = []
    for r in rows:
        seen = r.get("first_seen")
        known = max(r["published"], seen) if seen is not None else r["published"]
        out.append({
            "id": r["id"], "source": r["source"], "title": r["title"], "link": r.get("link") or "",
            "summary": r.get("summary") or "",
            "published": r["published"], "first_seen": seen, "event_time": r["published"], "known_at": known,
            "known_at_from": "first_seen" if seen is not None and seen >= r["published"] else "published",
            "ingested_at": now,
            "tickers": json.loads(r.get("tickers") or "[]"), "topics": json.loads(r.get("topics") or "[]"),
            "story_id": members.get(r["id"]),
            "licence": licence_for(r["source"], cfg), "raw_key": "dashboard:news",
        })
    df = pd.DataFrame(out, columns=COLUMNS)
    for c in ("published", "first_seen", "event_time", "known_at", "ingested_at"):
        df[c] = pd.to_datetime(df[c], unit="s", utc=True)
    df["story_id"] = df["story_id"].astype("string")
    return df


def archive(store: Store, db: Path, cfg: dict, now: float | None = None) -> int:
    """Copy new headlines into the lake; returns how many rows were written. Safe to run again."""
    now = now or time.time()
    state = store.get_json(STATE) or {"watermark": 0.0, "recent": {}, "rows": 0}
    overlap = float(cfg.get("overlap_seconds", 600))
    since = max(0.0, state["watermark"] - overlap) if state["watermark"] else 0.0
    rows, members = read_dashboard(db, since)
    recent: dict[str, float] = state.get("recent", {})
    fresh = [r for r in rows if r["id"] not in recent]
    df = to_frame(fresh, members, cfg, now)
    stamp = dt.datetime.fromtimestamp(now, dt.timezone.utc).strftime("%Y%m%dT%H%M%S")
    if len(df):
        for (y, m), part in df.groupby([df["known_at"].dt.year, df["known_at"].dt.month]):
            store.put_frame(f"{TABLE}/year={y:04d}/month={m:02d}/part-{stamp}.parquet", part.reset_index(drop=True))
    for r in rows:
        recent.setdefault(r["id"], r.get("first_seen") or r["published"])
    marks = [r.get("first_seen") or r["published"] for r in rows]
    watermark = max([state["watermark"], *marks])
    keep_after = watermark - float(cfg.get("remember_days", 14)) * 86400
    state = {"watermark": watermark, "recent": {k: v for k, v in recent.items() if v >= keep_after},
             "rows": int(state.get("rows", 0)) + len(df),
             "last_run": dt.datetime.fromtimestamp(now, dt.timezone.utc).isoformat(timespec="seconds"),
             "last_written": len(df)}
    store.put_json(STATE, state)
    log.info("news archive: %d read, %d new, %d total", len(rows), len(df), state["rows"])
    return len(df)


def load(store: Store, known_by: pd.Timestamp | None = None, licences: set[str] | None = None) -> pd.DataFrame:
    """The archive as one frame, one row per id (earliest known_at), optionally as of `known_by`."""
    keys = [k for k in store.keys(TABLE + "/") if k.endswith(".parquet")]
    if not keys:
        return pd.DataFrame(columns=COLUMNS)
    df = pd.concat([store.get_frame(k) for k in keys], ignore_index=True)
    df = df.sort_values("known_at").drop_duplicates("id", keep="first")
    if known_by is not None:
        df = df[df["known_at"] <= known_by]
    if licences is not None:
        df = df[df["licence"].isin(licences)]
    return df.reset_index(drop=True)
