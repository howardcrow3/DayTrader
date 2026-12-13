"""Signals: the few things across every panel that are unusual right now, in one ranked list.

Nothing here fetches anything. Each rule reads what the refresh loops already stored and
answers one question: is this out of the ordinary? A rule that lacks its data says nothing.

  converge  one stock showing up in two or more separate streams (news, an 8-K, insider or
            congress trades, earnings due, a large move)
  topic     a news topic running well above its usual volume
  gauge     a market gauge at an extreme (fear and greed, the yield curve, stress, positioning,
            the investor survey, breadth)
  odds      a prediction market whose leading outcome moved sharply in a day
  world     a country suddenly in the headlines, or a severe event on the map

Each signal: {id, kind, tone, title, detail, score, symbol?, story_id?, url?, streams?}.
"""
from __future__ import annotations

import datetime as dt
import logging
import time
from collections import Counter

from . import geo
from .stories import COMPANIES, TICKER_FEEDS, entities

log = logging.getLogger("dashboard.signals")
DAY = 86400
FEEDS_SETTLE = 3 * DAY     # after the feed list changes, how long before "more headlines than usual" means anything
JOIN = {1: "{0}", 2: "{0} and {1}", 3: "{0}, {1} and {2}"}


def _join(words: list[str]) -> str:
    return JOIN[len(words)].format(*words) if len(words) in JOIN else ", ".join(words[:-1]) + " and " + words[-1]


def _list(words: list[str], most: int = 4) -> str:
    words = words[:most] + ([f"{len(words) - most} more"] if len(words) > most else [])
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def _sig(kind: str, key: str, tone: str, title: str, detail: str, score: float, **extra) -> dict:
    return {"id": f"{kind}:{key}", "kind": kind, "tone": tone, "title": title, "detail": detail,
            "score": int(max(0, min(100, round(score)))), **{k: v for k, v in extra.items() if v is not None}}


# --- one stock, several streams ----------------------------------------------------------------
def converge(stories: list[dict], filings: list[dict], flags: dict, earnings: list[dict], quotes: dict,
             now: float, move_pct: float = 3.0, today: dt.date | None = None) -> list[dict]:
    today = today or dt.datetime.fromtimestamp(now, dt.timezone.utc).date()
    seen: dict[str, dict[str, str]] = {}      # symbol -> stream -> a few words about it
    story_of: dict[str, dict] = {}

    def add(sym: str, stream: str, words: str) -> None:
        seen.setdefault(sym, {}).setdefault(stream, words)

    for card in stories:
        outlets = [o for o in card.get("outlets", []) if o not in TICKER_FEEDS]   # a per-stock feed is not an outlet
        if now - card.get("last", 0) > DAY or len(outlets) < 2:
            continue
        # Only the stock the story is about. Seen live: a story on Nvidia's chip supply named Micron in
        # passing, and with Micron up 6.6% it was reported as "MU: 2 outlets on one story".
        tickers = card.get("tickers", [])
        in_title = {e[1:] for e in entities(card.get("title") or "", "", [], COMPANIES) if e.startswith("$")}
        for sym in tickers:
            if sym != tickers[0] and sym not in in_title:
                continue
            add(sym, "news", f"{len(outlets)} outlets on one story")
            story_of.setdefault(sym, card)
    for f in filings:
        if not f.get("symbol"):
            continue
        try:
            filed = dt.datetime.fromisoformat(f["filed"]).timestamp()
        except (KeyError, ValueError):
            continue
        if now - filed <= 3 * DAY:
            add(f["symbol"], "filing", "a flagged 8-K" if f.get("high") else "an 8-K filing")
    for sym, flag in flags.items():
        add(sym, flag["kind"], flag["label"].lower())
    for e in earnings:
        try:
            days = (dt.date.fromisoformat(e["date"]) - today).days
        except (KeyError, ValueError):
            continue
        if 0 <= days <= 2:
            add(e["symbol"], "earnings", "earnings today" if days == 0 else "earnings tomorrow" if days == 1 else "earnings in two days")
    for sym in list(seen):
        q = quotes.get(sym)
        if q and not q.get("stale") and abs(q.get("change_pct") or 0) >= move_pct:
            add(sym, "move", f"{q['change_pct']:+.1f}% today")

    out = []
    for sym, streams in seen.items():
        if len(streams) < 2:
            continue
        q = quotes.get(sym) or {}
        chg = q.get("change_pct") if not q.get("stale") else None
        card = story_of.get(sym)
        order = [k for k in ("news", "filing", "insider", "congress", "earnings", "move") if k in streams]
        score = 30 + 18 * len(streams) + min(16, abs(chg or 0) * 2) + (8 if "insider" in streams else 0)
        out.append(_sig("converge", sym, "up" if (chg or 0) > 0 else "down" if (chg or 0) < 0 else "flat",
                        f"{sym}: {_join([streams[k] for k in order])}", card["title"] if card else "",
                        score, symbol=sym, story_id=card["id"] if card else None, streams=order))
    return out


# --- news topics ---------------------------------------------------------------------------------
def topic_surges(items: list[dict], now: float, hours: int = 6, min_count: int = 5, min_ratio: float = 2.0) -> list[dict]:
    """A topic counts as surging when the last `hours` hold at least `min_ratio` times what the same span usually does."""
    cut = now - hours * 3600
    older = [i["published"] for i in items if i["published"] < cut]
    if not older or cut - min(older) < DAY:
        return []                                   # under a day of history: no idea what usual is
    recent, before, sample, oldest = Counter(), Counter(), {}, {}
    for i in sorted(items, key=lambda i: -i["published"]):
        if i["published"] > now + 3600:
            continue
        for t in i.get("topics") or []:
            oldest[t] = i["published"]              # newest first, so the last one written is the oldest
            if i["published"] >= cut:
                recent[t] += 1
                sample.setdefault(t, i)
            else:
                before[t] += 1
    out = []
    for topic, n in recent.items():
        if cut - oldest[topic] < DAY:
            continue                                # a topic first seen today has no usual pace either
        usual = before[topic] / ((cut - oldest[topic]) / (hours * 3600))   # over the time this topic has been seen at all
        if n < min_count or n < min_ratio * max(usual, 0.5):
            continue
        ratio = n / max(usual, 0.5)
        first = sample[topic]
        out.append(_sig("topic", topic, "warn", f"{topic}: {n} headlines in {hours} hours",
                        f"{'More than 10' if ratio > 10 else f'About {ratio:.1f}'} times the usual pace. Latest: {first['title']}", 35 + 9 * ratio,
                        url=first.get("link")))
    return out


def price_first(stories: list[dict], now: float, min_before: float = 2.0, keep: int = 3) -> list[dict]:
    """A stock that had already made most of its move when the first headline appeared."""
    out = []
    for card in stories:
        lead = card.get("lead") or {}
        if lead.get("verdict") != "price" or abs(lead.get("before_pct") or 0) < min_before or now - card.get("first", 0) > DAY:
            continue
        b = lead["before_pct"]
        out.append(_sig("lead", lead["symbol"], "up" if b > 0 else "down", f"{lead['symbol']} moved {b:+.1f}% before the first headline",
                        f"{card['title']} The stock is {lead['total_pct']:+.1f}% on the day; {lead['after_pct']:+.1f}% of that came after the news.",
                        48 + min(24, abs(b) * 3), symbol=lead["symbol"], story_id=card["id"]))
    out.sort(key=lambda s: -s["score"])
    return out[:keep]


# --- market gauges at an extreme -------------------------------------------------------------------
def gauges(data: dict) -> list[dict]:
    """`data` maps a job name to what it stored (fear_greed, curve, stress, cot, aaii, breadth)."""
    out = []
    fg = data.get("fear_greed")
    if fg and fg.get("score") is not None:
        s = fg["score"]
        if s <= 25 or s >= 75:
            out.append(_sig("gauge", "fear_greed", "down" if s <= 25 else "up", f"Fear and greed at {s}: {fg.get('label', '').lower()}",
                            "The composite runs from 0 (extreme fear) to 100 (extreme greed); 50 is neutral.", 50 + abs(s - 50)))
        hist = [h[1] for h in fg.get("history") or []]
        if len(hist) >= 6 and abs(hist[-1] - hist[-6]) >= 15:
            d = hist[-1] - hist[-6]
            out.append(_sig("gauge", "fear_greed_swing", "up" if d > 0 else "down", f"Sentiment swung {abs(d)} points toward {'greed' if d > 0 else 'fear'} in a week",
                            f"The composite went from {hist[-6]} to {hist[-1]} over five readings.", 45 + abs(d)))
    sp = (data.get("curve") or {}).get("spread_10y_2y")
    if sp and sp.get("latest") is not None:
        series = [v for _, v in sp.get("series") or [] if v is not None]
        if sp["latest"] < 0:
            out.append(_sig("gauge", "curve", "warn", f"Yield curve inverted: 10-year minus 2-year at {sp['latest']:+.2f}",
                            f"Inverted for {sp.get('inverted_days', 0)} sessions running.", 62))
        elif len(series) > 30 and min(series[-30:-1]) < 0:
            out.append(_sig("gauge", "curve_un", "warn", f"Yield curve just turned positive ({sp['latest']:+.2f})",
                            "It was inverted within the last 30 sessions.", 66))
    # One line per family. Seen live: three stress gauges and three futures positions each took a row
    # of their own and pushed everything else down the list.
    hot = [c for c in (data.get("stress") or {}).get("cards", []) if c.get("level") in ("elevated", "high")]
    if hot:
        hot.sort(key=lambda c: (c["level"] != "high", -(c.get("percentile") or 0)))
        level = hot[0]["level"]
        names = [c["label"] for c in hot]
        title = f"{names[0]} is {level}" if len(hot) == 1 else f"{len(hot)} stress gauges are {'high' if level == 'high' else 'elevated'}: {_list(names)}"
        detail = "; ".join(f"{c['label']} above {c.get('percentile')}% of its history" for c in hot[:4])
        out.append(_sig("gauge", "stress", "down", title, detail + ".", (78 if level == "high" else 60) + min(8, 2 * (len(hot) - 1))))
    for side in ("long", "short"):
        rows = [r for r in (data.get("cot") or {}).get("rows", [])
                if r.get("percentile") is not None and (r["percentile"] >= 95 if side == "long" else r["percentile"] <= 5)]
        if rows:
            out.append(_sig("gauge", f"cot:{side}", "warn", f"Speculators near a three-year extreme {side} in {_list([r['label'] for r in rows])}",
                            "Net futures positions compared with every week of the last three years.", 56 + min(8, 2 * len(rows))))
    aaii = data.get("aaii")
    if aaii and abs(aaii.get("spread") or 0) >= 20:
        s = aaii["spread"]
        out.append(_sig("gauge", "aaii", "up" if s > 0 else "down", f"Individual investors lopsidedly {'bullish' if s > 0 else 'bearish'}",
                        f"Bulls minus bears at {s:+.1f} points in the latest AAII survey, a reading often treated as contrary.", 50 + min(30, abs(s) / 2)))
    m = (data.get("breadth") or {}).get("market")
    if m and m["latest"].get("above50") is not None:
        a = m["latest"]["above50"]
        if a <= 20 or a >= 85:
            out.append(_sig("gauge", "breadth", "down" if a <= 20 else "up", f"{a:.0f}% of stocks are above their 50-day average",
                            "Very few stocks are in an uptrend." if a <= 20 else "Nearly the whole market is in an uptrend at once.", 60))
    return out


# --- prediction markets --------------------------------------------------------------------------
def odds_moves(predictions: list[dict], min_move: float = 0.10, min_volume: float = 250_000, keep: int = 3) -> list[dict]:
    """Seen live: settled markets (0% or 100%) and thinly traded novelty bets swamped the list, so both are
    left out, an odds move never outranks a market gauge at an extreme, and only the busiest few are kept."""
    out = []
    for p in sorted(predictions, key=lambda p: -(p.get("volume_24h") or 0)):
        lead = p.get("lead") or {}
        chg, yes = lead.get("chg_1d"), lead.get("yes")
        if chg is None or abs(chg) < min_move or (p.get("volume_24h") or 0) < min_volume:
            continue
        if yes is None or not 0.05 <= yes <= 0.95:
            continue                                # decided, or as good as: no longer news
        out.append(_sig("odds", str(p["id"]), "up" if chg > 0 else "down", f"Odds moved {abs(chg) * 100:.0f} points: {p['title']}",
                        f"\"{lead.get('question')}\" is now {lead.get('yes', 0) * 100:.0f}% on {p.get('source', 'the market')}.",
                        min(65, 35 + abs(chg) * 100), url=p.get("url")))
    return out[:keep]


# --- the world -------------------------------------------------------------------------------------
def world_signals(events: list[dict], countries: list[dict], now: float) -> list[dict]:
    out = []
    for c in countries:
        if c["count"] >= 4 and (c["ratio"] or 0) >= 3:
            first = c["headlines"][0] if c["headlines"] else {}
            out.append(_sig("world", f"news:{c['id']}", "warn", f"{c['name']} is in {c['count']} headlines today, {c['ratio']:.0f} times its usual",
                            first.get("title", ""), 40 + 5 * min(8, c["ratio"]), url=first.get("link")))
    severe = sorted((e for e in events if e.get("severity") == 3 and now - e["time"] <= DAY and e.get("layer") != "military"), key=lambda e: -e["time"])
    for e in severe[:3]:
        out.append(_sig("world", e["id"], "down", e["title"], e.get("detail") or e.get("source", ""), 55, url=e.get("url")))
    return out


def supply_signals(shipping: dict | None, energy: dict | None) -> list[dict]:
    """Fewer ships through a chokepoint than usual, or an energy price that has moved a lot in a week."""
    out = []
    for r in (shipping or {}).get("rows", []):
        c = r.get("change_pct")
        if c is not None and c <= -25 and (r.get("usual") or 0) >= 10:
            out.append(_sig("supply", f"ship:{r['name']}", "down", f"{r['name']}: ship traffic is {abs(c):.0f}% below usual",
                            f"{r['ships_7d']:g} ships a day over the last week against {r['usual']:g} in the four weeks before (IMF PortWatch, to {r['as_of']}).",
                            52 + min(26, abs(c) / 2)))
    for r in (energy or {}).get("rows", []):
        c = r.get("chg_1w")
        if c is not None and abs(c) >= 8:
            out.append(_sig("supply", f"energy:{r['id']}", "up" if c > 0 else "down", f"{r['label']} is {c:+.0f}% in a week",
                            f"Now {r['price']:g} {r['unit'].split(',')[0]} as of {r['date']}.", 50 + min(24, abs(c))))
    return out


def feeds_settling(store, now: float) -> bool:
    """True for a few days after the feed list changes: headline counts are not comparable with the days before."""
    marker = store.get("news_feeds") or {}
    changed = None if marker.get("new_install") else marker.get("at")   # a new install has no usual pace to upset
    return bool(changed and now - changed < FEEDS_SETTLE)


# --- everything together ---------------------------------------------------------------------------
def build(store, intel_data, now: float | None = None, limit: int = 24) -> list[dict]:
    """`intel_data(name)` returns what an intel job stored. Rules that fail are skipped, never fatal."""
    now = now or time.time()
    news = store.list_news(limit=5000)
    world = intel_data("world") or {}
    settling = feeds_settling(store, now)
    rules = [
        lambda: converge(store.get("stories", []), intel_data("filings") or [], store.get("insider_flags", {}),
                         intel_data("earnings") or [], store.get("quotes", {}), now),
        lambda: [] if settling else topic_surges(news, now),
        lambda: price_first(store.get("stories", []), now),
        lambda: gauges({k: intel_data(k) for k in ("fear_greed", "curve", "stress", "cot", "aaii", "breadth")}),
        lambda: odds_moves(intel_data("predictions") or []),
        lambda: world_signals(world.get("events", []), [] if settling else geo.news_heat(news, now), now),
        lambda: supply_signals(intel_data("shipping"), intel_data("energy")),
    ]
    out: list[dict] = []
    for rule in rules:
        try:
            out += rule()
        except Exception:  # noqa: BLE001 - one odd record must not blank the whole list
            log.exception("a signal rule failed")
    out.sort(key=lambda s: (-s["score"], s["id"]))
    return out[:limit]
