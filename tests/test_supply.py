"""Energy prices, shipping chokepoints and the military aircraft layer."""
import asyncio

import httpx
import pytest

from dashboard import intel, risk, signals
from dashboard.sources import supply
from tests import fakes

NOW = 1_800_000_000.0


def test_chokepoints_compare_the_last_week_with_the_four_before():
    data = supply.parse_chokepoints(fakes.chokepoints_json())
    rows = {r["name"]: r for r in data["rows"]}
    assert list(rows) == ["Suez Canal", "Panama Canal"] and data["as_of"] == "2026-12-10"      # too few days: left out
    suez = rows["Suez Canal"]
    assert (suez["ships_7d"], suez["usual"], suez["change_pct"], suez["state"], suez["latest"]) == (30.0, 60.0, -50.0, "disrupted", 30)
    assert suez["tankers_7d"] == 10.0 and len(suez["series"]) == 35 and suez["series"][-1] == 30 and suez["series"][0] == 60
    assert rows["Panama Canal"]["state"] == "normal" and abs(rows["Panama Canal"]["change_pct"]) < 3


def test_chokepoints_say_so_when_the_table_refuses_or_is_empty():
    with pytest.raises(ValueError, match="refused"):
        supply.parse_chokepoints({"error": {"code": 400, "message": "Invalid query"}})
    with pytest.raises(ValueError, match="no usable"):
        supply.parse_chokepoints({"features": []})
    assert supply._day("2026-12-10T00:00:00Z") == "2026-12-10" and supply._day("soon") is None and supply._day(None) is None


def test_a_busy_portwatch_is_asked_again_in_minutes_not_an_hour(tmp_path, monkeypatch):
    """Seen live 2026-12-28: the quota is per minute and shared by every PortWatch user, but we waited an hour between tries."""
    from dashboard.db import Store
    refusal = {"error": {"code": 429, "message": "Unable to perform query. Too many requests.", "details": [
        "API calls quota exceeded (7848 request units)! maximum allowed request units (6000) per Minute. Retry after 60 sec."]}}
    monkeypatch.setattr(intel.net, "client", lambda timeout=20.0: httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=refusal))))
    runner = intel.Intel({}, Store(tmp_path / "t.db"))
    job = next(j for j in runner.jobs if j.name == "shipping")
    asyncio.run(runner.run(job))
    m = runner.meta["shipping"]
    assert m["ok"] is False and "429" in m["error"] and "Retry after 60 sec" in m["error"]
    assert abs(m["retry_at"] - m["error_at"] - 120) < 1


def test_shipping_is_only_queried_when_the_table_has_changed(tmp_path, monkeypatch):
    """The table changes about weekly. Its description is served from a cache even while queries are refused, so it can
    say that what we hold is still the latest. Only a run that began well after the last edit counts as holding it."""
    import time
    from dashboard.db import Store
    asked, state = [], {"edited": time.time() - 5 * 86400, "refuse": False}

    def answer(request):
        if not request.url.path.endswith("/query"):
            return httpx.Response(200, json={"editingInfo": {"dataLastEditDate": state["edited"] * 1000}} if state["edited"] else {})
        asked.append(dict(request.url.params))
        return httpx.Response(200, json={"error": {"code": 429, "message": "Too many requests."}} if state["refuse"] else fakes.chokepoints_json())

    monkeypatch.setattr(intel.net, "client", lambda timeout=20.0: httpx.AsyncClient(transport=httpx.MockTransport(answer)))
    runner = intel.Intel({}, Store(tmp_path / "t.db"))
    job = next(j for j in runner.jobs if j.name == "shipping")
    run = lambda: asyncio.run(runner.run(job)) or runner.meta["shipping"]["ok"]
    assert run() and len(asked) == 1 and asked[0]["cacheHint"] == "true"      # nothing held yet
    held = runner.data("shipping")
    state["refuse"] = True
    assert run() and len(asked) == 1 and runner.data("shipping") == held      # unchanged: no query to be refused
    state["edited"] = time.time() - 60
    assert not run() and len(asked) == 2                                      # new data we do not have is still a failure
    state["edited"] = None
    assert not run() and len(asked) == 3                                      # and so is not knowing


def test_military_layer_keeps_only_aircraft_in_the_air_with_a_fresh_position():
    rows = supply.parse_military(fakes.military_json(), NOW)
    assert [r["title"] for r in rows] == ["RCH421 (C17)", "ZZ330 (A332)"]
    c17 = rows[0]
    assert (c17["layer"], c17["severity"], c17["detail"], c17["expires"]) == ("military", 1, "31,000 ft, 452 kt", NOW + 3600)
    assert c17["url"].endswith("icao=ae1234") and rows[1]["detail"] == "18,000 ft"
    assert supply.parse_military({}) == []


def test_aircraft_are_routine_so_they_raise_neither_risk_nor_signals():
    planes = [{**r, "severity": 3, "title": "Flight over Ukraine"} for r in supply.parse_military(fakes.military_json(), NOW)]
    assert risk.build([], planes, [], NOW) == []
    assert signals.world_signals(planes, [], NOW) == []


def test_energy_prices_change_by_date_and_carry_the_brent_wti_gap():
    import datetime as dt
    days = [(dt.date(2026, 1, 1) + dt.timedelta(days=i)).isoformat() for i in range(400)]
    series = {"DCOILBRENTEU": [(d, 80.0 + (10.0 if i >= 395 else 0.0)) for i, d in enumerate(days)],
              "DCOILWTICO": [(d, 76.0) for d in days],
              "GASREGW": [(d, 3.0 + i / 1000) for i, d in enumerate(days) if i % 7 == 0],     # weekly
              "DHHNGSP": [(days[-1], 2.5)]}                                                    # one point: nothing to compare
    out = intel.build_energy(series)
    rows = {r["id"]: r for r in out["rows"]}
    assert set(rows) == {"DCOILBRENTEU", "DCOILWTICO", "GASREGW"}
    assert rows["DCOILBRENTEU"]["chg_1w"] == 12.5 and rows["DCOILBRENTEU"]["chg_1y"] == 12.5 and rows["DCOILWTICO"]["chg_1w"] == 0.0
    assert rows["GASREGW"]["chg_1m"] is not None and rows["GASREGW"]["chg_1m"] > 0
    assert out["brent_wti"]["latest"] == 14.0 and out["brent_wti"]["month_ago"] == 4.0 and out["as_of"] == days[-1]
    with pytest.raises(ValueError):
        intel.build_energy({})


def test_supply_signals_speak_for_a_blocked_strait_and_a_jumping_price():
    shipping = supply.parse_chokepoints(fakes.chokepoints_json())
    energy = {"rows": [{"id": "DCOILBRENTEU", "label": "Brent crude", "unit": "$/barrel", "price": 90.0, "date": "2026-12-10", "chg_1w": 12.5},
                       {"id": "DCOILWTICO", "label": "WTI crude", "unit": "$/barrel", "price": 76.0, "date": "2026-12-10", "chg_1w": 1.0},
                       {"id": "X", "label": "No data", "unit": "", "price": 1.0, "date": "2026-12-10", "chg_1w": None}]}
    got = {s["id"]: s for s in signals.supply_signals(shipping, energy)}
    assert set(got) == {"supply:ship:Suez Canal", "supply:energy:DCOILBRENTEU"}
    assert got["supply:ship:Suez Canal"]["title"] == "Suez Canal: ship traffic is 50% below usual" and got["supply:ship:Suez Canal"]["tone"] == "down"
    assert got["supply:energy:DCOILBRENTEU"]["title"] == "Brent crude is +12% in a week"
    assert signals.supply_signals(None, None) == []


def test_energy_and_shipping_jobs_run_against_the_stand_in_internet(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from dashboard.app import create_app
    from dashboard.config import load_config
    from dashboard.db import Store
    monkeypatch.setattr(intel.net, "client", fakes.client)
    cfg, store = load_config(), Store(tmp_path / "t.db")
    runner = intel.Intel(cfg, store)
    for name in ("energy", "shipping"):
        asyncio.run(runner.run(next(j for j in runner.jobs if j.name == name)))
        assert runner.meta[name]["ok"], runner.meta[name]
    assert len(runner.data("energy")["rows"]) == len(intel.ENERGY) and runner.data("shipping")["rows"][0]["name"] == "Suez Canal"
    body = TestClient(create_app(cfg, store, background=False)).get("/api/intel").json()
    assert body["energy"]["brent_wti"] is not None and body["shipping"]["rows"][0]["state"] == "disrupted"
