"""Countries named in headlines, for the map's news layer."""
import json
import pathlib
import time

import pytest
from fastapi.testclient import TestClient

from dashboard import geo
from dashboard.app import create_app
from dashboard.config import load_config
from dashboard.db import Store

NOW = 1_800_000_000.0


def item(title, hours_ago, n=0):
    return {"id": f"{title}-{hours_ago}-{n}", "source": "Wire", "title": title, "link": f"https://example.com/{n}", "summary": "",
            "published": NOW - hours_ago * 3600, "topics": [], "tickers": []}


@pytest.mark.parametrize("text, names", [
    ("China trims tariffs as Beijing eyes talks with Tokyo", {"China", "Japan"}),
    ("Chinese chipmakers rally", {"China"}),
    ("Bank of Japan holds; yen slides", {"Japan"}),
    ("UK inflation cools, FTSE climbs", {"United Kingdom"}),
    ("U.K. gilts sell off", {"United Kingdom"}),
    ("Thanksgiving turkey prices fall", set()),            # the bird
    ("Turkey's central bank cuts rates", {"Turkey"}),
    ("Chad Smith joins the board of Georgia Power", set()),  # a first name and a US state
    ("Michael Jordan sells stake", set()),
    ("South Korea and North Korea trade warnings", {"South Korea", "North Korea"}),
    ("Korean exports jump", {"South Korea"}),
    ("Ukraine-Russia talks stall", set()),                 # hyphenated compounds are left alone
    ("Ukraine and Russia agree to talks", {"Ukraine", "Russia"}),
    ("Indiana lawmakers back plant", set()),               # no match inside a longer word
    ("TSMC lifts outlook; Samsung follows", {"Taiwan", "South Korea"}),
    ("Fed holds rates; Wall Street rallies", set()),       # the United States is left out on purpose
    ("", set()),
])
def test_countries_in(text, names):
    by_id = {cid: name for cid, name, _, _ in geo.COUNTRIES}
    assert {by_id[c] for c in geo.countries_in(text)} == names


def test_table_has_unique_ids_and_places_on_earth():
    ids = [c[0] for c in geo.COUNTRIES]
    assert len(ids) == len(set(ids)) and "840" not in ids
    for cid, name, (lat, lon), names in geo.COUNTRIES:
        assert len(cid) == 3 and cid.isdigit() and name and names
        assert -60 <= lat <= 80 and -180 <= lon <= 180


def test_every_id_exists_in_the_bundled_outlines():
    atlas = pathlib.Path(__file__).parent.parent / "web/node_modules/world-atlas/countries-110m.json"
    if not atlas.exists():
        pytest.skip("the page's packages are not installed")
    known = {g.get("id"): g["properties"]["name"] for g in json.loads(atlas.read_text())["objects"]["countries"]["geometries"]}
    missing = [(cid, name) for cid, name, _, _ in geo.COUNTRIES if cid not in known]
    assert missing == []


def test_news_heat_counts_recent_headlines_against_the_usual_volume():
    items = ([item("China cuts rates", h, h) for h in (1, 3, 5, 20)]                     # 4 in the last day
             + [item("China factory data", 30 + 12 * k, 100 + k) for k in range(12)]     # 2 a day for 6 days before
             + [item("Peru copper strike widens", 2, 300)]                               # new: never mentioned before
             + [item("Japan holds rates", 100, 400)]                                     # only old news
             + [item("Brazil votes", -5, 500)])                                          # a feed with a wrong clock
    rows = {r["name"]: r for r in geo.news_heat(items, NOW)}
    assert set(rows) == {"China", "Peru"}
    china = rows["China"]
    assert china["count"] == 4 and china["usual"] == pytest.approx(2.0, abs=0.3) and china["ratio"] == pytest.approx(2.0, abs=0.3)
    assert [h["title"] for h in china["headlines"]] == ["China cuts rates"] * 4
    assert china["headlines"][0]["published"] > china["headlines"][-1]["published"]
    assert rows["Peru"]["count"] == 1 and rows["Peru"]["ratio"] is None
    assert list(rows) == ["China", "Peru"]  # most-mentioned first


def test_news_heat_with_no_history_or_no_news():
    assert geo.news_heat([], NOW) == []
    [row] = geo.news_heat([item("Iran talks resume", 1)], NOW)
    assert row["count"] == 1 and row["usual"] == 0 and row["ratio"] is None


def test_headline_naming_two_countries_counts_for_both_and_caps_headlines():
    items = [item("India and Pakistan reopen border trade", h, h) for h in range(1, 9)]
    rows = geo.news_heat(items, NOW)
    assert [(r["name"], r["count"], len(r["headlines"])) for r in rows] == [("India", 8, 5), ("Pakistan", 8, 5)]


def test_api_world_carries_countries(tmp_path):
    store = Store(tmp_path / "t.db")
    now = time.time()
    store.add_news([{"id": "a", "source": "Wire", "title": "Germany approves budget", "link": "https://example.com/a", "summary": "",
                     "published": now - 600, "topics": [], "tickers": []}])
    body = TestClient(create_app(load_config(), store, background=False)).get("/api/world").json()
    assert [(c["name"], c["id"], c["count"]) for c in body["countries"]] == [("Germany", "276", 1)]
    assert body["countries"][0]["headlines"][0]["link"] == "https://example.com/a"
