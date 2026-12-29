"""Feeds recover by themselves: quick retries, then patience, loops that survive a crash, and an alert when none of it helps."""
import asyncio
import time

import httpx

from dashboard import heal, intel, refresh, watchdog
from dashboard.config import load_config
from dashboard.db import Store

NOW = 1_800_000_000.0
H = 3600


def test_waits_grow_to_an_hour_and_never_pass_the_jobs_own_interval():
    assert [heal.wait(n, 12 * H) for n in range(1, 7)] == [120, 300, 900, 900, 3600, 3600]
    assert heal.wait(480, 12 * H) == 3600
    assert heal.wait(5, 600) == 600
    assert heal.wait(1, 12 * H, "HTTPStatusError: Client error '429 Too Many Requests'") == 3600
    assert heal.wait(1, 12 * H, "ReadTimeout") == 120
    # A source that names its own pause is taken at its word, and the usual steps still apply on top.
    assert [heal.wait(n, 12 * H, "429 Too many requests. Retry after 60 sec.") for n in range(1, 6)] == [120, 300, 900, 900, 3600]
    assert heal.wait(1, 12 * H, "429 Too many requests. Retry after 600 seconds") == 600
    assert heal.wait(1, 12 * H, None, floor=6 * H) == 6 * H


def test_a_loop_that_crashes_is_started_again_and_one_that_finishes_is_left_alone(caplog):
    runs = []

    async def fn():
        runs.append(1)
        if len(runs) < 3:
            raise RuntimeError("boom")

    asyncio.run(asyncio.wait_for(heal.keep_running("x", fn, pause=0), 5))
    assert len(runs) == 3
    assert sum(r.levelname == "ERROR" for r in caplog.records) == 2       # the crashes, not the finish

    async def forever():
        await asyncio.sleep(60)

    async def go():
        t = asyncio.create_task(heal.keep_running("y", forever, pause=0))
        await asyncio.sleep(0.01)
        t.cancel()
        await asyncio.gather(t, return_exceptions=True)
        assert t.cancelled()

    asyncio.run(go())


def gauge(tmp_path, fn):
    it = intel.Intel({}, Store(tmp_path / "t.db"))
    it.jobs = [intel.Job("aaii", "AAII sentiment survey", fn, 12 * H, 9 * 24 * H)]
    return it, it.jobs[0]


def test_a_gauge_backs_off_and_clears_when_it_works(tmp_path):
    good = []

    async def fn():
        if not good:
            raise ValueError("no survey rows")
        return {"ok": 1}

    it, job = gauge(tmp_path, fn)
    for wait in (120, 300, 900, 900, 3600):
        asyncio.run(it.run(job))
        m = it.meta["aaii"]
        assert abs(m["retry_at"] - m["error_at"] - wait) < 1
        assert not it.due(job, m["retry_at"] - 1) and it.due(job, m["retry_at"])
    row = it.health()["jobs"][0]
    assert row["fails"] == 5 and row["retry_at"] == m["retry_at"] and row["failing_since"]
    good.append(1)
    asyncio.run(it.run(job))
    assert it.meta["aaii"]["ok"] and not {"fails", "failing_since", "retry_at", "error"} & set(it.meta["aaii"])


def test_an_old_failure_keeps_its_real_start(tmp_path):
    async def fn():
        raise ValueError("x")

    it, job = gauge(tmp_path, fn)
    it.meta["aaii"] = {"ok": False, "at": NOW - 5 * 86400, "error_at": NOW}      # recorded by the build before this one
    asyncio.run(it.run(job))
    assert it.meta["aaii"]["failing_since"] == NOW - 5 * 86400


def refresher(tmp_path):
    return refresh.Refresher(load_config(), Store(tmp_path / "t.db"))


def test_core_feeds_retry_soon_after_a_failure(tmp_path, monkeypatch):
    monkeypatch.delenv("EQUIBLES_API_KEY", raising=False)
    r = refresher(tmp_path)

    async def refresh_calendar():
        raise httpx.ReadTimeout("timed out")

    for wait in (120, 300, 900):
        asyncio.run(r.run_job(refresh_calendar))
        assert r.next_wait(refresh_calendar, 12 * H) == wait
    assert r.status["calendar"]["fails"] == 3
    r._ok("calendar")
    assert r.next_wait(refresh_calendar, 12 * H) == 12 * H and "fails" not in r.status["calendar"]


def test_retries_respect_counted_plans(tmp_path, monkeypatch):
    r = refresher(tmp_path)
    r._fail("quotes", "429")
    assert r.next_wait(r.refresh_quotes, 300) == 300
    r._fail("congress", "down")
    monkeypatch.setenv("EQUIBLES_API_KEY", "k")
    assert r.next_wait(r.refresh_congress, 12 * H) == 6 * H


def test_a_partly_loaded_economy_panel_retries_three_times_then_waits(tmp_path):
    r = refresher(tmp_path)
    r._ok("macro", count=18, errors={"DEAD": "404"})
    assert [r.next_wait(r.refresh_macro, 6 * H) for _ in range(5)] == [120, 300, 900, 6 * H, 6 * H]
    r._ok("macro", count=19, errors={})
    assert r.next_wait(r.refresh_macro, 6 * H) == 6 * H and r._partial == 0


def test_a_run_that_hangs_is_stopped_and_reported(tmp_path, monkeypatch):
    r = refresher(tmp_path)
    monkeypatch.setattr(r, "JOB_TIMEOUT", 0.05)

    async def refresh_news():
        await asyncio.sleep(60)

    asyncio.run(r.run_job(refresh_news))
    assert r.status["news"]["ok"] is False and "stopped" in r.status["news"]["error"]


def problems(store, feeds, now, sent, statuses=None):
    watchdog.run(store, load_config(), {}.get, statuses or {}, now, send=sent.append, feeds=feeds)
    return {p["id"] for p in watchdog.current(store)["problems"] if p["id"].startswith(("feed:", "job:"))}


def test_a_gauge_that_stays_down_is_reported_and_its_recovery_too(tmp_path):
    store, sent = Store(tmp_path / "t.db"), []
    down = {"name": "aaii", "label": "AAII sentiment survey", "state": "failing", "error": "no survey rows", "fails": 7, "failing_since": NOW}
    assert problems(store, [down], NOW + H, sent) == set()                   # still healing by itself
    assert problems(store, [down], NOW + 2 * H, sent) == {"feed:aaii"}
    problems(store, [down], NOW + 2 * H + 16 * 60, sent)
    assert "AAII sentiment survey: no survey rows, 7 tries in a row failed" in sent[-1]
    n = len(sent)
    problems(store, [{**down, "state": "pending"}], NOW + 3 * H, sent)        # no answer yet is not a recovery
    assert len(sent) == n
    problems(store, [{"name": "aaii", "label": "AAII sentiment survey", "state": "fresh"}], NOW + 4 * H, sent)
    assert len(sent) == n + 1 and "back to normal" in sent[-1] and "AAII" in sent[-1]
    assert not [c for c in watchdog.current(store)["checks"] if c["id"].startswith("feed:")]   # listed under Market gauges already


def test_a_restart_does_not_announce_a_false_recovery(tmp_path):
    store, sent = Store(tmp_path / "t.db"), []
    bad = {"macro": {"ok": False, "error": "FRED down"}}
    problems(store, [], NOW, sent, bad)
    problems(store, [], NOW + 16 * 60, sent, bad)
    n = len(sent)
    assert n and "macro refresh" in sent[-1]
    problems(store, [], NOW + 17 * 60, sent, {"news": {"ok": True}})          # status map starts empty after a restart
    assert len(sent) == n
    problems(store, [], NOW + 18 * 60, sent, {"macro": {"ok": True}})
    assert "macro refresh: refreshing again" in sent[-1]
