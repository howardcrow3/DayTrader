"""The status link the daily repair check reads: token only, and it shows what a broken source really sent."""
import asyncio

import httpx
from fastapi.testclient import TestClient

from dashboard import net, refresh
from dashboard.app import create_app
from dashboard.config import load_config
from dashboard.db import Store

PAGE = "<html><head><title>Survey</title></head><body>" + "x" * 9000 + "<table><tr><td>Bullish 40% k3y-abcdefgh</td></tr></table></body></html>"


def fake_client(**_):
    return net.Client(transport=httpx.MockTransport(lambda req: httpx.Response(200, html=PAGE)))


async def job():
    async with fake_client() as c:
        for i in range(5):
            await c.get(f"https://example.com/p{i}?api_key=k3y-abcdefgh")
    raise ValueError("no survey rows")


def test_a_failing_feed_is_served_with_what_it_sent_and_no_keys(tmp_path, monkeypatch):
    monkeypatch.setenv("SOME_API_KEY", "k3y-abcdefgh")
    monkeypatch.delenv("LAB_API_TOKEN", raising=False)
    store = Store(tmp_path / "t.db")
    app = create_app(load_config(), store, background=False)
    it = app.state.intel
    aaii = next(j for j in it.jobs if j.name == "aaii")
    aaii.fn = job
    asyncio.run(it.run(aaii))
    api = TestClient(app)
    assert api.get("/api/feeds").status_code == 403            # no token configured: nobody gets in
    monkeypatch.setenv("LAB_API_TOKEN", "s3cret")
    assert api.get("/api/feeds", headers={"X-Lab-Token": "wrong"}).status_code == 403
    r = api.get("/api/feeds", headers={"X-Lab-Token": "s3cret"})
    row = next(f for f in r.json()["feeds"] if f["name"] == "aaii")
    assert row["state"] == "failing" and row["fails"] == 1 and "no survey rows" in row["error"]
    answers = row["sample"]["answers"]
    assert [a["url"] for a in answers] == [f"https://example.com/p{i}" for i in (2, 3, 4)]
    assert answers[0]["title"] == "Survey" and answers[0]["tables"] == 1 and answers[0]["body"].startswith("<table>")
    assert "k3y-abcdefgh" not in r.text and "***" in answers[0]["body"]
    assert "sample" not in next(f for f in r.json()["feeds"] if f["state"] != "failing")
    assert api.post("/api/feeds").status_code == 405


def test_core_feeds_keep_a_sample_too_and_nothing_is_kept_after_a_good_run(tmp_path):
    r = refresh.Refresher(load_config(), Store(tmp_path / "t.db"))

    async def refresh_calendar():
        await job()

    asyncio.run(r.run_job(refresh_calendar))
    assert len(r.store.get("sample:calendar")["answers"]) == 3
    assert net._seen.get() is None
