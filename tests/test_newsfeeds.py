"""The wider feed list and per-stock headlines from Google News search and Finnhub."""
import asyncio
import datetime as dt
import time

import httpx
import pytest

from dashboard import newsintel, refresh, stories
from dashboard.config import load_config
from dashboard.db import Store
from dashboard.sources import news, trending

NOW = 1_800_000_000.0


def test_feeds_are_unique_tiered_and_world_ones_are_tagged():
    feeds = load_config()["news"]["feeds"]
    assert len(feeds) >= 25
    assert len({f["name"] for f in feeds}) == len(feeds) == len({f["url"] for f in feeds})
    assert all(f.get("tier") in (1, 2, 3) and f["url"].startswith("https://") for f in feeds)
    by = {f["name"]: f for f in feeds}
    for name in ("BBC World", "New York Times World", "Deutsche Welle", "France 24", "UN News"):
        assert "World" in by[name]["tags"], name
    assert by["SEC press releases"]["sec"] is True
    assert not set(by) & stories.TICKER_FEEDS


def test_google_query_and_tidy():
    assert trending.google_query("NVDA", "Nvidia") == '"Nvidia" NVDA stock'
    assert trending.google_query("ZZZ") == "ZZZ stock"
    def item(i, title, age_h):
        return {"id": str(i), "source": stories.GOOGLE_NEWS, "title": title, "link": "", "summary": "<a>junk</a>",
                "published": NOW - age_h * 3600, "topics": [], "tickers": []}
    rows = [item(1, "Nvidia tops estimates - Reuters", 2), item(2, "Old story - CNBC", 60), item(3, "No publisher here", 1)]
    rows += [item(10 + i, f"Filler {i} | Barron's", 3 + i) for i in range(20)]
    out = trending.tidy_google(rows, "NVDA", NOW)
    assert len(out) == 12 and out[0]["title"] == "No publisher here" and out[0]["summary"] == ""
    assert out[1]["title"] == "Nvidia tops estimates" and out[1]["summary"] == "via Reuters"
    assert all(o["tickers"] == ["NVDA"] for o in out) and "Old story" not in {o["title"] for o in out}


def test_parse_finnhub_news():
    rows = [{"headline": "Apple unveils a thing", "datetime": NOW - 3600, "source": "Reuters", "summary": "Details <b>here</b>.", "url": "https://x.test/a"},
            {"headline": "", "datetime": NOW}, {"headline": "Too old", "datetime": NOW - 5 * 86400},
            {"headline": "Clock ahead", "datetime": NOW + 9999, "url": "https://x.test/b"}, {"headline": "No time"}]
    out = trending.parse_finnhub_news(rows, "AAPL", stories.FINNHUB_NEWS, {"Tech": ["apple"]}, NOW)
    assert [o["title"] for o in out] == ["Clock ahead", "Apple unveils a thing"]
    assert out[0]["published"] == NOW and out[1]["summary"].startswith("via Reuters · Details") and "<b>" not in out[1]["summary"]
    assert out[1]["tickers"] == ["AAPL"] and out[1]["topics"] == ["Tech"] and out[1]["source"] == stories.FINNHUB_NEWS
    assert trending.parse_finnhub_news({"error": "no"}, "AAPL", "x", {}, NOW) == []


def _refresher(tmp_path, watch=("AAPL", "MSFT", "TSLA")):
    cfg = load_config()
    cfg["quotes"]["watchlist"] = list(watch)
    return refresh.Refresher(cfg, Store(tmp_path / "t.db")), cfg


def test_ticker_headlines_rotate_wait_and_stop_after_a_refusal(tmp_path, monkeypatch):
    r, cfg = _refresher(tmp_path)
    asked = []
    now = time.time()

    async def google(client, symbol, company=None):
        asked.append(("g", symbol, company))
        if symbol == "MSFT":
            raise httpx.HTTPError("503 from Google")
        return (f"<rss><channel><item><title>{symbol} jumps - Reuters</title><link>https://x.test/{symbol}</link>"
                f"<pubDate>{dt.datetime.fromtimestamp(now - 60, dt.timezone.utc).strftime('%a, %d %b %Y %H:%M:%S GMT')}</pubDate></item></channel></rss>").encode()

    async def finnhub(client, symbol, token, today, days=3):
        asked.append(("f", symbol))
        raise httpx.HTTPError("401 for url https://finnhub.io/api/v1/company-news?token=SECRETKEY123")

    monkeypatch.setattr(trending, "fetch_google_news", google)
    monkeypatch.setattr(trending, "fetch_finnhub_news", finnhub)
    monkeypatch.setenv("FINNHUB_API_KEY", "SECRETKEY123")
    tcfg, errors = cfg["trending"], {}
    added = asyncio.run(r.ticker_headlines(None, ["NVDA", "BTC-USD"], tcfg, {}, errors))
    # top name, then two watchlist names in turn; the crypto pair is not a stock; each source stops at its first refusal
    assert [a[1] for a in asked if a[0] == "g"] == ["NVDA", "AAPL", "MSFT"] and asked[0][2] == "nvidia"
    assert [a for a in asked if a[0] == "f"] == [("f", "NVDA")]
    assert added == 2 and set(errors) == {"headlines:google", "headlines:finnhub"}
    assert "SECRETKEY123" not in errors["headlines:finnhub"] and "REDACTED" in errors["headlines:finnhub"]
    asked.clear()
    assert asyncio.run(r.ticker_headlines(None, ["NVDA"], tcfg, {}, {})) == 0 and asked == []     # asked a moment ago: wait
    r.store.put("headline_at", 0)
    asyncio.run(r.ticker_headlines(None, [], tcfg, {}, {}))
    assert [a[1] for a in asked if a[0] == "g"] == ["TSLA", "AAPL"]                                # the turn moved on


def test_ticker_headlines_can_be_switched_off(tmp_path, monkeypatch):
    r, cfg = _refresher(tmp_path)

    async def boom(*a, **k):
        raise AssertionError("should not be asked")

    monkeypatch.setattr(trending, "fetch_google_news", boom)
    monkeypatch.setattr(trending, "fetch_finnhub_news", boom)
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    errors = {}
    assert asyncio.run(r.ticker_headlines(None, ["NVDA"], {**cfg["trending"], "google_news": False}, {}, errors)) == 0 and errors == {}


def _art(source, title, tickers=(), topics=(), t=NOW):
    return {"id": title, "source": source, "title": title, "summary": "", "link": "", "published": t,
            "topics": list(topics), "tickers": list(tickers)}


def test_per_stock_feeds_are_weak_evidence_and_not_outlets():
    story = {"articles": [_art("CNBC", "Chip makers rally on export news", ["AMD"]),
                          _art(stories.GOOGLE_NEWS, "Chip makers rally", ["NVDA"]),
                          _art(stories.FINNHUB_NEWS, "Chip makers rally again", ["NVDA", "AMD"])], "first": NOW, "last": NOW, "id": "s1"}
    assert stories.story_tickers(story) == ["AMD"]
    card = stories.to_card(story, NOW, set(), None)
    assert card["outlets"] == ["CNBC"]
    alone = {"articles": [_art(stories.GOOGLE_NEWS, "Nvidia tops estimates", ["NVDA"])], "first": NOW, "last": NOW, "id": "s2"}
    assert stories.story_tickers(alone) == ["NVDA"] and stories.to_card(alone, NOW, set(), None)["outlets"] == [stories.GOOGLE_NEWS]


def test_world_news_without_a_stock_ranks_below_market_news():
    tiers = {"BBC World": 2, "CNBC": 2}
    world = {"articles": [_art("BBC World", "Election called in Ruritania", topics=["World"])], "first": NOW, "last": NOW}
    market = {"articles": [_art("CNBC", "Fed holds rates steady")], "first": NOW, "last": NOW}
    listed = {"articles": [_art("BBC World", "Sanctions hit Acme", ["ACME"], ["World"])], "first": NOW, "last": NOW}
    s = lambda st: stories.score(st, NOW, set(), tiers=tiers)
    assert s(world) == pytest.approx(s(market) * stories.WORLD_WEIGHT) and s(listed) == pytest.approx(s(market))
    assert stories.score(world, NOW, set()) == stories.score(market, NOW, set())      # untouched when no tiers are given


def test_sec_feed_sends_the_sec_agent_or_refuses(monkeypatch):
    seen = {}

    def handler(request):
        seen["ua"] = request.headers.get("user-agent")
        return httpx.Response(200, text="<rss><channel></channel></rss>")

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await news.fetch_feed(c, {"name": "SEC press releases", "url": "https://www.sec.gov/news/pressreleases.rss", "sec": True}, {})

    monkeypatch.setenv("SEC_USER_AGENT", "blackumber test@example.com")
    assert asyncio.run(go()) == [] and seen["ua"] == "blackumber test@example.com"
    monkeypatch.delenv("SEC_USER_AGENT")
    with pytest.raises(RuntimeError):
        asyncio.run(go())


def test_risk_drops_the_surge_while_new_feeds_settle(tmp_path):
    from dashboard import risk, signals
    def n(i, hours_ago):
        return {"id": str(i), "source": "BBC World", "title": f"Israel talks continue, day {i}", "link": "", "summary": "",
                "published": NOW - hours_ago * 3600, "topics": [], "tickers": []}
    news = [n(i, 1 + i * 0.1) for i in range(12)] + [n(100 + i, 30 + 24 * i) for i in range(5)]
    with_surge = risk.build(news, [], [], NOW)[0]
    calm = risk.build(news, [], [], NOW, surges=False)[0]
    assert any("usual" in d for d in with_surge["drivers"]) and not any("usual" in d for d in calm["drivers"])
    assert calm["score"] <= with_surge["score"]
    store = Store(tmp_path / "t.db")
    store.put("news_feeds", {"sig": "x", "at": NOW - 3600, "new_install": False})
    assert signals.feeds_settling(store, NOW) and not signals.feeds_settling(store, NOW + 4 * 86400)
    store.put("news_feeds", {"sig": "x", "at": NOW - 3600, "new_install": True})
    assert not signals.feeds_settling(store, NOW)
    assert "AZN" in stories.story_tickers(stories.group([_art("CNBC", "AstraZeneca nears $10 billion deal for Rhythm")])[0])


def test_a_big_story_does_not_swallow_its_neighbours():
    """Seen live: a G20 story grew to twelve loosely related articles and carried NVDA from one of them."""
    def a(i, source, title, summary="", mins=0):
        return {"id": f"g{i}", "source": source, "title": title, "summary": summary, "link": "", "published": NOW - 3600 + mins * 60,
                "topics": ["World"], "tickers": []}
    g20 = [a(1, "Bloomberg", "G20 Summit Faces Low Expectations for Progress", "Leaders gather in Miami for the G20 summit hosted by Trump."),
           a(2, "Deutsche Welle", "Merz voices low expectations for G20 summit", "The German chancellor expects little from the G20 summit.", 5),
           a(3, "France 24", "Trump to host G20 summit in Florida", "The G20 summit opens in Miami with low expectations.", 10),
           a(4, "Financial Times", "'Listen to Trump, smile, leave': leaders brace for G20 summit", "Expectations are low for the G20 summit.", 15)]
    others = [a(5, "Bloomberg", "Burns warns chip curbs could trigger China retaliation", "Export curbs on Nvidia chips may prompt Beijing to respond, Trump adviser says.", 20),
              a(6, "CNBC", "Trump urges Zelenskyy to accept peace terms", "Trump pressed Ukraine's leader on a ceasefire.", 25),
              a(7, "CNBC", "Trump to sign Vietnam trade deal and meet Xi", "A trade deal with Vietnam is due to be signed.", 30),
              a(8, "New York Times World", "Rare earth shortages loom over Trump-Xi meeting", "China's rare earth limits worry manufacturers.", 35)]
    filler = [a(20 + i, "NPR News", f"Trump comments on topic number {i} today", f"Unrelated item {i} mentioning Trump.", 40 + i) for i in range(12)]
    groups = stories.group(g20 + others + filler)
    big = next(g for g in groups if any(x["id"] == "g1" for x in g["articles"]))
    assert {x["id"] for x in big["articles"]} == {"g1", "g2", "g3", "g4"}
    assert stories.story_tickers(big) == []


def test_one_passing_mention_in_a_big_story_is_not_its_ticker():
    arts = [_art("CNBC", f"Fed outlook piece {i}") for i in range(4)] + [_art("Bloomberg", "Mastercard's Meyer sees growth", ["MA"])]
    assert stories.story_tickers({"articles": arts}) == []
    arts.append(_art("Reuters", "Mastercard economist upbeat", ["MA"]))
    assert stories.story_tickers({"articles": arts}) == ["MA"]


def test_kinds_for_world_headlines_seen_live():
    assert newsintel.classify("Iran claims three oil tankers hit mines and caught fire in the Strait of Hormuz") == "Conflict"
    assert newsintel.classify("Oil tankers reroute around the Cape") == "Energy"
    assert newsintel.classify("Pope Leo XIV appoints 7 new cardinals in first papal picks") is None


def test_search_results_under_one_ticker_are_not_one_story():
    """Seen live: seventeen analyst notes that a Morgan Stanley search returned became one 'story'."""
    def f(i, title, summary="via Yahoo · Morgan Stanley kept its Overweight rating."):
        return {"id": f"m{i}", "source": stories.FINNHUB_NEWS, "title": title, "summary": summary, "link": "",
                "published": NOW - 3600 + i * 60, "topics": [], "tickers": ["MS"]}
    notes = [f(1, "ExxonMobil gets 19% upside call from Morgan Stanley"), f(2, "Ford rated a buy with 29% upside by Morgan Stanley"),
             f(3, "Disney price target raised at Morgan Stanley"), f(4, "Why Morgan Stanley Still Sees 107% Upside for SpaceX"),
             f(5, "Alcoa fair value estimate lifted"), f(6, "REGENXBIO fair value under review")]
    groups = stories.group(notes)
    assert max(len(g["articles"]) for g in groups) <= 2


def test_repeated_headlines_keep_the_outlets_copy():
    a = _art("MarketWatch", "Netflix Just Won the World Cup Rights", ["NFLX"])
    b = {**_art(stories.GOOGLE_NEWS, "Netflix just won the World Cup rights", ["NFLX"]), "id": "b"}
    c = {**_art(stories.FINNHUB_NEWS, "Netflix Just Won the World Cup Rights!", ["NFLX"]), "id": "c"}
    kept = stories.drop_repeats([c, b, a])
    assert [k["source"] for k in kept] == ["MarketWatch"]
    assert len(stories.group([a, b, c])[0]["articles"]) == 1


def test_search_only_stories_score_below_an_outlets_story():
    searched = {"articles": [_art(stories.FINNHUB_NEWS, f"Note {i}", ["MS"]) for i in range(10)], "last": NOW}
    real = {"articles": [_art("CNBC", "Fed holds rates steady")], "last": NOW}
    assert stories.score(searched, NOW, set()) < stories.score(real, NOW, set())


def test_kind_goes_by_the_headline_then_by_most_of_the_story():
    card = {"title": "Why Morgan Stanley Still Sees 107% Upside for SpaceX", "outlets": ["CNBC"],
            "articles": [{"title": "ExxonMobil and crude oil prices"}, {"title": "A note"}, {"title": "Another note"}]}
    assert newsintel.annotate(card, {}, {}, {}, NOW)["kind"] is None
    card["articles"] = [{"title": "Crude oil prices jump"}, {"title": "OPEC meets"}, {"title": "A note"}]
    assert newsintel.annotate(card, {}, {}, {}, NOW)["kind"] == "Energy"
    assert newsintel.classify("South Korea's president says it is the cheapest time to buy stocks") != "Deal"
    assert newsintel.classify("Acme agrees to buy Widget Co") == "Deal"


def test_freight_group_and_its_stocks_reach_the_economy_panel(tmp_path):
    from fastapi.testclient import TestClient
    from dashboard.app import create_app
    from dashboard.sources import fred
    cfg = load_config()
    freight = [m for m in cfg["macro"] if m.get("group") == "Freight and shipping"]
    assert {"FRGSHPUSM649NCIS", "TRUCKD11", "TSIFRGHT", "PCU492110492110"} <= {m["fred"] for m in freight} and len(freight) >= 6
    assert len({m["fred"] for m in cfg["macro"]}) == len(cfg["macro"])
    shown = [s["symbol"] for s in cfg["economy"]["stocks"]]
    assert shown[:2] == ["FDX", "UPS"]
    store = Store(tmp_path / "t.db")
    obs = [(f"2025-{m:02d}-01", 100.0 + m) for m in range(1, 13)] + [(f"2026-{m:02d}-01", 104.0 + m) for m in range(1, 12)]
    store.put("macro", [fred.summarize(m, obs) for m in cfg["macro"]])
    store.put("quotes", {"FDX": {"symbol": "FDX", "price": 301.5, "prev_close": 300.0, "change": 1.5, "change_pct": 0.5, "points": [], "source": "test"}})
    o = TestClient(create_app(cfg, store, background=False)).get("/api/overview").json()
    by = {m["fred"]: m for m in o["macro"]}
    assert by["TRUCKD11"]["group"] == "Freight and shipping" and by["UNRATE"]["group"] is None
    assert by["TRUCKD11"]["unit"] == "%" and by["TRUCKD11"]["latest"][1] == pytest.approx((115 / 111 - 1) * 100, abs=0.01)
    stocks = {s["symbol"]: s for s in o["economy_stocks"]}
    assert stocks["FDX"]["quote"]["price"] == 301.5 and stocks["FDX"]["label"] == "FedEx" and stocks["UPS"]["quote"] is None


def test_a_company_named_only_in_one_summary_is_a_passing_mention():
    """Seen live: NVDA on "Why is Lula meeting Xi" because another article's summary mentioned Nvidia's chips."""
    a = {**_art("New York Times World", "Rare Earth Shortages Raise the Stakes for Trump's Meeting With Xi"), "id": "r1",
         "summary": "Shortages threaten production of Nvidia's advanced chips ahead of the Trump Xi meeting."}
    b = {**_art("Al Jazeera", "Why is Lula meeting Xi at Trump's G20 meeting?"), "id": "r2", "summary": "Trump Xi meeting talks on rare earth shortages."}
    g = stories.group([a, b])
    assert len(g) == 1 and stories.story_tickers(g[0]) == []
    solo = stories.group([{**_art("CNBC", "The iPhone maker posts a record quarter"), "summary": "Apple beat estimates."}])
    assert stories.story_tickers(solo[0]) == ["AAPL"]              # the only article brings it up: that is the subject
    named = stories.group([{**_art("CNBC", "Nvidia tops estimates"), "summary": ""}])
    assert stories.story_tickers(named[0]) == ["NVDA"]


def test_whale_feed_leaves_out_sports_and_entertainment():
    from dashboard.sources import polymarket as pm
    def t(title, slug="", event=""):
        return {"title": title, "slug": slug, "event_slug": event}
    sports = [t("Lakers vs. Celtics", "nba-lal-bos-2026-12-13"), t("Spread: Chiefs (-3.5)", "nfl-kc-buf-2026-12-13-spread"),
              t("Will Arsenal win the Premier League?"), t("Chiefs vs. Bills: O/U 47.5"), t("Real Madrid vs. Barcelona", event="laliga-rma-bar"),
              t("Will Scottie Scheffler win the Masters?", "pga-masters-winner"), t("LoL: T1 vs Gen.G (BO5)", "lol-t1-geng-2026-12-14"),
              t("Sinner vs Alcaraz", "atp-sinner-alcaraz"), t("Who will win Super Bowl LXI?"), t("UFC 325: Makhachev vs. Della Maddalena"),
              t("Will Max Verstappen win the 2027 F1 Drivers Championship?"), t("Counter-Strike: Vitality vs FaZe - Map 2 Winner"),
              t("Knicks vs. Heat"), t("Will Oppenheimer 2 win Best Picture at the Oscars?"), t("Taylor Swift new album in 2027?")]
    kept = [t("Fed decision in January?", "fed-decision-in-january"), t("Will Bitcoin reach $150,000 by March?", "will-bitcoin-reach-150k"),
            t("US recession in 2027?"), t("Will Trump impose new tariffs on China by June?"), t("Nvidia market cap above $6T on December 31?"),
            t("Russia x Ukraine ceasefire in 2027?"), t("Democratic nominee 2028", event="democratic-presidential-nominee-2028"),
            t("Will the Bank of Japan hike rates in January?"), t("Largest company end of 2027?"), t("OpenAI IPO before July?"),
            t("Israel strikes Iran by January 31?"), t("Will crude oil settle above $80 in December?")]
    assert [x["title"] for x in sports if not pm.off_topic(x)] == []
    assert [x["title"] for x in kept if pm.off_topic(x)] == []


def test_whale_refresh_purges_stored_sports_trades(tmp_path, monkeypatch):
    cfg = load_config()
    store = Store(tmp_path / "t.db")
    now = int(time.time())
    def tr(i, title, slug, wallet):
        return {"wallet": wallet, "name": wallet, "side": "BUY", "market": f"m-{slug}", "title": title, "slug": slug, "event_slug": "",
                "outcome": "Yes", "size": 5000.0, "price": 0.5, "cash": 2500.0, "ts": now - 60 * i, "tx": f"tx{i}{wallet}"}
    wallets = [{"wallet": f"w{i}", "name": f"w{i}", "rank": i + 1, "pnl": 1.0} for i in range(3)]
    store.put("whale_wallets", wallets)
    store.put("whale_trades", [tr(i, "Lakers vs. Celtics", "nba-lal-bos", f"w{i}") for i in range(3)])

    async def buys(client, ws, since):
        return [tr(i, "Fed decision in January?", "fed-decision-in-january", f"w{i}") for i in range(3)], {}

    monkeypatch.setattr(refresh.polymarket, "fetch_all_buys", buys)
    r = refresh.Refresher(cfg, store)
    monkeypatch.setattr(r, "rebuild_insiders", lambda: None)
    asyncio.run(r.refresh_whales())
    assert {t["title"] for t in store.get("whale_trades")} == {"Fed decision in January?"}
    assert [a["company"] for a in store.get("whale_alerts")] == ["Fed decision in January?"]


def test_whale_filter_against_markets_seen_live():
    from dashboard.sources import polymarket as pm
    def t(title, slug="", event=""):
        return {"title": title, "slug": slug, "event_slug": event}
    gone = [t("M25 Singapore: Bailly vs Ogura", "itf-bailly-ogura-2026-12-13"), t("Will San Diego win on 2026-12-13?", "ahl-san-col-2026-12-13-san"),
            t("Will the match end in a draw?", "fl1-lor-lil-2026-12-13-draw"), t("Exact Score: Bayern 2 - 1 Leipzig", "bl3-bay-lei-2026-12-13-exact-score-2-1"),
            t("Kashima leading at halftime?", "jap-san-kas-2026-12-13-halftime-result-kas"), t("Will Valladolid win on 2026-12-13?", "es2-vld-cdt-2026-12-13-vld"),
            t("India vs Australia", "crint-ind-aus-2026-12-13"), t("Will Sparta win on 2026-12-14?", "", "cze1-spa-sla-2026-12-14"),
            t("Will FURIA win the PGL Major Singapore 2026?", "will-furia-win-the-pgl-major-singapore-2026-1", "pgl-major-singapore-2026-winner-1793811600000"),
            t("Highest temperature in Manila on December 14?", "highest-temperature-in-manila-on-december-14"),
            t("Will Gambit die in Avengers: Doomsday?", "will-gambit-die-in-avengers-doomsday"), t("#2 US Netflix show this week", "what-will-be-the-2-us-netflix-show-this-week-dec-14"),
            t("Will Elon Musk post 300 tweets this week?"), t("W35 Solapur: Rao vs Petrova", "itf-rao-petrova-2026-12-14"),
            t("Some unknown side to win", "xyz9-aaa-bbb-2027-01-03-aaa"),
            t("Will Guadalajara win the Liga MX Apertura?"), t("BBC Sports Personality of the Year winner"), t("Steam Awards 2026: Game of the Year"),
            t("Dune: Part Three domestic gross above $300M?"), t("Will Santa deliver more than 8 billion gifts?"),
            t("Merriam-Webster Word of the Year 2026"), t("Trump and Xi handshake at the G20?"), t("How many earthquakes of 5.5 or more this week?")]
    stay = [t("Iran full airspace closure by December 31?", "iran-full-airspace-closure-by-december-31-20260727170429885"),
            t("Iran full airspace closure by December 15?", "iran-full-airspace-closure-by-december-15-2026"),
            t("Will AI solve 0 more Millennium Prize problems in 2026?", "will-ai-solve-0-more-millennium-prize-problems-in-2026"),
            t("Will Nicolás Maduro be the leader of Venezuela end of 2026?", "will-nicols-maduro-be-the-leader-of-venezuela-end-of-2026"),
            t("Will Labor win the third most seats in the next Victorian state election?", "will-labor-win-the-third-most-seats-in-the-next-victorian-state-election"),
            t("Will there be no change in Fed interest rates after the January 2027 meeting?", "will-there-be-no-change-in-fed-interest-rates-after-the-january-2027-meeting-20260729233815505"),
            t("Bank of Korea rate decision in January?", "bank-of-korea-decision-in-january"), t("TSMC capex above $50B in 2027?", "tsmc-capex-above-50b-in-2027"),
            t("Vance vs. Newsom: who wins the 2028 presidential election?"), t("Trump approval rating on December 31?"),
            t("Will Elon Musk's net worth be above $600B on December 31?"), t("Spain PM out by June?"), t("UK inflation above 3% in December?"),
            t("Will Bitcoin be between $90,000 and $95,000 on December 20?"), t("US x Iran nuclear deal by 2026-12-31?", "us-x-iran-nuclear-deal-by-2026-12-31")]
    assert [x["title"] for x in gone if not pm.off_topic(x)] == []
    assert [x["title"] for x in stay if pm.off_topic(x)] == []


def test_whale_trades_are_capped_newest_first(tmp_path, monkeypatch):
    cfg = load_config()
    cfg["whales"] = {**cfg.get("whales", {}), "max_trades": 5}
    store = Store(tmp_path / "t.db")
    now = int(time.time())
    store.put("whale_wallets", [{"wallet": "w0", "name": "w0", "rank": 1, "pnl": 1.0}])
    store.put("whale_trades", [{"wallet": "w0", "name": "w0", "side": "BUY", "market": f"m{i}", "title": "Fed decision in January?", "slug": "fed",
                                "event_slug": "", "outcome": "Yes", "size": 10.0, "price": 0.5, "cash": 5.0, "ts": now - 60 * i, "tx": f"tx{i}"} for i in range(20)])

    async def buys(client, ws, since):
        return [], {}

    monkeypatch.setattr(refresh.polymarket, "fetch_all_buys", buys)
    r = refresh.Refresher(cfg, store)
    monkeypatch.setattr(r, "rebuild_insiders", lambda: None)
    asyncio.run(r.refresh_whales())
    assert [t["tx"] for t in store.get("whale_trades")] == [f"tx{i}" for i in range(5)]
