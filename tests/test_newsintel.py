"""Source tiers, story kinds, and which moved first: the price or the headline."""
import asyncio

from dashboard import newsintel, signals, stories
from dashboard.config import load_config
from dashboard.db import Store

NOW = 1_800_000_000.0
TIERS = {"Federal Reserve": 1, "CNBC Markets": 2, "WSJ Markets": 2, "Google News": 3}


def test_every_configured_feed_has_a_known_tier_and_a_unique_name():
    feeds = load_config()["news"]["feeds"]
    assert len({f["name"] for f in feeds}) == len(feeds) and len({f["url"] for f in feeds}) == len(feeds)
    assert all(f.get("tier", 2) in newsintel.TIER_LABEL for f in feeds)
    assert newsintel.feed_tiers({"news": {"feeds": [{"name": "A"}, {"name": "B", "tier": 1}]}}) == {"A": 2, "B": 1}


def test_a_story_is_as_good_as_its_best_source():
    assert newsintel.best_tier(["CNBC Markets", "Federal Reserve"], TIERS) == 1
    assert newsintel.best_tier(["Google News", "Somebody's blog"], TIERS) == 3
    assert newsintel.best_tier([], TIERS) == 3
    assert newsintel.outlet_weight(["CNBC Markets", "WSJ Markets", "Google News"], TIERS) == 2.5


def test_official_releases_outrank_the_same_story_from_an_aggregator():
    art = lambda src: {"id": src, "source": src, "title": "Fed holds rates", "published": NOW - 600, "tickers": []}  # noqa: E731
    fed = {"articles": [art("Federal Reserve")], "last": NOW - 600}
    agg = {"articles": [art("Google News")], "last": NOW - 600}
    news = {"articles": [art("CNBC Markets")], "last": NOW - 600}
    score = lambda s: stories.score(s, NOW, set(), tiers=TIERS)  # noqa: E731
    assert score(fed) > score(news) > score(agg)
    assert stories.score(fed, NOW, set()) == stories.score(agg, NOW, set())   # without tiers nothing changes


def test_kinds_come_from_the_words_and_the_first_headline_wins():
    cases = {"Micron beats estimates and raises its outlook": "Earnings",
             "Chevron agrees to buy Hess in $53 billion deal": "Deal",
             "Goldman upgrades Tesla, lifts price target": "Analyst call",
             "Powell says the Fed can be patient": "Central bank",
             "Jobless claims fall to a three-month low": "Economic data",
             "Google faces new antitrust lawsuit": "Legal",
             "White House weighs new tariffs on chips": "Policy",
             "Missiles hit port city as ceasefire talks stall": "Conflict",
             "Typhoon closes factories in Taiwan": "Disaster",
             "OPEC holds output steady": "Energy",
             "Stocks close at a record high": "Markets",
             "Aid arrives after factory blasts in Serbia": "Conflict",
             "Thousands protest as new government is sworn in": "Politics",
             "Trump urges Zelenskyy to accept terms before G20": "Politics",
             "A quiet profile of a chief executive": None}
    for title, kind in cases.items():
        assert newsintel.classify(title) == kind, title
    assert newsintel.classify("A quiet profile", "Nvidia earnings preview") == "Earnings"
    assert newsintel.classify("", None) is None


def _card(first, tickers=("MU",)):
    return {"id": "s1", "title": "Micron wins a supply contract", "tickers": list(tickers), "first": first, "last": first,
            "outlets": ["CNBC Markets"], "articles": []}


def test_lead_and_lag_reads_the_samples_around_the_first_headline():
    quotes = {"MU": {"price": 106.0, "prev_close": 100.0}}
    early = {"MU": [[NOW - 7200, 100.5], [NOW - 3700, 105.0]]}          # +5% already in before the story
    late = {"MU": [[NOW - 7200, 100.2], [NOW - 3700, 100.5]]}           # flat until the story
    half = {"MU": [[NOW - 3700, 103.0]]}
    lead = newsintel.lead_lag(_card(NOW - 3600), early, quotes, NOW)
    assert lead == {"symbol": "MU", "verdict": "price", "before_pct": 5.0, "after_pct": 0.95, "total_pct": 6.0}
    assert newsintel.lead_lag(_card(NOW - 3600), late, quotes, NOW)["verdict"] == "news"
    assert newsintel.lead_lag(_card(NOW - 3600), half, quotes, NOW)["verdict"] == "mixed"


def test_lead_and_lag_says_nothing_when_it_cannot_tell():
    quotes = {"MU": {"price": 106.0, "prev_close": 100.0}}
    trail = {"MU": [[NOW - 3700, 105.0]]}
    ok = _card(NOW - 3600)
    assert newsintel.lead_lag(ok, trail, quotes, NOW)
    assert newsintel.lead_lag(_card(NOW - 3600, ()), trail, quotes, NOW) is None                     # about no stock
    assert newsintel.lead_lag(_card(NOW - 30 * 3600), trail, quotes, NOW) is None                    # an old story
    assert newsintel.lead_lag(ok, {}, quotes, NOW) is None                                           # no samples
    assert newsintel.lead_lag(ok, {"MU": [[NOW - 3 * 3600, 105.0]]}, quotes, NOW) is None            # sample too long before
    assert newsintel.lead_lag(ok, {"MU": [[NOW - 60, 105.0]]}, quotes, NOW) is None                  # only samples after
    assert newsintel.lead_lag(ok, trail, {"MU": {"price": 100.5, "prev_close": 100.0}}, NOW) is None  # barely moved
    assert newsintel.lead_lag(ok, trail, {"MU": {"price": 106.0, "prev_close": 100.0, "stale": True}}, NOW) is None
    assert newsintel.lead_lag(ok, trail, {"MU": {"price": 106.0}}, NOW) is None


def test_price_samples_are_spaced_pruned_and_skip_what_is_not_a_live_price(tmp_path):
    store = Store(tmp_path / "t.db")
    q = lambda p, **kw: {"price": p, **kw}  # noqa: E731
    newsintel.record_trail(store, {"MU": q(100), "^GSPC": q(6000, delayed=True), "ES=F": q(600, proxy="SPY"), "OLD": q(5, stale=True), "X": {"price": None}}, NOW)
    assert store.get("trail") == {"MU": [[NOW, 100]]}
    newsintel.record_trail(store, {"MU": q(101)}, NOW + 60)             # too soon
    newsintel.record_trail(store, {"MU": q(100)}, NOW + 400)            # unchanged price (market closed)
    assert store.get("trail") == {"MU": [[NOW, 100]]}
    newsintel.record_trail(store, {"MU": q(102)}, NOW + 800)
    assert [p[1] for p in store.get("trail")["MU"]] == [100, 102]
    newsintel.record_trail(store, {"MU": q(103)}, NOW + 2 * 86400 + 100)
    assert [p[1] for p in store.get("trail")["MU"]] == [102, 103]       # the first sample aged out
    newsintel.record_trail(store, {"AMD": q(50)}, NOW + 2 * 86400 + 500)
    assert set(store.get("trail")) == {"AMD"}                           # a symbol no longer quoted is dropped


def test_story_cards_carry_tier_kind_and_lead(tmp_path):
    store = Store(tmp_path / "t.db")
    cfg = load_config()
    cfg["news"]["feeds"] = [{"name": "Federal Reserve", "url": "x", "tier": 1}, {"name": "CNBC Markets", "url": "y"}]
    import time
    now = time.time()
    store.add_news([
        {"id": "a1", "source": "Federal Reserve", "title": "Federal Reserve issues FOMC statement", "link": "", "summary": "", "published": now - 900, "topics": [], "tickers": []},
        {"id": "b1", "source": "CNBC Markets", "title": "Micron beats estimates as memory prices climb", "link": "", "summary": "", "published": now - 3600, "topics": [], "tickers": ["MU"]},
    ])
    store.put("quotes", {"MU": {"price": 106.0, "prev_close": 100.0}})
    store.put("trail", {"MU": [[now - 3700, 105.0]]})
    cards = {c["title"]: c for c in asyncio.run(stories.build(store, cfg, None, now))}
    fed, mu = cards["Federal Reserve issues FOMC statement"], cards["Micron beats estimates as memory prices climb"]
    assert (fed["tier"], fed["tier_label"], fed["kind"], fed["lead"]) == (1, "Official source", "Central bank", None)
    assert (mu["tier"], mu["kind"], mu["lead"]["verdict"]) == (2, "Earnings", "price")
    sig = signals.price_first(list(cards.values()), now)
    assert [s["id"] for s in sig] == ["lead:MU"] and sig[0]["title"] == "MU moved +5.0% before the first headline" and sig[0]["story_id"] == mu["id"]


def test_a_topic_first_seen_today_and_a_changed_feed_list_are_not_surges(tmp_path):
    def news(topic, hours_ago, n):
        return [{"id": f"{topic}{hours_ago}{i}", "source": "X", "title": f"{topic} {i}", "link": None, "summary": "",
                 "published": NOW - hours_ago * 3600 - i, "topics": [topic], "tickers": []} for i in range(n)]
    old = [x for d in range(1, 6) for x in news("Jobs", 24 * d + 2, 1)]
    assert [s["key"] if "key" in s else s["id"] for s in signals.topic_surges(old + news("World", 1, 30), NOW)] == []
    assert [s["id"] for s in signals.topic_surges(old + news("Jobs", 1, 8), NOW)] == ["topic:Jobs"]
    store = Store(tmp_path / "t.db")
    store.add_news(old + news("Jobs", 1, 8))
    ids = lambda: {s["id"] for s in signals.build(store, lambda name: None, NOW)}  # noqa: E731
    assert "topic:Jobs" in ids()
    store.put("news_feeds", {"sig": "abc", "at": NOW - 3600, "new_install": False})
    assert "topic:Jobs" not in ids()                                    # the feed list changed an hour ago
    store.put("news_feeds", {"sig": "abc", "at": NOW - 4 * 86400, "new_install": False})
    assert "topic:Jobs" in ids()
    store.put("news_feeds", {"sig": "abc", "at": NOW - 3600, "new_install": True})
    assert "topic:Jobs" in ids()                                        # a new install is not a change


def test_a_feed_can_tag_everything_it_carries():
    import httpx
    from dashboard.sources import news
    rss = ("<rss version='2.0'><channel><item><title>Fed meets as port strike spreads</title><link>https://example.com/a</link>"
           "<pubDate>Sat, 12 Dec 2026 10:00:00 GMT</pubDate></item></channel></rss>")

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, text=rss))) as c:
            return await news.fetch_feed(c, {"name": "BBC World", "url": "https://example.com/rss", "tags": ["World"]}, {"Fed & rates": ["fed "]})
    assert asyncio.run(go())[0]["topics"] == ["World", "Fed & rates"]


def test_tiles_without_their_own_points_borrow_the_price_samples(tmp_path):
    import time
    from fastapi.testclient import TestClient
    from dashboard.app import create_app
    store, cfg, now = Store(tmp_path / "t.db"), load_config(), time.time()
    cfg["quotes"]["watchlist"] = ["MU", "AMD", "OLD"]
    store.put("quotes", {"MU": {"symbol": "MU", "price": 106.0, "points": []}, "AMD": {"symbol": "AMD", "price": 50.0, "points": [[1, 2.0]]},
                         "OLD": {"symbol": "OLD", "price": 5.0, "points": [], "stale": True},
                         "SPY": {"symbol": "SPY", "price": 600.0, "points": []}})
    samples = [[now - 300 * i, 100.0 + i] for i in range(6, 0, -1)]
    store.put("trail", {"MU": samples + [[now - 3 * 86400, 1.0]], "OLD": samples, "SPY": samples, "AMD": samples[:2]})
    o = TestClient(create_app(cfg, store, background=False)).get("/api/overview").json()
    watch = {w["symbol"]: w["quote"] for w in o["watchlist"]}
    assert len(watch["MU"]["points"]) == 6 and watch["AMD"]["points"] == [[1, 2.0]] and watch["OLD"]["points"] == []
    futures = next(m for m in o["markets"] if m["symbol"] == "ES=F")["quote"]
    assert futures["proxy"] == "SPY" and len(futures["points"]) == 6      # the fund's samples draw the fund-backed tile


def test_the_feed_marker_knows_an_upgrade_from_a_new_install(tmp_path, monkeypatch):
    from dashboard import refresh

    async def no_feed(client, f, topics):
        return []
    monkeypatch.setattr(refresh.news, "fetch_feed", no_feed)
    cfg = load_config()
    cfg["stories"]["summaries"] = False

    fresh = Store(tmp_path / "new.db")
    asyncio.run(refresh.Refresher(cfg, fresh).refresh_news())
    assert fresh.get("news_feeds")["new_install"] is True

    old = Store(tmp_path / "old.db")                                    # a site that already has news and no marker: an upgrade
    old.add_news([{"id": "a", "source": "X", "title": "t", "link": None, "summary": "", "published": NOW, "topics": [], "tickers": []}])
    asyncio.run(refresh.Refresher(cfg, old).refresh_news())
    first = old.get("news_feeds")
    assert first["new_install"] is False and first["sig"] == newsintel.feeds_signature(cfg)
    old.put("news_feeds", {"sig": first["sig"], "at": 5.0, "first": True})   # the marker the first version wrote
    asyncio.run(refresh.Refresher(cfg, old).refresh_news())
    assert old.get("news_feeds")["new_install"] is False and old.get("news_feeds")["at"] > 5.0
    at = old.get("news_feeds")["at"]
    asyncio.run(refresh.Refresher(cfg, old).refresh_news())
    assert old.get("news_feeds")["at"] == at                             # unchanged list: the clock is not restarted


def test_a_topic_is_measured_against_the_time_it_has_existed():
    def news(topic, hours_ago, n):
        return [{"id": f"{topic}{hours_ago}{i}", "source": "X", "title": f"{topic} {i}", "link": None, "summary": "",
                 "published": NOW - hours_ago * 3600 - i, "topics": [topic], "tickers": []} for i in range(n)]
    week = [x for d in range(1, 7) for x in news("Jobs", 24 * d, 1)]
    # World has existed for a day and a half at 20 headlines every 6 hours: 22 more is its normal pace, not a surge.
    world = [x for h in (8, 14, 20, 26, 32) for x in news("World", h, 20)]
    assert signals.topic_surges(week + world + news("World", 1, 22), NOW) == []
    assert [s["id"] for s in signals.topic_surges(week + world + news("World", 1, 60), NOW)] == ["topic:World"]


def test_a_feed_can_ask_for_a_plain_client_name():
    import httpx
    from dashboard.sources import news
    seen = []

    def handler(request):
        seen.append(request.headers["user-agent"])
        return httpx.Response(200, text="<rss version='2.0'><channel></channel></rss>")

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler), headers={"User-Agent": "Mozilla/5.0 browser"}) as c:
            await news.fetch_feed(c, {"name": "BLS releases", "url": "https://example.com/a", "plain": True}, {})
            await news.fetch_feed(c, {"name": "CNBC", "url": "https://example.com/b"}, {})
    asyncio.run(go())
    assert seen == [news.PLAIN_AGENT, "Mozilla/5.0 browser"]
