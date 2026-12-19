"""Seen live: one bad SEC answer left "refresh_form4 failing" in the header until the server restarted."""
import asyncio

import httpx

from dashboard import refresh
from dashboard.config import load_config
from dashboard.db import Store
from dashboard.sources import sec


def make(tmp_path, monkeypatch):
    monkeypatch.setenv("SEC_USER_AGENT", "Test test@example.com")
    return refresh.Refresher(load_config(), Store(tmp_path / "t.db"))


def test_a_crash_is_cleared_by_the_next_good_run(tmp_path, monkeypatch):
    r = make(tmp_path, monkeypatch)
    calls = []

    async def refresh_form4():
        calls.append(1)
        if len(calls) == 1:
            raise ValueError("boom")
        r._ok("insiders", checked=1)

    asyncio.run(r.run_job(refresh_form4))
    assert r.status["insiders"]["ok"] is False and "boom" in r.status["insiders"]["error"]
    assert "refresh_form4" not in r.status          # filed under the panel's own key
    r.status["refresh_form4"] = {"ok": False, "error": "left from an older build"}
    asyncio.run(r.run_job(refresh_form4))
    assert r.status["insiders"]["ok"] is True
    assert "refresh_form4" not in r.status
    assert not [k for k, s in r.status.items() if not s.get("ok")]


def test_a_feed_hiccup_keeps_the_buys_and_fails_only_after_three_runs(tmp_path, monkeypatch):
    r = make(tmp_path, monkeypatch)
    r.store.put("form4_buys", [{"id": "f4-1", "symbol": "X", "filed": "2099-01-01"}])

    async def down(*a, **k):
        raise httpx.ReadTimeout("timed out")

    monkeypatch.setattr(refresh.sec, "fetch_new_filings", down)
    for _ in range(2):
        asyncio.run(r.run_job(r.refresh_form4))
        assert r.status.get("insiders", {}).get("ok") is not False
    asyncio.run(r.run_job(r.refresh_form4))
    assert r.status["insiders"]["ok"] is False and "SEC Form 4 feed" in r.status["insiders"]["error"]
    assert r.store.get("form4_buys")                 # nothing was thrown away

    async def back(*a, **k):
        return []

    monkeypatch.setattr(refresh.sec, "fetch_new_filings", back)
    monkeypatch.setattr(r, "rebuild_insiders", lambda: None)

    async def no_sectors(*a, **k):
        return None

    monkeypatch.setattr(r, "_fill_sectors", no_sectors)
    asyncio.run(r.run_job(r.refresh_form4))
    assert r.status["insiders"]["ok"] is True
    assert r.store.get("form4_feed_errors") == 0


def test_sec_get_retries_a_429_once():
    hits = []

    def handler(req):
        hits.append(1)
        return httpx.Response(429 if len(hits) == 1 else 200, text="ok")

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await sec.get(c, sec.Pacer(100), "https://www.sec.gov/x", "ua", backoff=0)

    assert asyncio.run(go()).text == "ok" and len(hits) == 2
