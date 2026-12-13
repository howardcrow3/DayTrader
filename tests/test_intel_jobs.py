"""Every gauge job run end to end against the stand-in internet in fakes.py, then read back through the API."""
import asyncio

import pytest
from fastapi.testclient import TestClient

from dashboard import intel
from dashboard.app import create_app
from dashboard.config import load_config
from dashboard.db import Store
from tests import fakes


@pytest.fixture()
def ran(tmp_path, monkeypatch):
    """A store after one full pass of every job, with all keys present."""
    monkeypatch.setattr(intel.net, "client", fakes.client)
    monkeypatch.setenv("TIINGO_API_KEY", "test")
    monkeypatch.setenv("SEC_USER_AGENT", "Test test@example.com")
    monkeypatch.setenv("FINNHUB_API_KEY", "test")
    cfg = load_config()
    store = Store(tmp_path / "t.db")
    store.put("ticker_ciks", {"AAPL": 320193, "JPM": 19617, "TSLA": 1318605, "XOM": 34088})
    store.put("quotes", {s["symbol"]: {"symbol": s["symbol"], "price": 100.0, "change_pct": 0.3} for s in cfg["sectors"]["items"]})
    monkeypatch.setenv("LAB_BREADTH_FILE", str(tmp_path / "none.json"))
    runner = intel.Intel(cfg, store)
    asyncio.run(runner.run_once())
    asyncio.run(runner.run(next(j for j in runner.jobs if j.name == "fear_greed")))  # second pass sees AAII and COT
    return cfg, store, runner


def test_every_job_succeeds_and_reports_fresh(ran):
    _, _, runner = ran
    states = {j["name"]: (j["state"], j["error"]) for j in runner.health()["jobs"]}
    assert states == {j.name: ("fresh", None) for j in runner.jobs}


def test_curve_stress_and_rates_from_fred_csv(ran):
    _, store, _ = ran
    curve = store.get("intel:curve")
    assert [p["tenor"] for p in curve["points"]][0] == "1M" and len(curve["points"]) == 11
    assert all(p["now"] is not None for p in curve["points"])
    stress = store.get("intel:stress")
    assert {c["id"] for c in stress["cards"]} >= {"STLFSI4", "NFCI", "VIXCLS"}
    fed = next(r for r in store.get("intel:rates")["rows"] if r["bank"] == "Federal Reserve")
    assert fed["rate"] == 4.5 and fed["year_ago"] == 4.75 and fed["last_change"] is not None


def test_debt_fx_commodities(ran):
    _, store, _ = ran
    debt = store.get("intel:debt")
    assert debt["total"] == pytest.approx(38.9e12) and debt["per_second"] > 0
    fx = store.get("intel:fx")
    assert next(p for p in fx["pairs"] if p["pair"] == "USD/JPY")["rate"] == pytest.approx(161.3 / 1.052, rel=0.05)
    rows = store.get("intel:commodities")["rows"]
    wti = next(r for r in rows if r["label"] == "WTI crude")
    assert wti["source"] == "FRED" and 50 < wti["price"] < 95 and len(wti["series"]) > 50
    assert any(r["source"] == "ETF" for r in rows)  # metals have no free daily series, so they ride on fund quotes


def test_crypto_splits_coins_from_stablecoins_and_grades_pegs(ran):
    _, store, _ = ran
    crypto = store.get("intel:crypto")
    assert [c["id"] for c in crypto["coins"]][:2] == ["bitcoin", "ethereum"]
    assert not {c["id"] for c in crypto["coins"]} & set(intel.DEFAULT_STABLES)
    pegs = {p["id"]: p["state"] for p in crypto["stablecoins"]}
    assert pegs["tether"] == "on peg" and pegs["ethena-usde"] == "slight" and "spark" not in crypto["stablecoins"][0]


def test_positioning_and_survey(ran):
    _, store, _ = ran
    cot = store.get("intel:cot")
    assert len(cot["rows"]) == len(intel.gauges.COT_CONTRACTS)
    assert all(0 <= r["percentile"] <= 100 for r in cot["rows"])
    aaii = store.get("intel:aaii")
    assert aaii["spread"] == pytest.approx(aaii["latest"]["bullish"] - aaii["latest"]["bearish"])
    assert len(aaii["history"]) == 26


def test_regime_and_fear_greed_use_every_input_they_can(ran):
    _, store, _ = ran
    regime = store.get("intel:regime")
    assert regime["known"] == 7 and regime["verdict"] in ("Risk on", "Defensive") and regime["errors"] == {}
    fg = store.get("intel:fear_greed")
    assert 0 <= fg["score"] <= 100 and fg["label"]
    used = {c["key"] for c in fg["parts"] if c["score"] is not None}
    assert used >= {"volatility", "trend", "momentum", "credit", "liquidity", "breadth", "sentiment", "positioning"}
    assert "cnn" in fg["errors"]  # CNN refuses servers; the composite carries on without it
    assert len(fg["history"]) == 1  # one point per day, however often the job runs


def test_filings_earnings_predictions(ran):
    _, store, _ = ran
    filings = store.get("intel:filings")
    assert len(filings) == len(fakes.FILINGS)
    by_co = {f["company"]: f for f in filings}
    assert by_co["Apple Inc."]["symbol"] == "AAPL" and by_co["Apple Inc."]["items"] == ["2.02", "9.01"]
    assert by_co["Halcyon Retail Holdings"]["high"] and by_co["JPMorgan Chase & Co"]["symbol"] == "JPM"
    earnings = store.get("intel:earnings")
    assert len(earnings) == 12 and earnings == sorted(earnings, key=lambda e: (e["date"], e["symbol"]))
    preds = store.get("intel:predictions")
    assert "Championship winner" not in {p["title"] for p in preds}  # sports are dropped
    assert preds[0]["title"] == "Fed decision in January" and preds[0]["lead"]["yes"] == 0.87
    assert preds[0]["markets"] == 1  # the closed market is not counted
    assert {p["source"] for p in preds} == {"Polymarket", "Kalshi"}
    assert preds == sorted(preds, key=lambda p: -p["volume_24h"]) and store.get("intel:predictions_errors") == {}


def test_kalshi_rows_skip_sports_and_dead_markets_and_survive_repeated_pages(ran):
    _, store, _ = ran
    kalshi = {p["title"]: p for p in store.get("intel:predictions") if p["source"] == "Kalshi"}
    assert set(kalshi) == {"Fed decision in January?", "CPI inflation in December?", "Government shutdown in January?"}
    fed = kalshi["Fed decision in January?"]
    assert fed["volume_24h"] == 660000 and fed["markets"] == 2
    assert fed["lead"]["question"] == "Hold" and fed["lead"]["yes"] == pytest.approx(0.87)  # middle of a tight quote
    assert fed["lead"]["chg_1d"] == pytest.approx(0.02) and fed["url"] == "https://kalshi.com/markets/kxfeddecision"
    # a 30-cent-wide quote is no price at all, so the last trade stands
    assert kalshi["Government shutdown in January?"]["lead"]["yes"] == pytest.approx(0.10)


def test_predictions_survive_either_market_going_dark(tmp_path, monkeypatch):
    for dead, alive in (("gamma-api.polymarket.com", "Kalshi"), ("external-api.kalshi.com", "Polymarket")):
        def flaky(request, dead=dead):
            return fakes.httpx.Response(403, html="<html>blocked</html>") if request.url.host == dead else fakes.handler(request)
        monkeypatch.setattr(intel.net, "client", lambda timeout=20.0, f=flaky: fakes.httpx.AsyncClient(
            transport=fakes.httpx.MockTransport(f), timeout=timeout))
        runner = intel.Intel(load_config(), Store(tmp_path / f"{alive}.db"))
        job = next(j for j in runner.jobs if j.name == "predictions")
        asyncio.run(runner.run(job))
        assert runner.meta["predictions"]["ok"] is True
        assert {p["source"] for p in runner.data("predictions")} == {alive}
        assert len(runner.data("predictions_errors")) == 1


def test_predictions_fail_only_when_both_markets_are_dark(tmp_path, monkeypatch):
    monkeypatch.setattr(intel.net, "client", lambda timeout=20.0: fakes.httpx.AsyncClient(
        transport=fakes.httpx.MockTransport(lambda r: fakes.httpx.Response(503)), timeout=timeout))
    runner = intel.Intel(load_config(), Store(tmp_path / "t.db"))
    asyncio.run(runner.run(next(j for j in runner.jobs if j.name == "predictions")))
    assert runner.meta["predictions"]["ok"] is False and "Kalshi" in runner.meta["predictions"]["error"]


def test_tiles_nothing_else_quotes_show_the_fund_that_tracks_them(tmp_path):
    cfg = load_config()
    assert {"SPY", "IWM", "UUP", "GLD"} <= set(intel.extra_symbols(cfg))  # so the quote refresh fetches them
    store = Store(tmp_path / "t.db")
    store.put("quotes", {"SPY": {"symbol": "SPY", "price": 601.2, "change_pct": 0.4}, "IWM": {"symbol": "IWM", "price": 230.0, "stale": True}})
    store.put("market_fallback", {"^GSPC": {"symbol": "^GSPC", "price": 6000.0, "source": "fred"}})
    tiles = {m["symbol"]: m["quote"] for m in TestClient(create_app(cfg, store, background=False)).get("/api/overview").json()["markets"]}
    assert tiles["ES=F"] == {"symbol": "ES=F", "price": 601.2, "change_pct": 0.4, "proxy": "SPY"}
    assert tiles["^GSPC"]["source"] == "fred" and "proxy" not in tiles["^GSPC"]  # a real series always wins
    assert tiles["^RUT"]["proxy"] == "IWM" and tiles["^RUT"]["stale"]  # an old fund quote beats a blank tile, and says it is old
    assert tiles["DX-Y.NYB"] is None
    # seen live: an old Yahoo value marked stale sat in the cache and hid the fresh fund quote
    store.put("quotes", {**store.get("quotes"), "ES=F": {"symbol": "ES=F", "price": 6000.0, "stale": True},
                         "GC=F": {"symbol": "GC=F", "price": 3743.7, "stale": True}})
    tiles = {m["symbol"]: m["quote"] for m in TestClient(create_app(cfg, store, background=False)).get("/api/overview").json()["markets"]}
    assert tiles["ES=F"]["proxy"] == "SPY" and tiles["ES=F"]["price"] == 601.2
    assert tiles["GC=F"]["price"] == 3743.7 and tiles["GC=F"]["stale"]  # no fund quote yet: the old value, marked stale
    # also seen live: the old value was in the cache without the stale flag while the refresh reported the symbol missed
    store.put("quotes", {**store.get("quotes"), "GC=F": {"symbol": "GC=F", "price": 3743.7},
                         "GLD": {"symbol": "GLD", "price": 345.0, "change_pct": -0.2}})
    store.put("status", {"quotes": {"ok": True, "errors": {"GC=F": "HTTPStatusError: 429"}, "covered": ["ES=F"]}})
    tiles = {m["symbol"]: m["quote"] for m in TestClient(create_app(cfg, store, background=False)).get("/api/overview").json()["markets"]}
    assert tiles["GC=F"]["proxy"] == "GLD" and tiles["GC=F"]["price"] == 345.0


def test_saved_bls_schedule_feeds_the_calendar_when_the_site_refuses(tmp_path, monkeypatch):
    from dashboard import refresh

    async def refused(client, feed, keywords):
        raise RuntimeError("403 Forbidden")

    monkeypatch.setattr(refresh.calendar, "fetch_ics", refused)
    monkeypatch.setattr(refresh.calendar, "upcoming", lambda events, today: events)  # keep every date, whatever today is
    store = Store(tmp_path / "t.db")
    asyncio.run(refresh.Refresher(load_config(), store).refresh_calendar())
    bls = [e for e in store.get("calendar") if e["source"] == "BLS"]
    assert len(bls) == 41 and store.get("status")["calendar"]["ok"]
    jobs = [e for e in bls if e["title"].startswith("Employment Situation")]
    assert [e["date"] for e in jobs] == ["2027-01-08", "2027-02-05", "2027-03-05", "2027-04-02", "2027-05-07", "2027-06-04"]
    assert all(e["time"] == "08:30" for e in jobs)


def test_breadth_reads_the_labs_file_and_counts_sectors(tmp_path, monkeypatch):
    import json as _json
    cfg = load_config()
    store = Store(tmp_path / "t.db")
    runner = intel.Intel(cfg, store)
    job = next(j for j in runner.jobs if j.name == "breadth")
    monkeypatch.setenv("LAB_BREADTH_FILE", str(tmp_path / "breadth.json"))
    asyncio.run(runner.run(job))
    assert runner.meta["breadth"]["ok"] is False and "breadth file" in runner.meta["breadth"]["error"]  # nothing to show yet

    syms = [s["symbol"] for s in cfg["sectors"]["items"]]
    store.put("quotes", {s: {"symbol": s, "price": 100.0, "change_pct": (1.0 if i < 7 else -0.5)} for i, s in enumerate(syms)}
              | {syms[0]: {"symbol": syms[0], "price": 100.0, "change_pct": 2.0, "stale": True}})
    asyncio.run(runner.run(job))
    b = runner.data("breadth")
    assert b["market"] is None and "not written" in b["market_missing"]
    assert b["sectors"]["total"] == len(syms) - 1 and b["sectors"]["up"] == 6  # the stale quote is left out
    assert b["sectors"]["rows"][0]["change_pct"] == 1.0 and b["sectors"]["rows"][-1]["change_pct"] == -0.5

    day = {"date": "2026-12-11", "universe": 5200, "above50": 61.5, "above200": 58.0, "advancers": 3100, "decliners": 1900, "highs": 140, "lows": 35, "ad_line": 900}
    (tmp_path / "breadth.json").write_text(_json.dumps({"as_of": "2026-12-11", "universe": 5200, "min_price": 5.0, "latest": day, "history": [day] * 200}))
    asyncio.run(runner.run(job))
    b = runner.data("breadth")
    assert b["market"]["latest"]["above50"] == 61.5 and len(b["market"]["history"]) == 90 and b["market_missing"] is None
    out = TestClient(create_app(cfg, store, background=False)).get("/api/intel").json()
    assert out["breadth"]["market"]["universe"] == 5200

    (tmp_path / "breadth.json").write_text("{half a file")
    asyncio.run(runner.run(job))
    assert runner.data("breadth")["market"] is None and "could not be read" in runner.data("breadth")["market_missing"]
