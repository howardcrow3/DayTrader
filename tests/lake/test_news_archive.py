import json
import sqlite3

import pytest

pd = pytest.importorskip("pandas")  # the lake shares the lab's deps (lab/requirements.txt)
pytest.importorskip("pyarrow")

from dashboard.db import Store as DashStore
from lab.store import Store
from lake import news

CFG = {"overlap_seconds": 600, "remember_days": 14, "default_licence": "personal",
       "licence": {"Federal Reserve": "open", "ECB": "attribution"}}


def item(i, source="CNBC Top News", published=1_000_000.0):
    return {"id": f"id{i}", "source": source, "title": f"Headline {i}", "link": f"https://x.test/{i}",
            "summary": "s", "published": published, "topics": ["Markets"], "tickers": ["AAPL"]}


@pytest.fixture
def dash(tmp_path):
    return DashStore(tmp_path / "dashboard.db")


def test_dashboard_records_first_seen(dash, monkeypatch):
    monkeypatch.setattr("time.time", lambda: 2_000_000.0)
    dash.add_news([item(1)])
    assert dash.list_news()[0]["first_seen"] == 2_000_000.0


def test_old_database_gains_first_seen_column(tmp_path):
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.executescript("CREATE TABLE news (id TEXT PRIMARY KEY, source TEXT NOT NULL, title TEXT NOT NULL, link TEXT,"
                       " summary TEXT, published REAL NOT NULL, topics TEXT NOT NULL DEFAULT '[]',"
                       " tickers TEXT NOT NULL DEFAULT '[]');"
                       "INSERT INTO news VALUES ('a','S','T','l','s',5,'[]','[]');")
    conn.commit()
    conn.close()
    s = DashStore(db)
    assert s.list_news()[0]["first_seen"] is None
    s.add_news([item(2)])
    assert s.list_news(limit=5)[0]["first_seen"] is not None


def test_archive_writes_new_rows_once_with_point_in_time_fields(dash, tmp_path, monkeypatch):
    lake = Store(tmp_path / "lake")
    monkeypatch.setattr("time.time", lambda: 1_000_500.0)
    # published 1,000,000 but first stored at 1,000,500: known_at is the later one
    dash.add_news([item(1), item(2, source="Federal Reserve")])
    dash.put("story_members", {"id1": "story-9"})
    assert news.archive(lake, tmp_path / "dashboard.db", CFG, now=1_000_600.0) == 2
    # nothing new: a second run writes nothing
    assert news.archive(lake, tmp_path / "dashboard.db", CFG, now=1_000_700.0) == 0
    monkeypatch.setattr("time.time", lambda: 1_003_000.0)
    dash.add_news([item(3, source="ECB")])
    assert news.archive(lake, tmp_path / "dashboard.db", CFG, now=1_003_100.0) == 1

    df = news.load(lake)
    assert sorted(df["id"]) == ["id1", "id2", "id3"]
    one = df.set_index("id").loc["id1"]
    assert one["known_at"] == pd.Timestamp(1_000_500.0, unit="s", tz="UTC")
    assert one["event_time"] == pd.Timestamp(1_000_000.0, unit="s", tz="UTC")
    assert one["known_at_from"] == "first_seen"
    assert one["story_id"] == "story-9"
    assert list(one["tickers"]) == ["AAPL"]
    lic = dict(zip(df["id"], df["licence"]))
    assert lic == {"id1": "personal", "id2": "open", "id3": "attribution"}
    # as-of view: only what was known by then
    assert sorted(news.load(lake, known_by=pd.Timestamp(1_001_000.0, unit="s", tz="UTC"))["id"]) == ["id1", "id2"]
    assert list(news.load(lake, licences={"open"})["id"]) == ["id2"]


def test_pruned_then_refetched_item_is_not_archived_twice(dash, tmp_path, monkeypatch):
    lake = Store(tmp_path / "lake")
    monkeypatch.setattr("time.time", lambda: 1_000_000.0)
    dash.add_news([item(1)])
    assert news.archive(lake, tmp_path / "dashboard.db", CFG, now=1_000_100.0) == 1
    dash.conn.execute("DELETE FROM news")  # the dashboard prunes it
    dash.conn.commit()
    monkeypatch.setattr("time.time", lambda: 1_200_000.0)
    dash.add_news([item(1)])               # and the feed serves it again
    assert news.archive(lake, tmp_path / "dashboard.db", CFG, now=1_200_100.0) == 0
    assert len(news.load(lake)) == 1


def test_rows_from_before_first_seen_use_published(tmp_path):
    rows = [{"id": "a", "source": "S", "title": "T", "link": "", "summary": "", "published": 50.0,
             "topics": "[]", "tickers": "[]", "first_seen": None}]
    df = news.to_frame(rows, {}, CFG, now=100.0)
    assert df.loc[0, "known_at"] == pd.Timestamp(50.0, unit="s", tz="UTC")
    assert df.loc[0, "known_at_from"] == "published"


def test_parts_are_split_by_month_of_known_at(dash, tmp_path, monkeypatch):
    lake = Store(tmp_path / "lake")
    jan31 = pd.Timestamp("2027-01-31T23:00Z").timestamp()
    feb1 = pd.Timestamp("2027-02-01T01:00Z").timestamp()
    monkeypatch.setattr("time.time", lambda: jan31)
    dash.add_news([item(1, published=jan31 - 60)])
    monkeypatch.setattr("time.time", lambda: feb1)
    dash.add_news([item(2, published=feb1 - 60)])
    news.archive(lake, tmp_path / "dashboard.db", CFG, now=feb1 + 60)
    keys = lake.keys(news.TABLE + "/")
    assert any("year=2027/month=01" in k for k in keys) and any("year=2027/month=02" in k for k in keys)


def test_missing_database_is_an_error(tmp_path):
    with pytest.raises(FileNotFoundError):
        news.archive(Store(tmp_path / "lake"), tmp_path / "nope.db", CFG)


def test_lake_config_licences_are_valid():
    from lake.settings import LICENCES, load
    cfg = load().raw["news"]
    assert cfg["default_licence"] in LICENCES
    assert set(cfg["licence"].values()) <= set(LICENCES)
