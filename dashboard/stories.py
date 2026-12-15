"""Groups news articles into stories and summarizes each story.

Grouping runs locally with TF-IDF similarity plus shared names and tickers:
no service, no download. Summaries use Claude when an Anthropic credential is
available; otherwise a story shows its most representative headline.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import re
import time
from collections import Counter, defaultdict
from . import newsintel
from .sources.news import TICKER_RE

log = logging.getLogger("dashboard.stories")

STOP = set("""a an the and or but if of to in on at by for with from as is are was were be been being it its
this that these those than then so such into over under after before about against between through during
up down out off again more most less least very can could will would shall should may might must do does
did done has have had having not no nor only own same too just also new says say said say s t inc corp co
ltd plc company companies stock stocks shares share market markets report reports today week year years
amid what why how who when where which while us u.s""".split())
WORD = re.compile(r"[A-Za-z][A-Za-z0-9'&.-]*")
NAME = re.compile(r"\b([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})\b")
LEAD_WORDS = {"The", "A", "An", "Why", "How", "What", "Here", "This", "Stocks", "Stock", "Shares", "Markets",
              "Market", "Watch", "Live", "Breaking", "Update", "Exclusive", "Analysis", "Opinion"}

# A small built-in map so common company names count as their tickers.
# Extend it in config.toml under [stories.companies].
COMPANIES = {
    "nvidia": "NVDA", "apple": "AAPL", "microsoft": "MSFT", "amazon": "AMZN", "alphabet": "GOOGL",
    "google": "GOOGL", "meta": "META", "facebook": "META", "tesla": "TSLA", "broadcom": "AVGO",
    "oracle": "ORCL", "netflix": "NFLX", "amd": "AMD", "intel": "INTC", "micron": "MU", "qualcomm": "QCOM",
    "tsmc": "TSM", "taiwan semiconductor": "TSM", "palantir": "PLTR", "salesforce": "CRM", "adobe": "ADBE",
    "berkshire": "BRK-B", "jpmorgan": "JPM", "goldman": "GS", "morgan stanley": "MS", "bank of america": "BAC",
    "wells fargo": "WFC", "citigroup": "C", "exxon": "XOM", "chevron": "CVX", "walmart": "WMT", "costco": "COST",
    "target": "TGT", "home depot": "HD", "boeing": "BA", "lockheed": "LMT", "pfizer": "PFE", "eli lilly": "LLY",
    "lilly": "LLY", "novo nordisk": "NVO", "unitedhealth": "UNH", "johnson & johnson": "JNJ", "disney": "DIS",
    "nike": "NKE", "starbucks": "SBUX", "mcdonald's": "MCD", "coca-cola": "KO", "pepsico": "PEP",
    "visa": "V", "mastercard": "MA", "paypal": "PYPL", "coinbase": "COIN", "uber": "UBER", "lululemon": "LULU",
    "astrazeneca": "AZN", "novartis": "NVS", "sanofi": "SNY", "merck": "MRK", "abbvie": "ABBV", "moderna": "MRNA",
    "toyota": "TM", "sony": "SONY", "alibaba": "BABA", "asml": "ASML", "shell": "SHEL", "caterpillar": "CAT",
    "general motors": "GM", "ibm": "IBM", "cisco": "CSCO", "blackrock": "BLK", "american express": "AXP",
    "openai": None, "anthropic": None,
}

# Topics that many headlines name in different words.
ALIASES = {
    "federal reserve": "the fed", "fed": "the fed", "fomc": "the fed", "powell": "the fed",
    "opec": "opec", "opec+": "opec", "treasury yields": "yields", "jobless claims": "jobless claims",
    "nonfarm payrolls": "jobs report", "jobs report": "jobs report", "payrolls": "jobs report",
    "consumer price index": "cpi", "cpi": "cpi", "inflation": "inflation", "tariff": "tariffs", "tariffs": "tariffs",
    "bitcoin": "bitcoin", "crypto": "bitcoin",
}


def tokens(text: str) -> list[str]:
    out = []
    for w in WORD.findall(text.lower()):
        w = w.strip(".'-")
        if len(w) < 3 or w in STOP or w.isdigit():
            continue
        if w.endswith("s") and len(w) > 4 and not w.endswith("ss"):
            w = w[:-1]
        out.append(w)
    return out


def entities(title: str, summary: str, tickers: list[str], companies: dict) -> set[str]:
    """Names and tickers an article is about: used to keep unrelated stories apart."""
    ents = {f"${t}" for t in tickers}
    low = f" {title.lower()} {summary.lower()} "
    for name, tic in companies.items():
        if re.search(rf"\b{re.escape(name)}\b", low):
            ents.add(f"${tic}" if tic else f"#{name}")
    for name, key in ALIASES.items():
        if re.search(rf"(?<![a-z]){re.escape(name)}(?![a-z])", low):
            ents.add(f"#{key}")
    for m in NAME.findall(title):
        if m.split()[0] in LEAD_WORDS:
            m = " ".join(m.split()[1:])
        if m and m.lower() not in STOP and len(m) > 3 and m.lower() not in companies:   # a company already counts once, as its ticker
            ents.add(m.lower())
            last = m.lower().split()[-1]
            if m.count(" ") == 1 and len(last) > 3 and last not in STOP and last not in companies:
                ents.add(last)      # "Jensen Huang" in one headline is "Huang" in the next
    return ents


def _tfidf(docs: list[list[str]]) -> list[dict[str, float]]:
    df = Counter(t for d in docs for t in set(d))
    n = len(docs)
    vecs = []
    for d in docs:
        tf = Counter(d)
        v = {t: (1 + math.log(c)) * math.log((n + 1) / (df[t] + 0.5)) for t, c in tf.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        vecs.append({t: x / norm for t, x in v.items()})
    return vecs


def _cos(a: dict, b: dict) -> float:
    if len(a) > len(b):
        a, b = b, a
    return sum(x * b.get(t, 0.0) for t, x in a.items())


def _overlap(ents: set[str], story_ents, size: int = 1) -> float:
    """Bonus for shared tickers/topics (strong) and shared names (weaker), capped.

    Only what a good part of the story's articles share counts. Seen live with 28 feeds: a story that had
    grown to a dozen articles carried every name any of them used, so anything mentioning Trump and the
    Fed joined it, and a G20 story ended up holding chip curbs, Ukraine and a Vietnam trade deal.
    """
    need = max(1, math.ceil(size / 3))
    shared = {e for e in ents if story_ents.get(e, 0) >= need}
    strong = sum(1 for e in shared if e[0] in "$#")
    return min(0.15 * strong + 0.08 * (len(shared) - strong), 0.3)


MIN_WORDS = 0.05   # shared names alone never join articles whose words have next to nothing in common
ONE_LINK = 0.06    # one shared stock or name is not a story: "Amazon" in two headlines needs the words to agree as well
SAME_EVENT = 0.02  # a shared stock plus another shared name: nearly any common words will do
SEARCHED = 0.3
_SQUASH = re.compile(r"[^a-z0-9]+")


def drop_repeats(articles: list[dict]) -> list[dict]:
    """Per-stock searches return the headline an outlet already gave us, often twice. Keep one copy,
    the outlet's own when there is one."""
    kept: dict[str, dict] = {}
    for a in sorted(articles, key=lambda a: (a.get("source") in TICKER_FEEDS, a["published"])):
        kept.setdefault(_SQUASH.sub(" ", a["title"].lower()).strip(), a)
    return list(kept.values())


def group(articles: list[dict], companies: dict | None = None, threshold: float = 0.18,
          strong: float = 0.5, window_h: float = 48) -> list[dict]:
    """Single-pass clustering in time order.

    An article joins the best-matching existing story when word similarity plus
    a bonus for shared tickers, topics and names reaches `threshold`, and the
    words alone are not unrelated (similarity > 0.02), or when words alone reach
    `strong`. Returns stories, each {"id", "articles": [...], "entities": Counter}.
    """
    companies = {**COMPANIES, **(companies or {})}
    arts = sorted(drop_repeats(articles), key=lambda a: a["published"])
    docs = [tokens(f"{a['title']} {a['title']} {'' if a.get('source') in TICKER_FEEDS else a.get('summary', '')}") for a in arts]
    vecs = _tfidf(docs)
    stories: list[dict] = []
    # A per-stock search stamps its ticker on whatever it returns ("Morgan Stanley rates Ford a buy" under MS),
    # so for those only the headline's own words say what the article is about.
    all_ents = [entities(a["title"], "", [], companies) if a.get("source") in TICKER_FEEDS
                else entities(a["title"], a.get("summary", ""), a.get("tickers", []), companies) for a in arts]
    seen = Counter(e for ents in all_ents for e in ents)
    everywhere = {e for e, n in seen.items() if n > max(8, 0.04 * len(arts))}    # in the news all day: tells no two stories apart
    for a, v, found in zip(arts, vecs, all_ents):
        a["_entities"] = sorted(found)
        a["_headline"] = sorted(e[1:] for e in entities(a["title"], "", TICKER_RE.findall(a["title"]), companies) if e[0] == "$")
        ents = found - everywhere
        best, best_sim = None, 0.0
        searched = a.get("source") in TICKER_FEEDS
        for s in stories:
            if a["published"] - s["last"] > window_h * 3600:
                continue
            cos = _cos(v, s["centroid"])
            sim = cos + _overlap(ents, s["entities"], len(s["articles"]))
            need = max(1, math.ceil(len(s["articles"]) / 3))
            shared = [e for e in ents if s["entities"].get(e, 0) >= need]
            floor = ONE_LINK if len(shared) == 1 else SAME_EVENT if any(e[0] == "$" for e in shared) else MIN_WORDS
            if searched:    # a search result joins only a story it plainly repeats; a shared name proves nothing here
                ok = cos >= SEARCHED
            else:
                ok = cos >= strong or (sim >= threshold and cos > floor)
            if ok and sim > best_sim:
                best, best_sim = s, sim
        if best is None:
            best = {"id": a["id"], "articles": [], "centroid": {}, "entities": Counter(), "last": a["published"]}
            stories.append(best)
        best["articles"].append(a)
        best["last"] = max(best["last"], a["published"])
        best["entities"].update(ents)
        n = len(best["articles"])
        c = best["centroid"]
        for t in set(c) | set(v):
            c[t] = c.get(t, 0.0) * (n - 1) / n + v.get(t, 0.0) / n
    return stories


def representative(story: dict) -> dict:
    """The article whose words best match the rest of the story."""
    arts = story["articles"]
    if len(arts) <= 2:
        return arts[0]
    vecs = _tfidf([tokens(a["title"]) for a in arts])
    scores = [sum(_cos(v, w) for w in vecs) for v in vecs]
    return arts[max(range(len(arts)), key=scores.__getitem__)]


WORLD_WEIGHT = 0.5


def score(story: dict, now: float, boost_tickers: set[str], half_life_h: float = 6.0, tiers: dict | None = None) -> float:
    own = [a for a in story["articles"] if a["source"] not in TICKER_FEEDS]     # search results are not outlets
    names = {a["source"] for a in own}
    outlets = len(names) or 0.5
    age_h = max(0.0, (now - story["last"]) / 3600)
    weight = 1.0
    if tiers is not None:   # an official release outranks the same story from an aggregator
        outlets = newsintel.outlet_weight(names, tiers) or 0.5
        weight = newsintel.TIER_WEIGHT[newsintel.best_tier(names, tiers)]
    s = (outlets + 0.25 * (len(own) or 1)) * 0.5 ** (age_h / half_life_h) * weight
    arts = story["articles"]
    if tiers is not None and sum(WORLD in (a.get("topics") or []) for a in arts) * 2 > len(arts) and not any(a.get("tickers") for a in arts):
        s *= WORLD_WEIGHT   # world news with no stock in it sits below market news in the main list; the World chip shows it all
    if boost_tickers & set(story_tickers(story)):
        s *= 1.5
    return s


TICKER_NEWS = "Yahoo Finance (by ticker)"  # per-stock headline feed; every item is stamped with that stock's ticker
GOOGLE_NEWS = "Google News (by ticker)"
FINNHUB_NEWS = "Finnhub (by ticker)"
TICKER_FEEDS = {TICKER_NEWS, GOOGLE_NEWS, FINNHUB_NEWS}   # none of these is an outlet, and none proves a story is about the stock
WORLD = "World"


ROUNDUP = re.compile(r"biggest (?:stock )?mov|stocks making|stock movers|movers:|stocks to watch|& more|and more\b|premarket|midday", re.I)


def _is_roundup(article: dict, named: list[str]) -> bool:
    """A headline listing several companies ("Stocks making the biggest moves: A, B, C & more")."""
    return len(named) >= 3 or bool(ROUNDUP.search(article.get("title") or ""))


def story_tickers(story: dict, limit: int = 6) -> list[str]:
    """Tickers a story is about, most mentioned first.

    Two kinds of article name a stock without the story being about it, so on their own they do not count:
    a headline from a stock's own feed, which is stamped with that ticker whatever it says, and a roundup
    of the day's movers. Seen live: CNBC's "Stocks making the biggest moves Friday: Broadcom, United
    Airlines, CoreWeave, Principal Financial & more" was grouped with two articles about Principal
    Financial and pinned AVGO on that story. A ticker from such an article counts only when another,
    ordinary article in the story names it too, or when the story has no ordinary articles at all.
    """
    strong, weak, passing, ordinary = Counter(), Counter(), Counter(), 0
    for a in story["articles"]:
        # in the order the article gives them, so ties come out the same way on every run
        named = list(dict.fromkeys(list(a.get("tickers", [])) + [e[1:] for e in a.get("_entities", []) if e.startswith("$")]))
        if a.get("source") in TICKER_FEEDS or _is_roundup(a, named):
            weak.update(named)
        else:
            ordinary += 1
            # Named in the headline, the article is about it. Named only further down ("...threaten production of
            # Nvidia's chips" in a piece on a Trump-Xi meeting), it is a passing mention.
            headline = a.get("_headline")
            strong.update(t for t in named if headline is None or t in headline)
            passing.update(t for t in named if headline is not None and t not in headline)
    for t, n in passing.items():
        if t in strong or n * 2 > ordinary:     # most of the story's articles bring it up, so it is not in passing
            strong[t] += n
    if ordinary >= 4:   # in a big story one passing mention does not make it a story about that stock
        strong = Counter({t: n for t, n in strong.items() if n >= 2})
    for t, n in weak.items():
        if t in strong or not ordinary:
            strong[t] += n
    return [t for t, _ in strong.most_common(limit)]


def membership_key(story: dict) -> str:
    return hashlib.sha1(",".join(sorted(a["id"] for a in story["articles"])).encode()).hexdigest()[:16]


def to_card(story: dict, now: float, boost: set[str], summary: dict | None, tiers: dict | None = None) -> dict:
    rep = representative(story)
    arts = sorted(story["articles"], key=lambda a: a["published"])
    topics = Counter(t for a in arts for t in a.get("topics", []))
    card = {
        "id": story["id"],
        "title": rep["title"],
        "summary": rep.get("summary") or "",
        "why": [],
        "tone": None,
        "summarized": False,
        "tickers": story_tickers(story),
        "topics": [t for t, _ in topics.most_common(3)],
        "outlets": sorted({a["source"] for a in arts} - TICKER_FEEDS) or sorted({a["source"] for a in arts}),
        "count": len(arts),
        "first": arts[0]["published"],
        "last": arts[-1]["published"],
        "score": round(score(story, now, boost, tiers=tiers), 4),
        "articles": [
            {k: a.get(k) for k in ("id", "source", "title", "link", "summary", "published")} for a in reversed(arts)
        ],
    }
    if summary:
        card.update({k: summary[k] for k in ("title", "summary", "why", "tone") if summary.get(k)})
        if summary.get("tickers"):
            card["tickers"] = list(dict.fromkeys(summary["tickers"] + card["tickers"]))[:6]
        card["summarized"] = True
    return card


# --- Claude summaries -----------------------------------------------------------

SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "description": "Neutral headline for the whole story, at most 12 words"},
        "summary": {"type": "string", "description": "2 to 3 plain sentences: what happened, with numbers from the sources"},
        "why": {"type": "array", "items": {"type": "string"}, "description": "Up to 3 short bullets on why it matters for markets"},
        "tickers": {"type": "array", "items": {"type": "string"}, "description": "US tickers directly involved, most relevant first"},
        "tone": {"type": "string", "enum": ["positive", "negative", "mixed", "neutral"], "description": "For the stocks or market involved"},
    },
    "required": ["title", "summary", "why", "tickers", "tone"],
    "additionalProperties": False,
}

SYSTEM = (
    "You write short, factual summaries of financial news stories for a trader's dashboard. "
    "You get several headlines and snippets from different outlets about one story. "
    "Use only facts stated in them; never add numbers or claims they do not contain. "
    "If the outlets disagree, say so briefly. Plain words, no hype, no advice."
)


def build_prompt(story_card: dict) -> str:
    lines = []
    for a in story_card["articles"][:20]:
        when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(a["published"]))
        lines.append(f"- [{a['source']}, {when}] {a['title']}" + (f" — {a['summary'][:300]}" if a.get("summary") else ""))
    return "Articles about one story:\n" + "\n".join(lines)


class Summarizer:
    def __init__(self, model: str, effort: str = "low"):
        self.model = model
        self.effort = effort
        self._client = None

    def available(self) -> bool:
        try:
            import anthropic  # noqa: F401
        except ImportError:
            return False
        if self._client is None:
            try:
                import anthropic
                self._client = anthropic.AsyncAnthropic()
            except Exception as e:  # noqa: BLE001 - no credentials
                log.info("Summaries off: %s", e)
                self._client = False
        return bool(self._client)

    async def summarize(self, card: dict) -> dict | None:
        if not self.available():
            return None
        import anthropic

        try:
            resp = await self._create(card)
        except (TypeError, anthropic.AuthenticationError, anthropic.PermissionDeniedError) as e:
            log.info("Summaries off (no usable Anthropic credential): %s", str(e)[:120])
            self._client = False
            return None
        if resp.stop_reason != "end_turn":
            log.info("summary for %s stopped: %s", card["id"], resp.stop_reason)
            return None
        text = next((b.text for b in resp.content if b.type == "text"), "")
        return json.loads(text)

    async def _create(self, card: dict):
        return await self._client.messages.create(
            model=self.model,
            max_tokens=2000,
            system=SYSTEM,
            output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": SUMMARY_SCHEMA}},
            messages=[{"role": "user", "content": build_prompt(card)}],
        )


async def build(store, cfg: dict, summarizer: Summarizer | None, now: float | None = None) -> list[dict]:
    """Group stored news into story cards, summarizing new or grown stories."""
    now = now or time.time()
    scfg = cfg.get("stories", {})
    items = [a for a in store.list_news(limit=2000) if now - a["published"] <= scfg.get("window_hours", 48) * 3600]
    # Grouping compares every article with every story: seconds of work once there are a thousand articles.
    # It runs on a worker thread so the page keeps answering meanwhile.
    stories = await asyncio.to_thread(group, items, scfg.get("companies"), scfg.get("threshold", 0.18), scfg.get("strong", 0.5))
    prev_cards = store.get("stories", [])
    links = keep_ids(stories, store.get("story_members", {}), store.get("story_alias", {}))
    boost = set(cfg["quotes"].get("watchlist", [])) | {t["symbol"] for t in store.get("trending", [])}
    cache: dict = store.get("summaries", {})
    cards = []
    for s in stories:
        prev = cache.get(s["id"])
        cards.append((s, prev["data"] if prev else None))
    tiers = newsintel.feed_tiers(cfg)
    trail, quotes = store.get("trail", {}), store.get("quotes", {})
    cards.sort(key=lambda x: -score(x[0], now, boost, tiers=tiers))

    budget = scfg.get("max_summaries_per_run", 8)
    min_outlets = scfg.get("summarize_min_outlets", 2)
    out = []
    for s, summ in cards[: scfg.get("max_stories", 60)]:
        card = to_card(s, now, boost, summ, tiers)
        key = membership_key(s)
        stale = not summ or cache.get(s["id"], {}).get("key") != key
        if summarizer and stale and budget > 0 and len(card["outlets"]) >= min_outlets:
            try:
                fresh = await summarizer.summarize(card)
            except Exception as e:  # noqa: BLE001 - keep the old summary
                log.warning("summary failed for %s: %s", s["id"], e)
                fresh = None
            budget -= 1
            if fresh:
                cache[s["id"]] = {"key": key, "data": fresh, "at": now}
                card = to_card(s, now, boost, fresh, tiers)
        card.update(newsintel.annotate(card, tiers, trail, quotes, now))
        out.append(card)
    keep = {c["id"] for c in out}
    store.put("summaries", {k: v for k, v in cache.items() if k in keep})
    # A link to a story (a card the page already shows, an alert, a signal) must keep opening it after the next
    # refresh: remember which story each article is in, where an old id went, and the cards that left the list.
    horizon = now - scfg.get("window_hours", 48) * 3600
    store.put("story_members", {a["id"]: s["id"] for s in stories for a in s["articles"]})
    store.put("story_alias", links)
    archive = {c["id"]: c for c in store.get("story_archive", []) if c["last"] >= horizon and c["id"] not in keep}
    archive.update({c["id"]: c for c in prev_cards if c["id"] not in keep and c["last"] >= horizon})
    store.put("story_archive", sorted(archive.values(), key=lambda c: -c["last"])[:ARCHIVE_MAX])
    return out


ARCHIVE_MAX = 300
ALIAS_MAX = 2000


def keep_ids(stories: list[dict], members: dict[str, str], alias: dict[str, str]) -> dict[str, str]:
    """Give each story the id it had last run, so links to it keep working.

    `group` names a story after its earliest article, so an article fetched late with an earlier time
    (per-stock searches often are) renamed the story, and a card opened from the page answered
    "aged out" a minute after it was drawn. Each story now keeps the old id most of its articles had;
    a story seen for the first time is named after its first article as before. Returns the alias map:
    every id that no longer names a story, pointing at the story that holds most of its articles.
    """
    votes: list[tuple[int, int, str, dict]] = []
    for i, s in enumerate(stories):
        tally = Counter(members[a["id"]] for a in s["articles"] if a["id"] in members)
        votes += [(n, -i, old, s) for old, n in tally.items()]
    taken: set[str] = set()
    named: set[int] = set()
    for n, _, old, s in sorted(votes, key=lambda v: (-v[0], -v[1])):
        if old not in taken and id(s) not in named:
            s["id"] = old
            taken.add(old)
            named.add(id(s))
    for s in stories:   # new stories: the first article's id, unless an older story already holds that name
        if id(s) not in named:
            if s["id"] in taken:
                s["id"] = next((a["id"] for a in s["articles"] if a["id"] not in taken), f"{s['id']}-{len(taken)}")
            taken.add(s["id"])
    links = {k: v for k, v in alias.items() if k not in taken}
    for old, n, s in sorted({(old, n, id(s)): (old, n, s) for n, _, old, s in votes}.values(), key=lambda v: v[1]):
        if old not in taken:
            links[old] = s["id"]     # the most articles wins: sorted by count, the last write is the largest
    current = {s["id"] for s in stories}
    resolved = {}
    for k, v in links.items():   # follow chains (a -> b -> c) to a story that exists now
        seen = {k}
        while v not in current and v in links and v not in seen:
            seen.add(v)
            v = links[v]
        resolved[k] = v
    return dict(list(resolved.items())[-ALIAS_MAX:])
