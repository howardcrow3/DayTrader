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


def test_stooq_fills_market_tiles_that_fred_cannot(tmp_path, monkeypatch):
    from dashboard import refresh
    monkeypatch.setattr(refresh.net, "client", fakes.client)
    store = Store(tmp_path / "t.db")
    asyncio.run(refresh.Refresher(load_config(), store).refresh_market_fallback())
    fb = store.get("market_fallback")
    assert fb["ES=F"]["source"] == "stooq" and fb["^RUT"]["source"] == "stooq" and fb["^GSPC"]["source"] == "fred"
    es = fb["ES=F"]
    assert es["change"] == pytest.approx(es["price"] - es["prev_close"]) and 5900 < es["price"] < 6300 and es["delayed"]


def test_filings_merge_across_runs_without_duplicates(ran):
    _, store, runner = ran
    asyncio.run(runner.run(next(j for j in runner.jobs if j.name == "filings")))
    assert len(store.get("intel:filings")) == len(fakes.FILINGS)


def test_probe_separates_reachable_hosts_from_blocked_ones(ran):
    _, store, _ = ran
    rows = {r["name"]: r for r in store.get("intel:probe")["rows"]}
    assert len(rows) == len(intel.PROBE)
    assert rows["FRED"]["ok"] and rows["CoinGecko"]["ok"]
    assert not rows["Yahoo Finance"]["ok"] and rows["Yahoo Finance"]["status"] == 403
    assert rows["Finnhub"]["ok"] and rows["Finnhub"]["status"] == 401  # answers, and wants a key


def test_api_filters_filings_and_marks_watched_names(ran):
    cfg, store, _ = ran
    store.put("quotes", {"GLD": {"price": 251.2, "change_pct": 0.4}, "IBIT": {"price": 55.1, "change_pct": -1.2}})
    body = TestClient(create_app(cfg, store, background=False)).get("/api/intel").json()
    companies = {f["company"]: f for f in body["filings"]}
    assert "Quiet Utility Co" not in companies  # routine vote plus exhibits only
    assert companies["Apple Inc."]["watched"] and not companies["Meridian Data Systems"]["watched"]
    assert next(e for e in body["earnings"] if e["symbol"] == "AAPL")["watched"]
    gold = next(r for r in body["commodities"]["rows"] if r.get("etf") == "GLD")
    assert gold["quote"]["price"] == 251.2
    assert next(e for e in body["btc_etfs"] if e["symbol"] == "IBIT")["quote"]["change_pct"] == -1.2
    assert set(body["states"].values()) == {"fresh"} and body["ages"]["curve"] < 60


def test_one_dead_host_fails_only_its_own_job(tmp_path, monkeypatch):
    def flaky(request):
        if request.url.host == "api.coingecko.com":
            return fakes.httpx.Response(429, text="Throttled")
        return fakes.handler(request)

    monkeypatch.setattr(intel.net, "client", lambda timeout=20.0: fakes.httpx.AsyncClient(
        transport=fakes.httpx.MockTransport(flaky), timeout=timeout))
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    monkeypatch.setenv("SEC_USER_AGENT", "Test test@example.com")
    runner = intel.Intel(load_config(), Store(tmp_path / "t.db"))
    asyncio.run(runner.run_once())
    states = {j["name"]: j["state"] for j in runner.health()["jobs"]}
    assert states["crypto"] == "failing" and states["earnings"] == "needs_key"
    assert states["curve"] == states["cot"] == states["predictions"] == "fresh"
    assert states["regime"] == "fresh"  # loses the bitcoin inputs and still reports the rest
    regime = runner.data("regime")
    assert regime["known"] < 7 and "btc" in regime["errors"]
