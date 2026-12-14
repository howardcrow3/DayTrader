"""What kind of news a story is, how far to trust where it came from, and whether the price or the
headline moved first.

Nothing here fetches anything and nothing here uses a model: every answer is a rule that can be read
below and is covered by a test.

- Source tiers. Each feed in config.toml carries a tier: 1 for an official source (a central bank or a
  statistics agency publishing its own release), 2 for a major newsroom, 3 for an aggregator. A story is
  as good as its best source, and ranking leans on that.
- Kind. A story is sorted into one of a few kinds (earnings, deal, central bank, economic data and so
  on) from the words in its headlines.
- Lead and lag. Every quote refresh leaves a price sample behind. When a story about one stock appears,
  the samples say how much of the day's move had already happened before the first headline.
"""
from __future__ import annotations

import hashlib
from collections import Counter
import re

DAY = 86400
TIER_LABEL = {1: "Official source", 2: "Major newsroom", 3: "Aggregator"}
TIER_WEIGHT = {1: 1.4, 2: 1.0, 3: 0.7}
DEFAULT_TIER = 2
UNLISTED_TIER = 3          # a source that is not a configured feed (a per-stock headline feed, say)

# First match wins, so the narrower kinds come first.
KINDS: list[tuple[str, re.Pattern]] = [(name, re.compile(rx, re.I)) for name, rx in [
    ("Earnings", r"\b(earnings|quarterly (results|profit|loss)|q[1-4] (results|profit|revenue)|beats? (estimates|expectations)|miss(es|ed)? (estimates|expectations)"
                 r"|guidance|full-year outlook|raises (its )?(outlook|forecast)|cuts (its )?(outlook|forecast)|profit warning|same-store sales)\b"),
    ("Deal", r"\b(acquir\w+|acquisition|merger|merge[sd]?|takeover|buyout|(deal|bid|offer|talks|set|plans?) to buy|agrees to (buy|sell)|stake in|spin[- ]?off|ipo|goes public|listing)\b"),
    ("Analyst call", r"\b(upgrade[sd]?|downgrade[sd]?|price target|initiates? coverage|overweight|underweight|outperform|underperform)\b"),
    ("Central bank", r"\b(fed|fomc|federal reserve|powell|ecb|lagarde|bank of (england|japan|canada)|boj|rate (cut|hike|decision|path)|interest rates?|monetary policy|central bank)\b"),
    ("Economic data", r"\b(cpi|pce|ppi|inflation (rate|report|data)|payrolls?|jobs report|jobless claims|unemployment rate|gdp|retail sales|consumer (sentiment|confidence)"
                      r"|housing starts|ism|pmi|durable goods|trade (deficit|balance))\b"),
    ("Legal", r"\b(lawsuit|sues?|sued|settle[sd]?|settlement|antitrust|probe|investigat\w+|indict\w+|fraud|fine[sd]?|subpoena|court|ruling|verdict|class action)\b"),
    ("Policy", r"\b(tariffs?|sanctions?|export (controls?|curbs?|ban)|regulat\w+|executive order|congress|senate|white house|treasury (secretary|department)|sec (chair|rule)|bill|shutdown|budget|tax(es)?)\b"),
    ("Conflict", r"\b(war|missiles?|air ?strikes?|strikes? on|invasion|invade[sd]?|troops|ceasefire|military|attack(s|ed)?|drone|hostages?|nuclear|coup"
                 r"|blasts?|explosions?|bomb(s|ing|ed)?|shooting|gunm[ae]n|killed|militants?|rebels?|shelling|hit (a )?mines?|sea mines?|warships?)\b"),
    ("Disaster", r"\b(earthquake|hurricane|typhoon|cyclone|wildfires?|floods?|flooding|tsunami|eruption|outbreak|pandemic)\b"),
    ("Energy", r"\b(opec|crude|oil prices?|natural gas|lng|pipeline|refiner\w+|barrels?|oil tankers?)\b"),
    ("Politics", r"\b(elections?|vote[sd]?|voters?|ballot|president|prime minister|parliament|government|coalition|cabinet|minister|protests?|protesters"
                 r"|summit|g20|g7|nato|diploma\w+|talks|referendum|republicans?|democrats?|house seats?|campaign|zelenskyy?|putin|xi jinping)\b"),
    ("Markets", r"\b(stocks|wall street|s&p 500|nasdaq|dow|futures|treasur(y|ies)|yields?|bonds?|dollar|bitcoin|crypto|rally|sell-?off|record high)\b"),
]]


def feed_tiers(cfg: dict) -> dict[str, int]:
    return {f["name"]: int(f.get("tier", DEFAULT_TIER)) for f in cfg.get("news", {}).get("feeds", [])}


def feeds_signature(cfg: dict) -> str:
    """Changes when feeds are added or removed, which shifts how many headlines a normal hour holds."""
    return hashlib.sha1(",".join(sorted(f["name"] for f in cfg.get("news", {}).get("feeds", []))).encode()).hexdigest()[:12]


def best_tier(outlets, tiers: dict[str, int]) -> int:
    return min((tiers.get(o, UNLISTED_TIER) for o in outlets), default=UNLISTED_TIER)


def outlet_weight(outlets, tiers: dict[str, int]) -> float:
    """How many outlets a story counts as: an aggregator repeating a story is worth half a newsroom."""
    return sum(0.5 if tiers.get(o, UNLISTED_TIER) >= 3 else 1.0 for o in set(outlets))


def classify(*texts: str) -> str | None:
    """The kind of the first headline that has one; headlines come most representative first."""
    for text in texts:
        for name, rx in KINDS:
            if text and rx.search(text):
                return name
    return None


# --- price samples --------------------------------------------------------------------------------
def record_trail(store, quotes: dict, now: float, step: float = 300, keep: float = 2 * DAY) -> None:
    """Leave one price sample per symbol every `step` seconds while its price is changing."""
    trail: dict = store.get("trail", {})
    changed = False
    for sym, q in quotes.items():
        price = (q or {}).get("price")
        if price is None or q.get("stale") or q.get("delayed") or q.get("proxy"):
            continue
        row = trail.setdefault(sym, [])
        if row and (now - row[-1][0] < step or row[-1][1] == price):
            continue
        row.append([round(now), price])
        changed = True
    for sym in list(trail):
        kept = [p for p in trail[sym] if now - p[0] <= keep]
        if len(kept) != len(trail[sym]):
            changed = True
        if kept and sym in quotes:
            trail[sym] = kept
        else:
            del trail[sym]
            changed = True
    if changed:
        store.put("trail", trail)


def lead_lag(card: dict, trail: dict, quotes: dict, now: float, min_move: float = 1.5, share: float = 0.6,
             near: float = 1800, max_age: float = 20 * 3600) -> dict | None:
    """Did the stock move before or after the first headline?

    Needs a story about one stock, first seen today, a day's move of at least `min_move` percent, and a
    price sample from the `near` seconds before the first headline. Without all of those the honest
    answer is "cannot tell", which is None.
    """
    tickers = card.get("tickers") or []
    if not tickers or now - card.get("first", 0) > max_age:
        return None
    sym = tickers[0]
    q = quotes.get(sym) or {}
    prev, price = q.get("prev_close"), q.get("price")
    if not prev or price is None or q.get("stale"):
        return None
    before_first = [p for p in trail.get(sym, []) if p[0] <= card["first"]]
    if not before_first or card["first"] - before_first[-1][0] > near:
        return None
    at_headline = before_first[-1][1]
    total = (price / prev - 1) * 100
    if abs(total) < min_move or not at_headline:
        return None
    before = (at_headline / prev - 1) * 100
    after = (price / at_headline - 1) * 100
    same = lambda part: part * total > 0 and abs(part) >= share * abs(total)  # noqa: E731
    verdict = "price" if same(before) else "news" if same(after) else "mixed"
    return {"symbol": sym, "verdict": verdict, "before_pct": round(before, 2), "after_pct": round(after, 2), "total_pct": round(total, 2)}


def annotate(card: dict, tiers: dict[str, int], trail: dict, quotes: dict, now: float) -> dict:
    """The fields this module adds to a story card."""
    tier = best_tier(card.get("outlets", []), tiers)
    kind = classify(card.get("title") or "")
    if kind is None:    # the headline does not say: go by what most of the other headlines say, not by any one of them
        votes = Counter(k for k in (classify(a.get("title") or "") for a in card.get("articles", [])) if k)
        best = votes.most_common(1)
        kind = best[0][0] if best and best[0][1] * 2 >= len(card.get("articles", [])) else None
    return {"tier": tier, "tier_label": TIER_LABEL[tier], "kind": kind,
            "lead": lead_lag(card, trail, quotes, now)}
