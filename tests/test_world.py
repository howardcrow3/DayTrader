"""World events: each source's reader, the combined job, and the map API."""
import asyncio
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from dashboard import intel
from dashboard.app import create_app
from dashboard.config import load_config
from dashboard.db import Store
from dashboard.sources import world
from tests import fakes

ROW_KEYS = {"id", "layer", "title", "lat", "lon", "time", "severity", "url", "detail", "source"}


def test_quakes_grade_by_magnitude_and_drop_unfinished_rows():
    rows = {r["id"]: r for r in world.parse_quakes(fakes.quakes_json())}
    assert len(rows) == len(fakes.QUAKES)
    big = rows["quake:us7000a"]
    assert big["severity"] == 3 and big["title"].startswith("M7.1 ") and (big["lat"], big["lon"]) == (23.7, 121.9)
    assert "22 km deep" in big["detail"] and "tsunami" in big["detail"]
    assert rows["quake:us7000b"]["severity"] == 2 and rows["quake:us7000c"]["severity"] == 1
    assert world.parse_quakes({}) == []


def test_eonet_keeps_the_latest_position_and_only_mapped_categories():
    rows = {r["title"]: r for r in world.parse_eonet(fakes.eonet_json())}
    assert set(rows) == {"Tropical Cyclone Mara", "Ridge Fire, California", "Mount Etna Volcano, Italy", "Savanna fire, Northern Territory"}
    storm = rows["Tropical Cyclone Mara"]
    assert (storm["lat"], storm["lon"]) == (15.2, 126.5) and storm["severity"] == 3 and storm["detail"] == "100 kts"
    assert rows["Ridge Fire, California"]["severity"] == 2 and rows["Savanna fire, Northern Territory"]["severity"] == 1
    assert rows["Mount Etna Volcano, Italy"]["layer"] == "volcano" and rows["Mount Etna Volcano, Italy"]["detail"] == ""


def test_gdacs_keeps_orange_and_red_and_reads_namespaced_tags():
    rows = world.parse_gdacs(fakes.gdacs_rss())
    assert [r["severity"] for r in rows] == [3, 2, 2] and all(r["layer"] == "alert" for r in rows)
    red = rows[0]
    assert red["id"] == "gdacs:TC1001" and (red["lat"], red["lon"]) == (15.2, 126.5)
    assert red["detail"] == "Red alert, Tropical cyclone, Philippines" and abs(red["time"] - (time.time() - 4 * 3600)) < 120
    assert "eventid=1001" in red["url"]


def test_gdacs_falls_back_to_the_georss_point():
    xml = ('<rss xmlns:g="http://www.gdacs.org" xmlns:georss="http://www.georss.org/georss"><channel><item><title>T</title>'
           '<pubDate>Sat, 12 Dec 2026 10:00:00 GMT</pubDate><g:alertlevel>Red</g:alertlevel><georss:point>-8.5 115.2</georss:point>'
           '</item><item><title>No place</title><pubDate>Sat, 12 Dec 2026 10:00:00 GMT</pubDate><g:alertlevel>Red</g:alertlevel></item></channel></rss>')
    [row] = world.parse_gdacs(xml)
    assert (row["lat"], row["lon"]) == (-8.5, 115.2) and row["time"] == 1797069600.0


def test_nws_places_alerts_by_outline_and_skips_those_without_one():
    rows = {r["title"]: r for r in world.parse_nws(fakes.nws_json())}
    assert set(rows) == {"Tornado Warning", "Severe Thunderstorm Warning", "Flash Flood Warning"}
    tornado = rows["Tornado Warning"]
    assert tornado["severity"] == 3 and (tornado["lat"], tornado["lon"]) == pytest.approx((35.35, -97.4))
    assert tornado["expires"] > time.time() and tornado["detail"] == "Moore, OK; Norman, OK"


def test_center_handles_multipolygons_and_nothing():
    multi = {"type": "MultiPolygon", "coordinates": [[[[0, 0], [2, 0], [2, 2], [0, 0]]], [[[10, 10], [12, 12], [10, 12], [10, 10]]]]}
    assert world._center(multi) == (6.0, 6.0)
    assert world._center(None) is None and world._center({"type": "Polygon", "coordinates": []}) is None


def test_every_source_returns_the_same_row_shape():
    rows = (world.parse_quakes(fakes.quakes_json()) + world.parse_eonet(fakes.eonet_json())
            + world.parse_gdacs(fakes.gdacs_rss()) + world.parse_nws(fakes.nws_json()))
    for r in rows:
        assert ROW_KEYS <= set(r) and r["layer"] in world.LAYERS and r["severity"] in (1, 2, 3)
        assert -90 <= r["lat"] <= 90 and -180 <= r["lon"] <= 180 and isinstance(r["time"], float)


def test_trim_keeps_the_most_severe_then_newest():
    rows = [{"severity": 1, "time": 9.0}, {"severity": 3, "time": 1.0}, {"severity": 2, "time": 5.0}, {"severity": 3, "time": 2.0}]
    assert world.trim(rows, 3) == [{"severity": 3, "time": 2.0}, {"severity": 3, "time": 1.0}, {"severity": 2, "time": 5.0}]


def _run_world(tmp_path, monkeypatch, handler=fakes.handler):
    monkeypatch.setattr(intel.net, "client", lambda timeout=20.0: httpx.AsyncClient(
        transport=httpx.MockTransport(handler), timeout=timeout, follow_redirects=True))
    cfg, store = load_config(), Store(tmp_path / "t.db")
    runner = intel.Intel(cfg, store)
    asyncio.run(runner.run(next(j for j in runner.jobs if j.name == "world")))
    return cfg, store, runner


def test_world_job_and_api(tmp_path, monkeypatch):
    cfg, store, runner = _run_world(tmp_path, monkeypatch)
    data = runner.data("world")
    assert data["counts"] == {"USGS": 6, "NASA EONET": 4, "GDACS": 3, "NWS": 3, "adsb.lol": 2} and data["errors"] == {}
    assert data["events"] == sorted(data["events"], key=lambda r: -r["time"])
    api = TestClient(create_app(cfg, store, background=False))
    body = api.get("/api/world").json()
    titles = {e["title"] for e in body["events"]}
    assert "Flash Flood Warning" not in titles  # expired, so it is not shown
    assert "Orange drought alert in Southern Africa" not in titles  # older than a week
    assert len(body["events"]) == 16 and body["layers"]["quake"] == "Earthquakes" and body["age"] < 60
    day = api.get("/api/world?hours=24").json()["events"]
    assert {e["title"] for e in day} >= {"Tornado Warning", "Tropical Cyclone Mara"} and len(day) < 14
    assert "world" in [j["name"] for j in api.get("/api/health").json()["jobs"]]


def test_world_job_survives_dead_sources_and_fails_only_when_all_are_dead(tmp_path, monkeypatch):
    def some_dead(request):
        if request.url.host in ("www.gdacs.org", "api.weather.gov"):
            return httpx.Response(503)
        return fakes.handler(request)

    _, _, runner = _run_world(tmp_path, monkeypatch, some_dead)
    data = runner.data("world")
    assert set(data["counts"]) == {"USGS", "NASA EONET", "adsb.lol"} and set(data["errors"]) == {"GDACS", "NWS"}
    assert runner.meta["world"]["ok"] is True
    _, _, dead = _run_world(tmp_path / "..", monkeypatch, lambda r: httpx.Response(503))
    assert dead.meta["world"]["ok"] is False


def test_api_world_is_empty_but_well_formed_before_the_first_run(tmp_path):
    body = TestClient(create_app(load_config(), Store(tmp_path / "t.db"), background=False)).get("/api/world").json()
    assert body["events"] == [] and body["age"] is None and "quake" in body["layers"]
