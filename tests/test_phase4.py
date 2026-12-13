"""Country risk, the ticker card's numbers, and the written brief."""
import asyncio
import types

from fastapi.testclient import TestClient

from dashboard import brief_ai, risk
from dashboard.app import create_app, ticker_stats
from dashboard.config import load_config
from dashboard.db import Store

NOW = 1_800_000_000.0


def item(title, hours_ago=1.0, i=0):
    return {"id": f"{title}{hours_ago}{i}", "source": "BBC World", "title": title, "link": "https://example.com", "summary": "",
            "published": NOW - hours_ago * 3600 - i, "topics": [], "tickers": []}


def test_country_risk_ranks_by_what_the_headlines_are_about():
    news = ([item("Missiles hit Ukraine port as ceasefire talks stall", i=i) for i in range(6)]
            + [item("Japan and Britain sign a trade deal", i=i) for i in range(6)]
            + [item("Earthquake rocks Chile, tsunami warning issued")])
    rows = {r["name"]: r for r in risk.build(news, [], [], NOW)}
    assert rows["Ukraine"]["score"] > rows["Japan"]["score"] > 0
    assert rows["Ukraine"]["drivers"][0] == "6 conflict headlines" and rows["Ukraine"]["headlines"][0]["kind"] == "Conflict"
    assert rows["Chile"]["drivers"] == ["1 disaster headline"]
    assert rows["Japan"]["drivers"] == ["6 headlines"] and rows["Japan"]["headlines"] == []
    assert [r["score"] for r in risk.build(news, [], [], NOW)] == sorted((r["score"] for r in rows.values()), reverse=True)
    assert risk.build([item("Missiles hit Ukraine", hours_ago=30)], [], [], NOW) == []          # yesterday's news


def test_country_risk_counts_events_nearby_and_prediction_markets():
    events = [{"title": "M7.1 earthquake", "lat": 35.5, "lon": 139.0, "time": NOW - 3600, "severity": 3},      # near Japan's centre
              {"title": "Tropical cyclone near the Philippines", "lat": 0.0, "lon": 0.0, "time": NOW - 3600, "severity": 2},
              {"title": "M5 mid-ocean quake", "lat": -40.0, "lon": -120.0, "time": NOW - 3600, "severity": 3},
              {"title": "Old flood in India", "lat": 22.0, "lon": 79.0, "time": NOW - 30 * 86400, "severity": 3},
              {"title": "Expired warning for Italy", "lat": 42.0, "lon": 12.0, "time": NOW - 3600, "severity": 3, "expires": NOW - 60}]
    rows = {r["name"]: r for r in risk.build([], events, [{"title": "Will Iran close its airspace?"}, {"title": "Iran deal by June?"}], NOW)}
    assert set(rows) == {"Japan", "Philippines", "Iran"}
    assert rows["Japan"]["drivers"] == ["M7.1 earthquake"] and rows["Iran"]["drivers"] == ["2 prediction markets"]
    assert rows["Japan"]["score"] > rows["Philippines"]["score"]
    assert [risk.level(s) for s in (10, 30, 60, 90)] == ["Calm", "Watch", "Elevated", "High"]


def test_ticker_stats_are_plain_arithmetic():
    closes = [100.0 + i * 0.5 for i in range(300)]                     # a steady climb to 249.5
    s = ticker_stats(closes)
    assert s["last"] == 249.5 and s["high"] == 249.5 and s["range_pos"] == 100 and s["from_high"] == 0.0
    assert s["week"] == round((249.5 / closes[-6] - 1) * 100, 2) and s["year"] == round((249.5 / closes[-253] - 1) * 100, 2)
    assert s["avg50"] == round(sum(closes[-50:]) / 50, 2) and s["avg200"] is not None and s["vol30"] < 2
    live = ticker_stats(closes, live=200.0)
    assert live["last"] == 200.0 and live["from_high"] < 0 and 0 < live["range_pos"] < 100
    short = ticker_stats(closes[:60])
    assert short["quarter"] is None and short["year"] is None and short["avg200"] is None and short["avg50"] is not None
    assert ticker_stats(closes[:10]) is None


def test_ticker_route_explains_what_it_cannot_do(tmp_path, monkeypatch):
    monkeypatch.delenv("TIINGO_API_KEY", raising=False)
    store = Store(tmp_path / "t.db")
    c = TestClient(create_app(load_config(), store, background=False))
    assert "only kept for stocks" in c.get("/api/ticker/%5EGSPC").json()["why"]
    assert "Tiingo key" in c.get("/api/ticker/mu").json()["why"]
    store.put("daily:MU", {"at": __import__("time").time(), "closes": [50.0 + i for i in range(120)]})
    monkeypatch.setenv("TIINGO_API_KEY", "k")
    got = c.get("/api/ticker/mu").json()                                # served from the stored closes, no call out
    assert got["symbol"] == "MU" and got["stats"]["last"] == 169.0 and got["why"] is None and got["monitors"] == []


BRIEF = {"date": "2026-12-14", "weekday": "Monday", "lines": [{"label": "Markets", "text": "S&P 500 +0.3%."}]}
SIGNALS = [{"title": "Fear and greed at 15: extreme fear", "detail": "", "kind": "gauge"}]
STORIES = [{"title": "Fed holds rates", "kind": "Central bank", "outlets": ["A", "B"], "tickers": [], "summary": ""}]


class FakeWriter:
    model = "test-model"

    def __init__(self, answer={"take": "Stocks rose while fear stayed extreme.", "watch": ["PPI on Tuesday."]}):
        self.calls, self.answer = 0, answer

    async def write(self, f):
        self.calls += 1
        return self.answer


def test_the_written_brief_is_rewritten_only_when_due(tmp_path):
    store, w = Store(tmp_path / "t.db"), FakeWriter()
    f = brief_ai.facts(BRIEF, SIGNALS, STORIES, [{"name": "Ukraine", "level": "High", "score": 80, "drivers": ["6 conflict headlines"]},
                                                 {"name": "Japan", "level": "Calm", "score": 10, "drivers": []}])
    assert f["countries_under_strain"] == [{"name": "Ukraine", "level": "High", "why": ["6 conflict headlines"]}]
    go = lambda facts, at: asyncio.run(brief_ai.refresh(store, w, facts, at, 4))  # noqa: E731
    assert go(f, NOW)["take"].startswith("Stocks rose") and w.calls == 1
    go(f, NOW + 3600); assert w.calls == 1                              # too soon
    go(f, NOW + 5 * 3600); assert w.calls == 1                          # late enough, but nothing changed
    f2 = brief_ai.facts(BRIEF, SIGNALS, [{**STORIES[0], "title": "Fed cuts rates"}], [])
    go(f2, NOW + 3600); assert w.calls == 1                             # changed, but too soon
    go(f2, NOW + 5 * 3600); assert w.calls == 2
    f3 = brief_ai.facts({**BRIEF, "date": "2026-12-15", "weekday": "Tuesday"}, SIGNALS, STORIES, [])
    go(f3, NOW + 5 * 3600 + 60); assert w.calls == 3                    # a new day is always due
    empty = brief_ai.facts({**BRIEF, "date": "2026-12-16", "lines": []}, [], [], [])
    go(empty, NOW + 9 * 3600); assert w.calls == 3                      # nothing on the page to write about


def test_a_failed_write_keeps_the_old_paragraph_and_stale_ones_are_hidden(tmp_path):
    store = Store(tmp_path / "t.db")
    f = brief_ai.facts(BRIEF, SIGNALS, STORIES, [])
    asyncio.run(brief_ai.refresh(store, FakeWriter(), f, NOW))
    f2 = brief_ai.facts(BRIEF, [], [{**STORIES[0], "title": "Something else"}], [])
    kept = asyncio.run(brief_ai.refresh(store, FakeWriter(answer=None), f2, NOW + 6 * 3600))
    assert kept["take"].startswith("Stocks rose") and kept["at"] == NOW
    assert brief_ai.current(store.get("brief_ai"), BRIEF, NOW + 3600)["watch"] == ["PPI on Tuesday."]
    assert brief_ai.current(store.get("brief_ai"), BRIEF, NOW + 19 * 3600) is None
    assert brief_ai.current(store.get("brief_ai"), {**BRIEF, "date": "2026-12-15", "weekday": "Tuesday"}, NOW + 3600) is None
    assert brief_ai.current(None, BRIEF, NOW) is None


def test_writer_uses_only_the_models_json_and_survives_a_refusal():
    w = brief_ai.Writer("test-model")
    reply = lambda stop, text: types.SimpleNamespace(stop_reason=stop, content=[types.SimpleNamespace(type="text", text=text)])  # noqa: E731
    seen = {}

    async def create(**kw):
        seen.update(kw)
        return reply("end_turn", '{"take": "  Stocks rose.\\n Fear stayed extreme. ", "watch": ["a", " ", "b", "c", "d"]}')
    w._client = types.SimpleNamespace(messages=types.SimpleNamespace(create=create))
    f = brief_ai.facts(BRIEF, SIGNALS, STORIES, [])
    out = asyncio.run(w.write(f))
    assert out == {"take": "Stocks rose. Fear stayed extreme.", "watch": ["a", "b", "c"]}
    assert seen["model"] == "test-model" and "Fed holds rates" in seen["messages"][0]["content"] and "only the facts given" in seen["system"]

    async def refused(**kw):
        return reply("refusal", "")
    w._client = types.SimpleNamespace(messages=types.SimpleNamespace(create=refused))
    assert asyncio.run(w.write(f)) is None


def test_brief_and_world_routes_carry_the_new_parts(tmp_path):
    import time
    store = Store(tmp_path / "t.db")
    now = time.time()
    store.add_news([{**item("Missiles hit Ukraine port", i=i), "published": now - 600 - i} for i in range(5)])
    c = TestClient(create_app(load_config(), store, background=False))
    assert c.get("/api/world").json()["risk"][0]["name"] == "Ukraine"
    assert c.get("/api/brief").json()["written"] is None
