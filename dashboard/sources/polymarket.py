"""Polymarket whales: the most profitable wallets, and markets several of them buy at once.

Uses Polymarket's public Data API v2 (no key). The leaderboard gives the top
wallets by profit; each wallet's recent BUY trades are polled, and a market where
several top wallets buy within a short window becomes an alert.
"""
from __future__ import annotations

import asyncio
import math
import re
from collections import defaultdict

import httpx

BASE = "https://data-api.polymarket.com/v2"
SITE = "https://polymarket.com"


def _f(row: dict, *names, default=None):
    """First present field; v2 is snake_case, older responses were camelCase."""
    for n in names:
        if row.get(n) not in (None, ""):
            return row[n]
    return default


def _rows(payload) -> list[dict]:
    if isinstance(payload, list):
        return payload
    data = (payload or {}).get("data")
    return data if isinstance(data, list) else []


def parse_leaderboard(payload) -> list[dict]:
    out = []
    for r in _rows(payload):
        wallet = _f(r, "user_id", "proxyWallet", "proxy_wallet")
        if not wallet:
            continue
        out.append({"wallet": wallet.lower(), "name": _f(r, "user_name", "userName", default="") or "",
                    "rank": int(_f(r, "rank", default=0) or 0), "pnl": float(_f(r, "pnl", default=0) or 0)})
    return out


def parse_trades(payload) -> list[dict]:
    out = []
    for r in _rows(payload):
        size, price = float(_f(r, "size", default=0) or 0), float(_f(r, "price", default=0) or 0)
        out.append({
            "wallet": (_f(r, "proxy_wallet", "proxyWallet", default="") or "").lower(),
            "name": _f(r, "name", "pseudonym", default="") or "",
            "side": (_f(r, "side", default="") or "").upper(),
            "market": _f(r, "condition_id", "conditionId", default=""),
            "title": _f(r, "title", default="") or "",
            "slug": _f(r, "slug", default="") or "",
            "event_slug": _f(r, "event_slug", "eventSlug", default="") or "",
            "outcome": _f(r, "outcome", default="") or "",
            "size": size, "price": price, "cash": size * price,
            "ts": int(_f(r, "timestamp", default=0) or 0),
            "tx": _f(r, "transaction_hash", "transactionHash", default="") or "",
        })
    return out


# A trade carries a title and a slug but no category, so sports, esports and entertainment bets are told by their
# words. This is a markets and economy dashboard: a top wallet buying "Lakers vs. Celtics" is not news here.
_LEAGUES = (r"nba|wnba|nfl|nhl|mlb|mls|ncaa\w*|cbb|cfb|cwbb|epl|ucl|uel|laliga|la-liga|serie-a|bundesliga|ligue-1|fifa|uefa|atp|wta|pga|liv|ufc|mma|"
            r"boxing|f1|nascar|indycar|motogp|cricket|ipl|rugby|afl|nrl|khl|kbo|npb|euroleague|copa|lol|lck|lpl|lec|cs2|csgo|dota2?|valorant|"
            r"vct|esports?|league-of-legends|counter-strike|overwatch|rocket-league|chess|darts|snooker|tennis|golf|soccer|football|"
            r"baseball|basketball|hockey|olympics?")
SPORT_SLUG = re.compile(rf"(^|-)({_LEAGUES})(-|$)", re.I)
SPORT_TITLE = re.compile(
    r"\b(nba|wnba|nfl|nhl|mlb|mls|ncaa|epl|ufc|atp|wta|pga|fifa|uefa|f1|nascar|premier league|champions league|europa league|la liga|serie a|"
    r"bundesliga|ligue 1|super bowl|world series|stanley cup|world cup|grand slam|wimbledon|us open|french open|australian open|"
    r"grand prix|formula 1|playoffs?|championship|heisman|mvp|ballon d'or|touchdowns?|rushing yards|passing yards|rebounds|assists|"
    r"home runs?|strikeouts?|knockout|moneyline|point spread|esports?|league of legends|counter-strike|dota|valorant|"
    r"map \d|game \d|set \d|first half|1st half|both teams to score|olympics?|medals?)\b"
    r"|^spread:|\bo/u\b|\bover/under\b|\([-+]\d+(\.5)?\)| (vs\.?|v\.|@) .*\b(win|winner|match|game|fight|bout|draw)\b|\bbeat the\b", re.I)
# Seen live: 289 of the 300 busiest whale markets were games, nearly all from leagues no word list would name
# (itf, jap, fl1, ja2, ecu1, cze1...). Every game's slug has one shape: league-side-side-date, then the bet.
GAME_SLUG = re.compile(r"^[a-z0-9]{2,6}-[a-z0-9]+-[a-z0-9]+-\d{4}-\d{2}-\d{2}(-|$)")
GAME_TITLE = re.compile(r"\bwin on \d{4}-\d{2}-\d{2}\b|\bexact score\b|\bhalf-?time\b|\bend in a draw\b|^[MW]\d{2,3} [^:]{2,40}:| vs\.? "
                        r"|\b(pgl|iem|esl|blast|major) [\w ]{0,30}(20\d\d|winner)\b|\bto advance\b|\b(1st|2nd|first|second) (set|map|half|quarter|inning)\b", re.I)
POLITICS = re.compile(r"\b(election|president\w*|nominee|primary|debate|senate|governor|mayor|parliament|poll)\b", re.I)   # "Trump vs. Harris" stays
WEATHER = re.compile(r"\b(highest|lowest) temperature\b|\btemperature in\b|\b(rain|snow)fall\b|\binches of (rain|snow)\b|\bhottest\b|\bcoldest\b", re.I)
MORE_SHOWS = re.compile(r"\b(netflix|disney\+|hbo|avengers|marvel|star wars|movie|film|tv show|show this week|season \d+|episode|trailer|die in|tweets?|mention\w*)\b"
                        r"|\bsay [\"'“]", re.I)
VERSUS = re.compile(r"^[\w .'&-]{2,40} (vs\.?|v\.) [\w .'&-]{2,40}$", re.I)        # a bare "Team vs. Team" title
SHOW_TITLE = re.compile(r"\b(oscars?|academy awards?|grammys?|emmys?|golden globes?|box office|opening weekend|rotten tomatoes|billboard|"
                        r"album|spotify|eurovision|bachelor(ette)?|survivor|big brother|love island|netflix top|youtube views|mrbeast|"
                        r"taylor swift|kardashian|time person of the year|game awards?|gta ?(vi|6))\b", re.I)

# Leftovers read from the live store after the rules above ran.
LEFTOVERS = re.compile(r"\b(liga mx|apertura|clausura|sports personality|steam awards?|game of the year|goty|domestic gross|opening gross|"
                       r"santa|word of the year|handshake|shake hands|earthquakes? of|magnitude \d)\b", re.I)


def off_topic(t: dict) -> bool:
    """True for a sports, esports or entertainment market."""
    title = t.get("title") or ""
    slug = f"{t.get('event_slug') or ''} {t.get('slug') or ''}"
    slugs = slug.split()
    if any(GAME_SLUG.match(s) or SPORT_SLUG.search(s) for s in slugs) or SPORT_TITLE.search(title) or VERSUS.match(title.strip()):
        return True
    if GAME_TITLE.search(title) and not POLITICS.search(title):
        return True
    return bool(WEATHER.search(title) or SHOW_TITLE.search(title) or MORE_SHOWS.search(title) or LEFTOVERS.search(title) or any("temperature" in s for s in slugs))


def market_url(t: dict) -> str:
    if t.get("event_slug"):
        return f"{SITE}/event/{t['event_slug']}"
    return f"{SITE}/market/{t['slug']}" if t.get("slug") else SITE


def profile_url(wallet: str) -> str:
    return f"{SITE}/profile/{wallet}"


def convergence(trades: list[dict], wallets: dict[str, dict], window_min: int = 15, min_wallets: int = 3,
                min_cash: float = 1000) -> list[dict]:
    """Markets (and outcome) where min_wallets distinct top wallets bought within window_min minutes."""
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for t in trades:
        if t["side"] == "BUY" and t["cash"] >= min_cash and t["wallet"] in wallets and t["market"]:
            groups[(t["market"], t["outcome"])].append(t)
    alerts = []
    window = window_min * 60
    for (market, outcome), rows in groups.items():
        rows.sort(key=lambda t: t["ts"])
        best: list[dict] = []
        lo = 0
        for hi in range(len(rows)):  # widest set of distinct wallets inside any window
            while rows[hi]["ts"] - rows[lo]["ts"] > window:
                lo += 1
            span = rows[lo:hi + 1]
            if len({t["wallet"] for t in span}) > len({t["wallet"] for t in best}):
                best = span
        n = len({t["wallet"] for t in best})
        if n < min_wallets:
            continue
        per_wallet: dict[str, dict] = {}
        for t in best:
            w = per_wallet.setdefault(t["wallet"], {"wallet": t["wallet"], "cash": 0.0, "shares": 0.0, "first": t["ts"],
                                                    "name": wallets[t["wallet"]].get("name") or t["name"] or t["wallet"][:10],
                                                    "rank": wallets[t["wallet"]].get("rank"), "url": profile_url(t["wallet"])})
            w["cash"] += t["cash"]
            w["shares"] += t["size"]
        cash = sum(w["cash"] for w in per_wallet.values())
        shares = sum(w["shares"] for w in per_wallet.values())
        top10 = sum(1 for w in per_wallet.values() if (w["rank"] or 99) <= 10)
        reasons = [(f"{n} top wallets bought within {window_min} minutes", min(70, 35 + 10 * n)),
                   (f"${cash:,.0f} put in together", min(20, 8 * math.log10(max(cash, 1) / 1000)) if cash > 1000 else 0),
                   (f"{top10} of them are in the top 10", 10 if top10 else 0)]
        first = best[0]
        alerts.append({
            "id": f"pm-{market[:16]}-{first['ts']}",
            "kind": "whale", "symbol": "", "company": first["title"], "outcome": outcome,
            "who": f"{n} top wallets", "value": cash, "avg_price": cash / shares if shares else None,
            "trade_date": _date(first["ts"]), "filed": _date(best[-1]["ts"]), "ts": best[-1]["ts"],
            "url": market_url(first), "wallets": sorted(per_wallet.values(), key=lambda w: -w["cash"]),
            "cluster": [w["name"] for w in per_wallet.values()],
            "score": round(min(100, sum(p for _, p in reasons))),
            "reasons": [{"text": t, "points": round(p)} for t, p in reasons if p > 0],
        })
    return alerts


def _date(ts: int) -> str:
    import datetime as dt
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).date().isoformat()


async def fetch_leaderboard(client: httpx.AsyncClient, period: str = "month", count: int = 50) -> list[dict]:
    r = await client.get(f"{BASE}/leaderboard", params={"time_period": period, "sort_by": "PNL", "limit": count})
    r.raise_for_status()
    return parse_leaderboard(r.json())[:count]


async def fetch_wallet_buys(client: httpx.AsyncClient, wallet: str, since: int, limit: int = 100) -> list[dict]:
    r = await client.get(f"{BASE}/trades", params={"user": wallet, "side": "BUY", "start": since, "limit": limit,
                                                    "taker_only": "false"})
    r.raise_for_status()
    return parse_trades(r.json())


async def fetch_all_buys(client: httpx.AsyncClient, wallets: list[str], since: int, concurrency: int = 5):
    sem = asyncio.Semaphore(concurrency)
    errors: dict[str, str] = {}

    async def one(w: str):
        async with sem:
            try:
                return await fetch_wallet_buys(client, w, since)
            except Exception as e:  # noqa: BLE001
                errors[w] = str(e)[:150]
                return []

    results = await asyncio.gather(*(one(w) for w in wallets))
    return [t for rows in results for t in rows], errors
