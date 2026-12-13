"""Seen live: a night of restarts used up Tiingo's 50 calls an hour, and the 429 that followed emptied the page."""
import asyncio

import httpx

from dashboard import brief, intel, refresh, signals
from dashboard.config import load_config
from dashboard.db import Store
from tests import fakes


def setup(tmp_path, monkeypatch, tiingo):
    async def yahoo(client, symbols):
        return {}, {s: "429 Too Many Requests" for s in symbols}

    monkeypatch.setattr(refresh.yahoo, "fetch_quotes", yahoo)
    monkeypatch.setattr(refresh.tiingo, "fetch_quotes", tiingo)
    monkeypatch.setenv("TIINGO_API_KEY", "test")
    monkeypatch.setenv("QUOTES_PROVIDER", "tiingo")
    cfg = load_config()
    return cfg, Store(tmp_path / "t.db")


def test_a_restart_reuses_quotes_that_are_minutes_old(tmp_path, monkeypatch):
    calls = []

    async def tiingo(client, symbols, token):
        calls.append(len(symbols))
        return {s: {"symbol": s, "price": 10.0, "change_pct": 0.1} for s in symbols}, {}

    cfg, store = setup(tmp_path, monkeypatch, tiingo)
    first = refresh.Refresher(cfg, store)
    asyncio.run(first.refresh_quotes())
    asyncio.run(first.refresh_quotes())
    assert len(calls) == 2                       # a running server keeps refreshing on its schedule
    restarted = refresh.Refresher(cfg, store)
    asyncio.run(restarted.refresh_quotes())
    assert len(calls) == 2                       # the restart found fresh quotes in the store and spent nothing
    asyncio.run(restarted.refresh_quotes())
    assert len(calls) == 3                       # and its next scheduled refresh fetches as usual
    monkeypatch.setenv("QUOTES_REUSE_SECONDS", "0")
    asyncio.run(refresh.Refresher(cfg, store).refresh_quotes())
    assert len(calls) == 4                       # stored quotes older than the limit are not reused


def test_a_refused_request_keeps_the_old_quotes_marked_stale(tmp_path, monkeypatch):
    state = {"refuse": False}

    async def tiingo(client, symbols, token):
        if state["refuse"]:
            raise httpx.HTTPStatusError("429 Too Many Requests", request=httpx.Request("GET", "https://api.tiingo.com/iex"),
                                        response=httpx.Response(429))
        return {s: {"symbol": s, "price": 10.0, "change_pct": 0.1} for s in symbols}, {}

    cfg, store = setup(tmp_path, monkeypatch, tiingo)
    r = refresh.Refresher(cfg, store)
    asyncio.run(r.refresh_quotes())
    before = store.get("quotes")
    assert "XLK" in before and "SPY" in before and not before["XLK"].get("stale")
    state["refuse"] = True
    asyncio.run(r.refresh_quotes())
    after = store.get("quotes")
    assert set(after) == set(before)             # nothing vanished
    assert after["XLK"]["stale"] and after["XLK"]["price"] == 10.0
    assert "tiingo" in store.get("status")["quotes"]["errors"]


def test_daily_closes_survive_a_restart(tmp_path, monkeypatch):
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return fakes.handler(request)

    monkeypatch.setattr(intel.net, "client", lambda timeout=20.0: httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=timeout))
    monkeypatch.setenv("TIINGO_API_KEY", "test")
    store = Store(tmp_path / "t.db")

    async def closes(runner):
        async with intel.net.client() as c:
            return await runner.daily(c, "XLK", 120)

    first = asyncio.run(closes(intel.Intel(load_config(), store)))
    again = asyncio.run(closes(intel.Intel(load_config(), store)))   # a new runner, as after a restart
    assert first == again and len(first) > 30 and len(calls) == 1


def test_settled_and_thin_prediction_markets_are_not_signals():
    def market(i, yes, chg, vol):
        return {"id": i, "title": f"m{i}", "volume_24h": vol, "source": "Polymarket", "lead": {"question": "Yes", "yes": yes, "chg_1d": chg}}

    preds = [market(1, 1.0, 0.30, 5e6), market(2, 0.0, -0.40, 5e6), market(3, 0.97, 0.20, 5e6),   # settled, or as good as
             market(4, 0.48, 0.20, 90_000),                                                  # thin
             market(5, 0.34, 0.30, 2e6), market(6, 0.44, -0.12, 9e6), market(7, 0.58, 0.11, 1e6), market(8, 0.5, 0.15, 3e5)]
    out = signals.odds_moves(preds)
    assert [s["id"] for s in out] == ["odds:6", "odds:5", "odds:7"]          # the three busiest live markets
    assert max(s["score"] for s in out) <= 65                                # never above a gauge at an extreme
    fear = signals.gauges({"fear_greed": {"score": 15, "label": "Extreme fear", "history": []}})[0]
    assert fear["score"] > out[0]["score"]


def test_the_brief_leads_with_markets_before_prediction_odds():
    rows = [{"kind": "odds", "title": "Odds moved 30 points"}, {"kind": "gauge", "title": "Fear and greed at 15: extreme fear"}]
    out = brief.build([], [], {}.get, [], [], rows, set(), 1_800_000_000)
    assert out["headline"] == "Fear and greed at 15: extreme fear" and out["headline_kind"] == "gauge"
    only = brief.build([], [], {}.get, [], [], rows[:1], set(), 1_800_000_000)
    assert only["headline"] == "Odds moved 30 points"


def test_yahoo_extras_failing_do_not_mark_the_news_as_failing(tmp_path, monkeypatch):
    """Seen live: trending plus six per-stock headline feeds (all Yahoo, all refused) made seven errors, as many as there
    are news feeds, and the header said news was failing although every feed had answered."""
    cfg = load_config()
    cfg["news"]["feeds"] = cfg["news"]["feeds"][:7]     # as many feeds as there were Yahoo errors that night
    names = [f["name"] for f in cfg["news"]["feeds"]]

    async def feed(client, f, topics):
        return [{"id": f"{f['name']}-{i}", "source": f["name"], "title": f"NVDA and AMD and TSLA rally {i} $NVDA $AMD $TSLA $AAPL $MSFT $META",
                 "link": None, "summary": "", "published": __import__("time").time() - 60 * i, "topics": [], "tickers": ["NVDA", "AMD", "TSLA", "AAPL", "MSFT", "META"]}
                for i in range(2)]

    async def refused(*a, **k):
        raise httpx.HTTPStatusError("429", request=httpx.Request("GET", "https://query1.finance.yahoo.com"), response=httpx.Response(429))

    monkeypatch.setattr(refresh.news, "fetch_feed", feed)
    monkeypatch.setattr(refresh.trending, "fetch_trending", refused)
    monkeypatch.setattr(refresh.trending, "fetch_headlines", refused)
    cfg["quotes"]["watchlist"] = []
    cfg["stories"]["summaries"] = False
    cfg["trending"]["yahoo"] = True
    store = Store(tmp_path / "t.db")
    r = refresh.Refresher(cfg, store)
    asyncio.run(r.refresh_news())
    status = store.get("status")["news"]
    assert len(status["errors"]) >= len(names) and "trending" in status["errors"]   # the case that used to trip it
    assert status["ok"] is True and status["added"] > 0

    async def dead(client, f, topics):
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(refresh.news, "fetch_feed", dead)
    asyncio.run(r.refresh_news())
    assert store.get("status")["news"]["ok"] is False                               # every real feed down is still a failure


def test_yahoo_trending_calls_are_off_unless_asked_for(tmp_path, monkeypatch):
    cfg = load_config()
    assert cfg["trending"]["yahoo"] is False
    assert {"BLS", "Yahoo Finance"}.isdisjoint(f["name"] for f in cfg["news"]["feeds"]) and len(cfg["news"]["feeds"]) >= 5
    calls = []

    async def feed(client, f, topics):
        return [{"id": f["name"], "source": f["name"], "title": "Chip stocks rally $NVDA", "link": None, "summary": "",
                 "published": __import__("time").time(), "topics": [], "tickers": ["NVDA"]}]

    async def yahoo(*a, **k):
        calls.append(a[1:] or "trending")
        return [] if len(a) == 1 else b"<rss><channel></channel></rss>"

    monkeypatch.setattr(refresh.news, "fetch_feed", feed)
    monkeypatch.setattr(refresh.trending, "fetch_trending", yahoo)
    monkeypatch.setattr(refresh.trending, "fetch_headlines", yahoo)
    monkeypatch.delenv("TRENDING_YAHOO", raising=False)
    cfg["quotes"]["watchlist"] = []
    cfg["stories"]["summaries"] = False
    store = Store(tmp_path / "t.db")
    asyncio.run(refresh.Refresher(cfg, store).refresh_news())
    assert calls == [] and store.get("status")["news"] == {**store.get("status")["news"], "ok": True, "errors": {}}
    assert [t["symbol"] for t in store.get("trending")] == ["NVDA"]            # the list still fills from the news itself
    monkeypatch.setenv("TRENDING_YAHOO", "1")
    asyncio.run(refresh.Refresher(cfg, store).refresh_news())
    assert "trending" in calls and len(calls) == 2                             # the trending list, then NVDA's headlines
