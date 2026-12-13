"""The ledger: every strategy file ever tested, with its trial count and verdict.

A strategy is identified by the hash of its file, so editing a file and
re-running it is a new entry and adds its trials again. The backtester writes
the ledger; nothing else should. It lives in the store (S3), not in git.
"""
from __future__ import annotations

import datetime as dt

from .store import Store

KEY = "ledger/ledger.json"


def load(store: Store) -> list[dict]:
    return store.get_json(KEY) or []


def total_trials(entries: list[dict]) -> int:
    return sum(e["trials"] for e in entries)


def trial_sharpes(entries: list[dict]) -> list[float]:
    return [e["per_day_sharpe"] for e in entries if e.get("per_day_sharpe") is not None]


def seen(entries: list[dict], file_hash: str) -> bool:
    return any(e["hash"] == file_hash for e in entries)


def append(store: Store, entries: list[dict], entry: dict) -> list[dict]:
    entry = {"tested_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"), **entry}
    entries = entries + [entry]
    store.put_json(KEY, entries)
    return entries
