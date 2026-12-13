"""Monitors, the alerts they raise, and the read-only API."""
import pytest
from fastapi.testclient import TestClient

from dashboard import monitors
from dashboard.app import create_app
from dashboard.config import load_config
from dashboard.db import Store

NOW = 1_800_000_000.0


def story(sid, title, last=NOW - 600, outlets=("CNBC Markets", "WSJ Markets")):
    return {"id": sid, "title": title, "summary": "", "last": last, "first": last, "outlets": list(outlets), "articles": [], "tickers": []}


def test_validate_explains_what_is_wrong():
    for raw, words in [({"kind": "nope"}, "unknown kind"), ({"kind": "price", "symbol": "not a ticker", "op": "above", "value": 1}, "ticker"),
                       ({"kind": "price", "symbol": "MU", "op": "sideways", "value": 1}, "above or below"),
                       ({"kind": "price", "symbol": "MU", "op": "above", "value": "lots"}, "number"),
                       ({"kind": "move", "symbol": "MU", "value": 500}, "between"),
                       ({"kind": "keyword", "words": " , x"}, "at least one word"),
                       ({"kind": "signal", "value": 70, "only": "gossip"}, "unknown kind of signal")]:
        with pytest.raises(ValueError, match=words):
            monitors.validate(raw)
    m = monitors.validate({"kind": "price", "symbol": " mu ", "op": "above", "value": "120.5"}, NOW)
    assert (m["symbol"], m["value"], m["label"]) == ("MU", 120.5, "MU above 120.5")
    assert monitors.validate({"kind": "keyword", "words": "Tariffs, rate cut ,tariffs"})["words"] == ["tariffs", "rate cut"]
    assert monitors.validate({"kind": "signal"})["label"] == "Signals of strength 70 or more"


def test_a_price_monitor_fires_on_the_crossing_and_again_only_after_it_resets(tmp_path):
    store = Store(tmp_path / "t.db")
    monitors.add(store, {"kind": "price", "symbol": "MU", "op": "above", "value": 120}, NOW)
    assert monitors.symbols(store) == ["MU"]
    price = lambda p, **kw: store.put("quotes", {"MU": {"price": p, **kw}})  # noqa: E731
    assert monitors.evaluate(store, [], NOW) == []                      # no quote yet
    price(119); assert monitors.evaluate(store, [], NOW + 60) == []
    price(121)
    got = monitors.evaluate(store, [], NOW + 120)
    assert [a["title"] for a in got] == ["MU is above 120"] and got[0]["symbol"] == "MU" and not got[0]["seen"]
    price(125); assert monitors.evaluate(store, [], NOW + 180) == []    # still above: said once
    price(118); assert monitors.evaluate(store, [], NOW + 240) == []
    price(130, stale=True); assert monitors.evaluate(store, [], NOW + 300) == []   # an old price proves nothing
    price(130); assert len(monitors.evaluate(store, [], NOW + 360)) == 1
    assert len(store.get("alerts")) == 2 and store.get("alerts")[0]["at"] == NOW + 360   # newest first


def test_a_move_monitor_fires_once_a_day(tmp_path):
    store = Store(tmp_path / "t.db")
    monitors.add(store, {"kind": "move", "symbol": "TSLA", "value": 5}, NOW)
    store.put("quotes", {"TSLA": {"price": 300.0, "change_pct": -4.0}})
    assert monitors.evaluate(store, [], NOW) == []
    store.put("quotes", {"TSLA": {"price": 290.0, "change_pct": -7.2}})
    assert [a["title"] for a in monitors.evaluate(store, [], NOW + 60)] == ["TSLA is -7.2% today"]
    assert monitors.evaluate(store, [], NOW + 120) == []
    assert len(monitors.evaluate(store, [], NOW + 86400)) == 1


def test_a_keyword_monitor_fires_once_per_story_and_matches_whole_words(tmp_path):
    store = Store(tmp_path / "t.db")
    monitors.add(store, {"kind": "keyword", "words": "tariff, rate cut"}, NOW)
    store.put("stories", [story("s1", "White House weighs a new tariff on chips"), story("s2", "Fed officials debate a rate cut"),
                          story("s3", "Tariffed goods pile up at ports"), story("s4", "Old tariff story", last=NOW - 86400)])
    got = monitors.evaluate(store, [], NOW)
    assert {a["story_id"] for a in got} == {"s1", "s2"} and 'Matches "tariff"' in next(a for a in got if a["story_id"] == "s1")["detail"]
    assert monitors.evaluate(store, [], NOW + 60) == []
    store.put("stories", store.get("stories") + [story("s5", "Tariff talks resume", last=NOW + 100)])
    assert [a["story_id"] for a in monitors.evaluate(store, [], NOW + 120)] == ["s5"]


def test_a_signal_monitor_learns_the_board_then_reports_what_is_new(tmp_path):
    store = Store(tmp_path / "t.db")
    monitors.add(store, {"kind": "signal", "value": 70, "only": "converge"}, NOW)
    sig = lambda i, score, kind="converge": {"id": i, "kind": kind, "score": score, "title": f"signal {i}", "detail": "", "symbol": "MU"}  # noqa: E731
    assert monitors.evaluate(store, [sig("a", 80)], NOW) == []
    got = monitors.evaluate(store, [sig("a", 80), sig("b", 75), sig("c", 60), sig("d", 90, "gauge")], NOW + 60)
    assert [a["title"] for a in got] == ["signal b"]
    assert monitors.evaluate(store, [sig("b", 75)], NOW + 120) == []


def test_monitors_cannot_be_duplicated_or_pile_up_and_removal_forgets_state(tmp_path):
    store = Store(tmp_path / "t.db")
    m = monitors.add(store, {"kind": "move", "symbol": "MU", "value": 3}, NOW)
    with pytest.raises(ValueError, match="already exists"):
        monitors.add(store, {"kind": "move", "symbol": "mu", "value": 3.0}, NOW + 5)
    store.put("quotes", {"MU": {"price": 1.0, "change_pct": 9.0}})
    monitors.evaluate(store, [], NOW)
    assert m["id"] in store.get("monitor_state")
    assert monitors.remove(store, m["id"]) and not monitors.remove(store, m["id"]) and m["id"] not in store.get("monitor_state")
    assert monitors.mark_seen(store) == 1 and monitors.mark_seen(store) == 0
    for i in range(monitors.MAX_MONITORS):
        monitors.add(store, {"kind": "move", "symbol": "MU", "value": 1 + i / 10}, NOW)
    with pytest.raises(ValueError, match="room for"):
        monitors.add(store, {"kind": "keyword", "words": "oil"}, NOW)


@pytest.fixture
def client(tmp_path):
    store = Store(tmp_path / "t.db")
    store.put("quotes", {"MU": {"symbol": "MU", "price": 130.0, "change_pct": 6.0, "prev_close": 122.6, "points": [[1, 2]]}})
    store.put("stories", [{**story("s1", "Micron beats estimates", last=__import__("time").time() - 60), "kind": "Earnings", "tier": 2, "tickers": ["MU"], "topics": [], "count": 2}])
    return TestClient(create_app(load_config(), store, background=False)), store


def test_monitor_routes(client):
    c, store = client
    assert c.get("/api/monitors").json()["monitors"] == []
    assert c.post("/api/monitors", json={"kind": "price", "symbol": "MU", "op": "sideways", "value": 1}).status_code == 400
    assert c.post("/api/monitors", json=["nope"]).status_code == 400
    made = c.post("/api/monitors", json={"kind": "price", "symbol": "MU", "op": "above", "value": 120}).json()
    c.post("/api/monitors", json={"kind": "keyword", "words": "micron"})
    data = c.get("/api/monitors").json()
    assert len(data["monitors"]) == 2 and data["unseen"] == 2           # both reported straight away
    assert {a["title"] for a in data["alerts"]} == {"MU is above 120", "Micron beats estimates"}
    assert c.post("/api/alerts/seen").json() == {"marked": 2} and c.get("/api/monitors").json()["unseen"] == 0
    assert c.delete(f"/api/monitors/{made['id']}").status_code == 200 and c.delete(f"/api/monitors/{made['id']}").status_code == 404
    c.post("/api/alerts/clear")
    assert c.get("/api/monitors").json()["alerts"] == []


def test_read_only_api_is_off_without_a_token_and_checks_it(client, monkeypatch):
    c, store = client
    monkeypatch.delenv("API_TOKEN", raising=False)
    assert c.get("/api/v1/summary").status_code == 503
    monkeypatch.setenv("API_TOKEN", "short")
    assert c.get("/api/v1/summary").status_code == 503                  # too short to be a secret
    monkeypatch.setenv("API_TOKEN", "a-long-enough-token-1234")
    assert c.get("/api/v1/summary").status_code == 401
    assert c.get("/api/v1/summary", headers={"Authorization": "Bearer wrong"}).status_code == 401
    ok = {"Authorization": "Bearer a-long-enough-token-1234"}
    assert c.get("/api/v1", headers=ok).json()["version"] == 1
    s = c.get("/api/v1/summary", headers=ok).json()
    assert {"headline", "lines", "markets", "signals", "stories"} <= set(s) and s["stories"][0]["kind"] == "Earnings"
    q = c.get("/api/v1/quotes?symbols=mu,zzzz", headers={"X-API-Key": "a-long-enough-token-1234"}).json()
    assert q["quotes"]["MU"]["price"] == 130.0 and "points" not in q["quotes"]["MU"] and q["unknown"] == ["ZZZZ"]
    assert c.get("/api/v1/stories?kind=earnings&ticker=mu", headers=ok).json()["stories"][0]["id"] == "s1"
    assert c.get("/api/v1/stories?kind=deal", headers=ok).json()["stories"] == []
    for path in ("/markets", "/signals", "/brief", "/alerts", "/calendar"):
        assert c.get("/api/v1" + path, headers=ok).status_code == 200, path
    assert c.post("/api/v1/summary", headers=ok).status_code == 405     # read-only
