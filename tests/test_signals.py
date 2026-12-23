"""Signals: each rule fires on the unusual and stays quiet on the ordinary."""
import datetime as dt
import time

from fastapi.testclient import TestClient

from dashboard import signals
from dashboard.app import create_app
from dashboard.config import load_config
from dashboard.db import Store

NOW = dt.datetime(2026, 12, 14, 15, 0, tzinfo=dt.timezone.utc).timestamp()
H = 3600


def story(sym, outlets=3, age_h=2, title="Chipmaker lifts outlook", sid="s1"):
    return {"id": sid, "title": title, "tickers": [sym], "outlets": [f"o{i}" for i in range(outlets)], "last": NOW - age_h * H}


def test_a_stock_in_two_streams_is_a_signal_and_one_stream_is_not():
    stories = [story("NVDA"), story("AAPL", sid="s2"), story("OLD", age_h=40, sid="s3"), story("SOLO", outlets=1, sid="s4")]
    filings = [{"symbol": "NVDA", "filed": "2026-12-13T20:00:00+00:00", "high": True},
               {"symbol": "OLD", "filed": "2026-12-01T20:00:00+00:00"}, {"symbol": None, "filed": "2026-12-14T01:00:00+00:00"}]
    flags = {"NVDA": {"kind": "insider", "label": "Insider buy", "score": 80, "id": "x"}}
    earnings = [{"symbol": "NVDA", "date": "2026-12-15"}, {"symbol": "AAPL", "date": "2026-12-30"}, {"symbol": "SOLO", "date": "bad"}]
    quotes = {"NVDA": {"change_pct": 4.2}, "AAPL": {"change_pct": 0.4}, "SOLO": {"change_pct": 9.0}}
    out = {s["symbol"]: s for s in signals.converge(stories, filings, flags, earnings, quotes, NOW)}
    assert set(out) == {"NVDA"}                      # AAPL has news only; SOLO a move with single-outlet news; OLD is old
    nvda = out["NVDA"]
    assert nvda["streams"] == ["news", "filing", "insider", "earnings", "move"] and nvda["tone"] == "up"
    assert nvda["title"] == "NVDA: 3 outlets on one story, a flagged 8-K, insider buy, earnings tomorrow and +4.2% today"
    assert nvda["story_id"] == "s1" and nvda["detail"] == "Chipmaker lifts outlook" and nvda["score"] == 100

    quiet = signals.converge([story("AAPL")], [], {}, [], {"AAPL": {"change_pct": -3.5, "stale": True}}, NOW)
    assert quiet == []                               # a stale quote is not a move
    two = signals.converge([story("AAPL")], [], {}, [], {"AAPL": {"change_pct": -3.5}}, NOW)
    assert two[0]["tone"] == "down" and two[0]["streams"] == ["news", "move"] and two[0]["score"] < 100


def news(topic, hours_ago, n=1, title="Fed holds"):
    return [{"id": f"{topic}{hours_ago}{i}", "title": title, "link": "https://example.com/a", "published": NOW - hours_ago * H - i,
             "topics": [topic], "source": "Wire", "summary": ""} for i in range(n)]


def test_topic_surge_needs_volume_a_real_jump_and_a_day_of_history():
    usual = [x for d in range(1, 6) for x in news("Fed & rates", 24 * d, n=4)]         # 4 a day = 1 per six hours
    assert signals.topic_surges(usual + news("Fed & rates", 1, n=2), NOW) == []        # too few to matter
    out = signals.topic_surges(usual + news("Fed & rates", 1, n=8, title="Fed cuts by a half point"), NOW)
    assert len(out) == 1 and out[0]["title"] == "Fed & rates: 8 headlines in 6 hours"
    assert "Fed cuts by a half point" in out[0]["detail"] and out[0]["url"] == "https://example.com/a"
    busy = [x for d in range(1, 6) for x in news("Earnings", 24 * d, n=24)]            # always busy: 6 per six hours
    assert signals.topic_surges(busy + news("Earnings", 1, n=8), NOW) == []            # 8 against 6 is not a surge
    assert signals.topic_surges(news("Jobs", 1, n=9) + news("Jobs", 10, n=1), NOW) == []  # no day of history yet


def test_gauges_speak_only_at_extremes():
    calm = {"fear_greed": {"score": 50, "label": "Neutral", "history": [["d", 50]] * 8},
            "curve": {"spread_10y_2y": {"latest": 0.5, "inverted_days": 0, "series": [["d", 0.4]] * 40}},
            "stress": {"cards": [{"id": "NFCI", "label": "Chicago Fed", "level": "normal", "percentile": 40}]},
            "cot": {"rows": [{"code": "13874A", "label": "S&P 500 (E-mini)", "percentile": 50}]},
            "aaii": {"spread": 6.0}, "breadth": {"market": {"latest": {"above50": 55.0}}}}
    assert signals.gauges(calm) == [] and signals.gauges({}) == []
    wild = {"fear_greed": {"score": 18, "label": "Extreme fear", "history": [["d", 40]] * 5 + [["d", 18]]},
            "curve": {"spread_10y_2y": {"latest": -0.2, "inverted_days": 12, "series": []}},
            "stress": {"cards": [{"id": "NFCI", "label": "Chicago Fed index", "level": "high", "percentile": 96}]},
            "cot": {"rows": [{"code": "13874A", "label": "S&P 500 (E-mini)", "percentile": 3}]},
            "aaii": {"spread": -28.0}, "breadth": {"market": {"latest": {"above50": 12.0}}}}
    got = {s["id"]: s for s in signals.gauges(wild)}
    assert set(got) == {"gauge:fear_greed", "gauge:fear_greed_swing", "gauge:curve", "gauge:stress", "gauge:cot:short", "gauge:aaii", "gauge:breadth"}
    assert got["gauge:fear_greed"]["title"] == "Fear and greed at 18: extreme fear" and got["gauge:fear_greed"]["tone"] == "down"
    assert "22 points toward fear" in got["gauge:fear_greed_swing"]["title"]
    assert "12 sessions" in got["gauge:curve"]["detail"] and "extreme short in S&P 500" in got["gauge:cot:short"]["title"]
    back = signals.gauges({"curve": {"spread_10y_2y": {"latest": 0.05, "series": [["d", -0.1]] * 20 + [["d", 0.05]] * 15}}})
    assert [s["id"] for s in back] == ["gauge:curve_un"]


def test_odds_and_world_rules():
    preds = [{"id": 1, "title": "Fed decision in January", "url": "u", "volume_24h": 4e6, "source": "Polymarket", "lead": {"question": "No change", "yes": 0.62, "chg_1d": -0.14}},
             {"id": 2, "title": "Small move", "volume_24h": 4e6, "lead": {"question": "Yes", "yes": 0.5, "chg_1d": 0.03}},
             {"id": 3, "title": "Thin market", "volume_24h": 900, "lead": {"question": "Yes", "yes": 0.5, "chg_1d": 0.4}}, {"id": 4, "title": "No lead"}]
    out = signals.odds_moves(preds)
    assert [s["id"] for s in out] == ["odds:1"] and out[0]["title"] == "Odds moved 14 points: Fed decision in January"
    assert "now 62% on Polymarket" in out[0]["detail"] and out[0]["tone"] == "down"

    events = [{"id": "q1", "severity": 3, "time": NOW - H, "title": "M 7.1 earthquake near Honshu", "detail": "depth 30 km", "url": "u"},
              {"id": "q2", "severity": 3, "time": NOW - 50 * H, "title": "old"}, {"id": "q3", "severity": 1, "time": NOW - H, "title": "small"}]
    countries = [{"id": "392", "name": "Japan", "count": 9, "ratio": 4.5, "headlines": [{"title": "Yen slides", "link": "l"}]},
                 {"id": "156", "name": "China", "count": 30, "ratio": 1.1, "headlines": []}, {"id": "604", "name": "Peru", "count": 2, "ratio": None, "headlines": []}]
    got = {s["id"]: s for s in signals.world_signals(events, countries, NOW)}
    assert set(got) == {"world:q1", "world:news:392"}
    assert got["world:news:392"]["title"] == "Japan is in 9 headlines today, 4 times its usual" and got["world:news:392"]["detail"] == "Yen slides"


def test_build_ranks_everything_survives_a_bad_rule_and_serves_it(tmp_path):
    store = Store(tmp_path / "t.db")
    store.put("stories", [story("NVDA")])
    store.put("quotes", {"NVDA": {"symbol": "NVDA", "change_pct": 5.0}})
    data = {"fear_greed": {"score": 80, "label": "Extreme greed", "history": []}, "predictions": "not a list"}  # the odds rule will raise
    out = signals.build(store, data.get, NOW)
    assert [s["id"] for s in out] == ["gauge:fear_greed", "converge:NVDA"] and out[0]["score"] >= out[1]["score"]
    assert signals.build(Store(tmp_path / "empty.db"), {}.get, NOW) == []
    store.put("stories", [{**story("NVDA"), "last": time.time() - 2 * H}])       # the page uses the real clock, so the story must be recent
    api = TestClient(create_app(load_config(), store, background=False))
    body = api.get("/api/signals").json()
    assert [s["id"] for s in body["signals"]] == ["converge:NVDA"] and body["at"] > 0  # no intel data in this app


def test_feed_stamps_and_roundups_do_not_pin_a_ticker_on_a_story():
    from dashboard import stories
    feed = stories.TICKER_NEWS
    cfg_companies = {"broadcom": "AVGO", "principal financial": "PFG", "netflix": "NFLX"}

    def art(i, source, title, tickers=()):
        return {"id": f"a{i}", "source": source, "title": title, "summary": "", "published": NOW - i * 60, "tickers": list(tickers), "topics": []}

    # the case seen live, with the real name matching
    lockout = [art(1, "MarketWatch", "Is the money in my 401(k) safe? Principal Financial locks people out after cyber incident"),
               art(2, "MarketWatch", "Principal Financial's stock tumbles as Wall Street wakes up to cyber incident locking thousands from 401(k) plans"),
               art(3, "CNBC Top News", "Stocks making the biggest moves Friday: Broadcom, United Airlines, CoreWeave, Principal Financial & more")]
    main = {"articles": [{**a, "_entities": sorted(stories.entities(a["title"], "", a["tickers"], cfg_companies))} for a in lockout]}
    assert "$AVGO" in main["articles"][2]["_entities"]                       # the roundup does name Broadcom
    assert stories.story_tickers(main) == ["PFG"]                            # but the story is about Principal Financial

    def story(*articles):
        return {"articles": [{**a, "_entities": [f"${t}" for t in a["tickers"]]} for a in articles]}

    assert stories.story_tickers(story(art(1, "CNBC", "Chip rally", ["AVGO"]), art(2, feed, "Markets wrap", ["AVGO"]))) == ["AVGO"]
    assert stories.story_tickers(story(art(1, "CNBC", "Bank lockout"), art(2, "WSJ", "Lockout widens"), art(3, feed, "x", ["AVGO"]), art(4, feed, "y", ["AVGO"]))) == []
    assert stories.story_tickers(story(art(1, feed, "Broadcom jumps", ["AVGO"]))) == ["AVGO"]          # the feed's own stories keep their ticker
    assert stories.story_tickers(story(art(1, "CNBC", "Movers", ["AVGO", "UAL", "CRWV"]))) == ["AVGO", "UAL", "CRWV"]  # a roundup alone lists what it names
    # and the per-stock feed is not counted as an outlet when deciding a story is widely carried
    card = {"id": "s", "title": "t", "tickers": ["AVGO"], "outlets": ["CNBC", feed], "last": NOW - H}
    assert signals.converge([card], [], {}, [], {"AVGO": {"change_pct": 8.7}}, NOW) == []


def test_gauges_of_one_family_share_a_line():
    data = {"stress": {"cards": [{"id": "VIX", "label": "VIX", "level": "high", "percentile": 89},
                                 {"id": "HY", "label": "High-yield bond spread", "level": "high", "percentile": 98},
                                 {"id": "IG", "label": "Investment-grade spread", "level": "elevated", "percentile": 86},
                                 {"id": "NFCI", "label": "Chicago Fed index", "level": "normal", "percentile": 40}]},
            "cot": {"rows": [{"code": "a", "label": "Natural gas", "percentile": 2}, {"code": "b", "label": "Crude oil (WTI)", "percentile": 4},
                             {"code": "c", "label": "Silver", "percentile": 1}, {"code": "d", "label": "Gold", "percentile": 97}]}}
    got = {s["id"]: s for s in signals.gauges(data)}
    assert set(got) == {"gauge:stress", "gauge:cot:short", "gauge:cot:long"}
    assert got["gauge:stress"]["title"] == "3 stress gauges are high: High-yield bond spread, VIX and Investment-grade spread"
    assert got["gauge:cot:short"]["title"].endswith("short in Natural gas, Crude oil (WTI) and Silver")
    assert got["gauge:cot:long"]["title"].endswith("long in Gold")
    assert got["gauge:stress"]["score"] > got["gauge:cot:short"]["score"] > got["gauge:cot:long"]["score"]


def test_a_stock_named_in_passing_does_not_inherit_the_story():
    now = 1_800_000_000.0
    card = {"id": "s1", "title": "Nvidia is changing the way it supplies its new chips", "tickers": ["NVDA", "MU"],
            "outlets": ["CNBC Markets", "MarketWatch"], "last": now - 600}
    quotes = {"MU": {"change_pct": 6.6}, "NVDA": {"change_pct": 3.2}}
    got = {s["id"] for s in signals.converge([card], [], {}, [], quotes, now)}
    assert got == {"converge:NVDA"}
    both = {**card, "title": "Nvidia and Micron sign a supply deal"}
    assert {s["id"] for s in signals.converge([both], [], {}, [], quotes, now)} == {"converge:NVDA", "converge:MU"}
