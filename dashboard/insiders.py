"""Scores insider purchases and congressional trades so the panel shows signal, not noise.

Every score is a sum of named parts, kept with the item, so the detail view can
show exactly why something scored what it did. Weights live in config.toml.
"""
from __future__ import annotations

import datetime as dt
import math
from collections import defaultdict


def _within(a: str, b: str, window: int) -> bool:
    d = _days(a, b)
    return d is not None and d <= window


def _days(a: str, b: str) -> int | None:
    try:
        return abs((dt.date.fromisoformat(a) - dt.date.fromisoformat(b)).days)
    except ValueError:
        return None


def _log_points(value: float | None, floor: float, per_decade: float, cap: float) -> float:
    if not value or value <= floor:
        return 0.0
    return min(cap, per_decade * math.log10(value / floor))


def _money(v: float) -> str:
    return f"${v / 1e6:.1f}M" if v >= 1e6 else f"${v / 1e3:.0f}K"


def score_insiders(buys: list[dict], news_tickers: set[str], window: int = 14) -> list[dict]:
    """Adds score + reasons to each Form 4 purchase."""
    by_symbol: dict[str, list[dict]] = defaultdict(list)
    for b in buys:
        by_symbol[b["symbol"]].append(b)
    out = []
    for b in buys:
        parts: list[tuple[str, float]] = []
        parts.append((f"{_money(b['value'])} bought on the open market", _log_points(b["value"], 50_000, 20, 40)))
        if b.get("top_role"):
            parts.append((f"Bought by a top officer ({b['role']})", 20))
        elif "Director" in b["role"] or "Officer" in b["role"] or b["role"] not in ("10% owner", "Insider"):
            parts.append((f"Bought by an insider ({b['role']})", 12))
        else:
            parts.append((f"Bought by a large holder ({b['role']})", 6))
        peers = {x["who"] for x in by_symbol[b["symbol"]]
                 if x["who"] != b["who"] and _within(x["trade_date"], b["trade_date"], window)}
        if peers:
            parts.append((f"{len(peers) + 1} insiders bought within {window} days", 25 if len(peers) >= 2 else 15))
        if b.get("stake_change") and b["stake_change"] >= 0.1:
            parts.append((f"Raised their stake {b['stake_change'] * 100:.0f}%", 10))
        if b["symbol"] in news_tickers:
            parts.append(("Also in today's news", 5))
        out.append({**b, "score": round(min(100, sum(p for _, p in parts))),
                    "reasons": [{"text": t, "points": round(p)} for t, p in parts if p > 0],
                    "cluster": sorted(peers)})
    return out


def score_congress(trades: list[dict], committees: dict, sectors: dict[str, str], committee_sectors: dict[str, list[str]],
                   insider_symbols: set[str], news_tickers: set[str], window: int = 30) -> list[dict]:
    """Adds score + reasons to each congressional trade."""
    members = committees.get("members", {})
    names = committees.get("names", {})
    by_symbol: dict[str, list[dict]] = defaultdict(list)
    for t in trades:
        by_symbol[t["symbol"]].append(t)
    out = []
    for t in trades:
        parts: list[tuple[str, float]] = []
        parts.append((f"Reported size {t['amount'] or 'unknown'}", _log_points(t.get("value"), 8_000, 12, 30)))
        parts.append(("Purchase" if t["side"] == "buy" else "Sale", 15 if t["side"] == "buy" else 5))
        sector = sectors.get(t["symbol"])
        matches = []
        if sector:
            for cid in members.get(t.get("bioguide") or "", []):
                if sector in committee_sectors.get(cid, []):
                    matches.append(names.get(cid, cid))
        if matches:
            parts.append((f"Sits on {matches[0]}, which oversees {sector.lower()}", 25))
        others = {x["who"] for x in by_symbol[t["symbol"]]
                  if x["who"] != t["who"] and x["side"] == t["side"] and _within(x["trade_date"], t["trade_date"], window)}
        if others:
            parts.append((f"{len(others) + 1} members made the same trade within {window} days", 20 if len(others) >= 2 else 10))
        if t["side"] == "buy" and t["symbol"] in insider_symbols:
            parts.append(("Company insiders are buying too", 10))
        if t["symbol"] in news_tickers:
            parts.append(("Also in today's news", 5))
        lag = _days(t["filed"], t["trade_date"])
        out.append({**t, "sector": sector, "committees": [names.get(c, c) for c in members.get(t.get("bioguide") or "", [])],
                    "committee_match": matches, "lag_days": lag,
                    "score": round(min(100, sum(p for _, p in parts))),
                    "reasons": [{"text": x, "points": round(p)} for x, p in parts if p > 0],
                    "cluster": sorted(others)})
    return out


QUIET_FLOOR = 15      # below this an item says nothing worth a row, even on a quiet day


def feed(insiders: list[dict], congress: list[dict], min_score: int, limit: int = 60, min_items: int = 8) -> list[dict]:
    """Both kinds merged, best first, newest breaking ties.

    On a quiet day nothing clears `min_score` and the panel used to go blank, which reads as broken. So when
    fewer than `min_items` clear it, the best of the rest fill in, marked `below` so the page can show them as
    the quieter trades they are. Badges and "in the news" still use only what cleared the bar.
    """
    ranked = sorted(insiders + congress, key=lambda x: (x["score"], x.get("filed", "")), reverse=True)
    items = [x for x in ranked if x["score"] >= min_score][:limit]
    if len(items) < min_items:
        rest = [x for x in ranked if QUIET_FLOOR <= x["score"] < min_score]
        items += [{**x, "below": True} for x in rest[: min_items - len(items)]]
    return items


def ticker_flags(items: list[dict]) -> dict[str, dict]:
    """Best insider/congress item per ticker, for badges on the stock list."""
    best: dict[str, dict] = {}
    for x in items:
        if x.get("below"):
            continue  # shown to fill a quiet panel, not strong enough for a badge
        if not x.get("symbol"):
            continue  # Polymarket alerts have no ticker
        cur = best.get(x["symbol"])
        if not cur or x["score"] > cur["score"]:
            best[x["symbol"]] = {"kind": x["kind"], "score": x["score"], "id": x["id"],
                                 "label": ("Insider buy" if x["kind"] == "insider" else f"Congress {x['side']}")}
    return best
