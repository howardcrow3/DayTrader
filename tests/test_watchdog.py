"""The watchdog: a panel that is empty while its job says ok is a problem, and someone is told after 15 minutes."""
import time

from fastapi.testclient import TestClient

from dashboard import watchdog
from dashboard.app import create_app
from dashboard.config import load_config
from dashboard.db import Store

NOW = 1_800_000_000.0


def healthy(tmp_path, monkeypatch):
    monkeypatch.setenv("SEC_USER_AGENT", "test test@example.com")
    monkeypatch.setenv("FMP_API_KEY", "k")
    monkeypatch.delenv("ALERT_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("ALERT_EMAIL_TO", raising=False)
    cfg = load_config()
    store = Store(tmp_path / "t.db")
    store.add_news([{"id": f"n{i}", "source": "CNBC", "title": f"Headline {i}", "link": "", "summary": "", "published": NOW - 600 * i,
                     "topics": [], "tickers": []} for i in range(8)])
    store.put("stories", [{"id": f"s{i}"} for i in range(6)])
    store.put("quotes", {f"S{i}": {"price": 10.0 + i} for i in range(12)})
    store.put("macro", [{"fred": m["fred"], "latest": ["2026-10-01", 1.0]} for m in cfg["macro"]])
    store.put("calendar", [{"title": "CPI"}])
    store.put("insiders", [{"kind": "insider", "score": 60}])
    store.put("form4_buys", [{"symbol": "X"}])
    store.put("congress_trades", [{"symbol": "X"}])
    store.put("whale_trades", [{"title": "Fed"}])
    intel = {"world": {"events": [{"id": 1}]}, "predictions": [{"title": "x"}]}
    return cfg, store, intel.get


def test_all_well_means_no_problems(tmp_path, monkeypatch):
    cfg, store, intel = healthy(tmp_path, monkeypatch)
    rows = watchdog.check(store, cfg, intel, {"news": {"ok": True}}, NOW)
    assert [r["label"] for r in rows if not r["ok"]] == []
    assert {"news", "stories", "quotes", "economy", "calendar", "insiders_panel", "form4", "congress", "whales", "world", "predictions"} <= {r["id"] for r in rows}
    assert watchdog.run(store, cfg, intel, {}, NOW, send=lambda t: 1 / 0) == [] and watchdog.current(store)["problems"] == []


def test_an_empty_panel_with_ok_jobs_is_caught_and_announced_after_15_minutes(tmp_path, monkeypatch):
    cfg, store, intel = healthy(tmp_path, monkeypatch)
    store.put("insiders", [])                      # what happened live: every job ok, nothing on the panel
    store.put("whale_trades", [])
    sent = []
    statuses = {"insiders": {"ok": True}, "whales": {"ok": True}}
    assert watchdog.run(store, cfg, intel, statuses, NOW, send=sent.append) == [] and sent == []
    w = watchdog.current(store)
    assert {p["id"] for p in w["problems"]} == {"insiders_panel", "whales"} and not any(p["alerting"] for p in w["problems"])
    assert "0 items shown" in next(p["detail"] for p in w["problems"] if p["id"] == "insiders_panel")
    assert watchdog.run(store, cfg, intel, statuses, NOW + 14 * 60, send=sent.append) == [] and sent == []
    told = watchdog.run(store, cfg, intel, statuses, NOW + 16 * 60, send=sent.append)
    assert {p["id"] for p in told} == {"insiders_panel", "whales"} and len(sent) == 1
    assert "Insiders panel" in sent[0] and "16 minutes" in sent[0]
    alerts = store.get("alerts")
    assert len(alerts) == 2 and all(a["kind"] == "system" and not a["seen"] for a in alerts)
    assert watchdog.run(store, cfg, intel, statuses, NOW + 30 * 60, send=sent.append) == [] and len(sent) == 1      # told once
    assert len(watchdog.run(store, cfg, intel, statuses, NOW + 16 * 60 + watchdog.REMIND + 1, send=sent.append)) == 2   # then reminded
    store.put("insiders", [{"kind": "whale", "score": 80}])
    store.put("whale_trades", [{"title": "Fed"}])
    store.add_news([{"id": "late", "source": "CNBC", "title": "Late headline", "link": "", "summary": "", "published": NOW + 14 * 3600 - 60,
                     "topics": [], "tickers": []}] * 1 + [{"id": f"late{i}", "source": "CNBC", "title": f"Late {i}", "link": "", "summary": "",
                     "published": NOW + 14 * 3600 - 120 * i, "topics": [], "tickers": []} for i in range(1, 4)])
    watchdog.run(store, cfg, intel, statuses, NOW + 14 * 3600, send=sent.append)
    assert "back to normal" in sent[-1] and watchdog.current(store)["problems"] == []
    assert store.get("watchdog_state") == {}


def test_a_short_blip_tells_no_one(tmp_path, monkeypatch):
    cfg, store, intel = healthy(tmp_path, monkeypatch)
    store.put("stories", [])
    sent = []
    watchdog.run(store, cfg, intel, {}, NOW, send=sent.append)
    store.put("stories", [{"id": i} for i in range(6)])
    watchdog.run(store, cfg, intel, {}, NOW + 5 * 60, send=sent.append)
    assert sent == [] and store.get("alerts", []) == []


def test_failed_jobs_stale_news_and_missing_keys(tmp_path, monkeypatch):
    cfg, store, intel = healthy(tmp_path, monkeypatch)
    rows = {r["id"]: r for r in watchdog.check(store, cfg, intel, {"quotes": {"ok": False, "error": "429 from Tiingo"}}, NOW + 5 * 3600)}
    assert rows["job:quotes"]["ok"] is False and "429" in rows["job:quotes"]["detail"]
    assert rows["news"]["ok"] is False and "0 articles in the last 3 hours" in rows["news"]["detail"]
    monkeypatch.delenv("FMP_API_KEY")
    monkeypatch.delenv("SEC_USER_AGENT")
    ids = {r["id"] for r in watchdog.check(store, cfg, intel, {}, NOW)}
    assert "congress" not in ids and "form4" not in ids            # not set up is not broken


def test_a_send_that_fails_does_not_stop_the_checks(tmp_path, monkeypatch):
    cfg, store, intel = healthy(tmp_path, monkeypatch)
    store.put("calendar", [])
    watchdog.run(store, cfg, intel, {}, NOW, send=lambda t: None)
    def boom(text):
        raise RuntimeError("mail server down")
    assert len(watchdog.run(store, cfg, intel, {}, NOW + 20 * 60, send=boom)) == 1
    assert store.get("alerts")[0]["title"].startswith("Calendar")


def test_health_and_overview_show_the_checks(tmp_path, monkeypatch):
    cfg, store, intel = healthy(tmp_path, monkeypatch)
    store.put("insiders", [])
    watchdog.run(store, cfg, intel, {}, time.time() - 20 * 60, send=lambda t: None)
    watchdog.run(store, cfg, intel, {}, time.time(), send=lambda t: None)
    c = TestClient(create_app(cfg, store, background=False))
    h = c.get("/api/health").json()
    assert any(x["id"] == "insiders_panel" and not x["ok"] for x in h["checks"]) and h["alert_channels"] == []
    assert [p["id"] for p in c.get("/api/overview").json()["problems"]] == ["insiders_panel"]
    monkeypatch.setenv("ALERT_WEBHOOK_URL", "https://hooks.example/x")
    assert watchdog.channels() == ["webhook"]


def test_deliver_posts_to_the_webhook_and_sends_nothing_unconfigured(monkeypatch):
    monkeypatch.delenv("ALERT_WEBHOOK_URL", raising=False)
    monkeypatch.delenv("ALERT_EMAIL_TO", raising=False)
    assert watchdog.deliver("hello") == []
    seen = {}

    class R:
        def raise_for_status(self):
            return None

    def post(url, json, timeout):
        seen.update(url=url, json=json)
        return R()

    monkeypatch.setattr(watchdog.httpx, "post", post)
    monkeypatch.setenv("ALERT_WEBHOOK_URL", "https://hooks.example/x")
    assert watchdog.deliver("hello") == ["webhook"] and seen == {"url": "https://hooks.example/x", "json": {"text": "hello"}}


def test_a_quiet_day_fills_the_insiders_panel_with_the_best_of_the_rest():
    from dashboard import insiders
    def it(i, score, kind="insider"):
        return {"id": f"x{i}", "kind": kind, "symbol": f"S{i}", "score": score, "filed": "2026-12-11", "side": "buy"}
    quiet = [it(1, 43), it(2, 35), it(3, 26), it(4, 21), it(5, 46, "congress"), it(6, 42, "congress"), it(7, 9, "congress")]
    feed = insiders.feed(quiet[:4], quiet[4:], 50, 80, 8)
    assert [x["score"] for x in feed] == [46, 43, 42, 35, 26, 21] and all(x["below"] for x in feed)      # 9 is under the floor
    assert insiders.ticker_flags(feed) == {}                                                       # no badges from fillers
    busy = [it(i, 60 + i) for i in range(10)]
    feed = insiders.feed(busy, quiet[4:], 50, 80, 8)
    assert len(feed) == 10 and not any(x.get("below") for x in feed)
    mixed = insiders.feed([it(1, 70), it(2, 40)], [], 50, 80, 8)
    assert [(x["score"], bool(x.get("below"))) for x in mixed] == [(70, False), (40, True)]
    assert set(insiders.ticker_flags(mixed)) == {"S1"}


def test_a_new_install_starts_with_one_monitor(tmp_path):
    cfg = load_config()
    store = Store(tmp_path / "t.db")
    create_app(cfg, store, background=False)
    assert store.get("monitors", []) == []                 # tests and one-off tools do not seed
