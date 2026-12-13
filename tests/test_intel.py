"""Scoring behind the gauges, the job runner and its health report, and the API routes."""
import asyncio
import time

import pytest
from fastapi.testclient import TestClient

from dashboard import intel
from dashboard.app import create_app
from dashboard.db import Store


def days(n, start="2025-01-01"):
    import datetime as dt
    d0 = dt.date.fromisoformat(start)
    return [(d0 + dt.timedelta(days=i)).isoformat() for i in range(n)]


# --- helpers ----------------------------------------------------------------------------
def test_pct_rank_needs_history_and_counts_at_or_below():
    assert intel.pct_rank([1, 2, 3], 2) is None
    hist = list(range(1, 101))
    assert intel.pct_rank(hist, 100) == 100.0
    assert intel.pct_rank(hist, 25) == 25.0
    assert intel.pct_rank(hist, 0) == 0.0


def test_roc_sma_clamp_and_rolling_ratio():
    assert intel.roc([100, 110], 1) == pytest.approx(10)
    assert intel.roc([100], 1) is None and intel.roc([0, 5], 1) is None
    assert intel.sma([1, 2, 3, 4], 2) == 3.5 and intel.sma([1], 2) is None
    assert intel.clamp(140) == 100 and intel.clamp(-3) == 0
    assert intel.rolling_ratio([1, 1, 4], 2) == pytest.approx([0.0, 4 / 2.5 - 1])


# --- yield curve ------------------------------------------------------------------------
def test_build_curve_compares_dates_and_counts_inverted_days():
    d = days(400)
    series = {"DGS2": [(x, 4.0) for x in d], "DGS3MO": [(x, 4.5) for x in d],
              "DGS10": [(x, 5.0) for x in d[:-3]] + [(x, 3.8) for x in d[-3:]]}
    c = intel.build_curve(series)
    assert c["as_of"] == d[-1]
    assert [p["tenor"] for p in c["points"]] == ["3M", "2Y", "10Y"]
    ten = c["points"][2]
    assert ten["now"] == 3.8 and ten["month_ago"] == 5.0 and ten["year_ago"] == 5.0
    assert c["spread_10y_2y"]["latest"] == pytest.approx(-0.2) and c["spread_10y_2y"]["inverted_days"] == 3
    assert c["spread_10y_3m"]["inverted"] is True
    with pytest.raises(ValueError):
        intel.build_curve({})


def test_build_curve_uses_the_last_published_value_when_a_tenor_lags():
    d = days(40)
    c = intel.build_curve({"DGS10": [(x, 4.0) for x in d], "DGS2": [(x, 3.0) for x in d[:-2]]})
    assert next(p for p in c["points"] if p["tenor"] == "2Y")["now"] == 3.0
    assert c["spread_10y_2y"]["date"] == d[-3]  # spread only on dates both published


# --- stress -----------------------------------------------------------------------------
def test_stress_card_levels_and_inverted_series():
    calm = [(x, 10 + i * 0.1) for i, x in enumerate(days(100))]
    top = intel.stress_card("VIXCLS", "VIX", "", 1, "", calm)
    assert top["percentile"] == 100 and top["level"] == "high"
    low = intel.stress_card("VIXCLS", "VIX", "", 1, "", calm[::-1])
    assert low["level"] == "calm"
    curve = intel.stress_card("T10Y2Y", "curve", "pt", 2, "", calm, higher_is_stress=False)
    assert curve["level"] == "calm"  # a steep curve is the opposite of stress
    assert intel.stress_card("X", "x", "", 1, "", calm[:1]) is None


def test_build_stress_scores_from_the_stress_series_only():
    d = days(100)
    rising = [(x, float(i)) for i, x in enumerate(d)]
    out = intel.build_stress({"VIXCLS": rising, "BAMLH0A0HYM2": rising, "T10Y2Y": rising})
    assert out["score"] == 100 and out["label"] == "High stress"
    assert [c["id"] for c in out["cards"]] == ["BAMLH0A0HYM2", "VIXCLS", "T10Y2Y"]
    with pytest.raises(ValueError):
        intel.build_stress({})


# --- debt, fx, cot ----------------------------------------------------------------------
def test_build_debt_changes_and_rate_per_second():
    d = days(366)
    rows = [{"date": x, "total": 1e12 + i * 86400.0 * 1000, "public": 1.0, "intragov": 2.0} for i, x in enumerate(d)]
    out = intel.build_debt(rows)
    assert out["change_1d"] == pytest.approx(86400 * 1000)
    assert out["per_second"] == pytest.approx(1000)
    assert out["change_30d"] == pytest.approx(30 * 86400 * 1000)
    with pytest.raises(ValueError):
        intel.build_debt(rows[:1])


def test_cross_rates_from_euro_base():
    r = {"USD": 1.2, "JPY": 180.0}
    assert intel.cross(r, "EUR", "USD") == 1.2
    assert intel.cross(r, "USD", "JPY") == pytest.approx(150)
    assert intel.cross(r, "USD", "CHF") is None


def test_build_fx_dollar_move_has_the_right_sign():
    out = intel.build_fx([("2026-12-10", {"USD": 1.20, "JPY": 180.0}), ("2026-12-11", {"USD": 1.188, "JPY": 180.0})])
    pairs = {p["pair"]: p for p in out["pairs"]}
    assert set(pairs) == {"EUR/USD", "USD/JPY"}
    assert pairs["EUR/USD"]["chg_1d"] == pytest.approx(-1.0)   # euro down, so the dollar is up
    assert pairs["USD/JPY"]["chg_1d"] == pytest.approx(1.0101, rel=1e-3)
    assert out["dollar_1d"] > 0.9


def test_build_cot_percentile_and_weekly_change():
    hist = [{"date": x, "net": float(i), "oi": 1000.0} for i, x in enumerate(days(30))]
    out = intel.build_cot({"13874A": hist, "088691": hist[:1]})
    assert len(out["rows"]) == 1
    row = out["rows"][0]
    assert row["label"].startswith("S&P 500") and row["net"] == 29 and row["change"] == 1 and row["percentile"] == 100
    assert row["net_pct_oi"] == pytest.approx(2.9)


# --- regime -----------------------------------------------------------------------------
def test_regime_all_bullish_and_missing_inputs_are_left_out():
    up = [100 + i for i in range(260)]
    out = intel.build_regime(usdjpy=[150.0] * 40, qqq=up, xlp=[100.0] * 260, btc=up, btc_vol=[1.0] * 260,
                             hashrate=[1.0] * 40 + [1.1], hy_spread=[4.0] * 60 + [3.0], crypto_fng=70)
    assert out["known"] == 7 and out["bullish"] == 7 and out["verdict"] == "Risk on"
    assert out["mayer"] > 1
    none = intel.build_regime(usdjpy=[], qqq=[], xlp=[], btc=[], btc_vol=[], hashrate=[], hy_spread=[], crypto_fng=20)
    assert none["known"] == 1 and none["verdict"] == "Defensive"
    blank = intel.build_regime(usdjpy=[], qqq=[], xlp=[], btc=[], btc_vol=[], hashrate=[], hy_spread=[], crypto_fng=None)
    assert blank["verdict"] is None and all(s["bullish"] is None for s in blank["signals"])


def test_regime_yen_squeeze_flips_liquidity():
    out = intel.build_regime(usdjpy=[150.0] * 30 + [140.0], qqq=[], xlp=[], btc=[], btc_vol=[], hashrate=[], hy_spread=[], crypto_fng=None)
    assert next(s for s in out["signals"] if s["name"] == "Liquidity")["bullish"] is False


def test_vwap_ignores_days_without_volume():
    assert intel.vwap([10, 20, 30], [1, 0, 3]) == pytest.approx((10 + 90) / 4)
    assert intel.vwap([10], [0]) is None


# --- fear and greed ---------------------------------------------------------------------
def test_fear_greed_extremes_and_reweights_when_inputs_are_missing():
    n = 400
    falling_vix = [40 - i * 0.05 for i in range(n)]
    rising_spx = [4000 * 2.718281828 ** (1e-5 * i * i) for i in range(n)]  # an accelerating rally
    greedy = intel.build_fear_greed(vix=falling_vix, spx=rising_spx, hy=[6 - i * 0.005 for i in range(n)],
                                    nfci=[0.5 - i * 0.01 for i in range(110)], sectors_above=(11, 11),
                                    aaii={"bullish": 60, "bearish": 20}, cnn=90, crypto_fng=85, cot_pct=95)
    assert greedy["score"] >= 85 and greedy["label"] == "Extreme greed" and greedy["coverage"] == 100 and not greedy["missing"]
    fearful = intel.build_fear_greed(vix=falling_vix[::-1], spx=[], hy=[], nfci=[], sectors_above=(1, 11), aaii=None,
                                     cnn=None, crypto_fng=None, cot_pct=None)
    assert fearful["label"] == "Extreme fear"
    assert {p["key"] for p in fearful["parts"]} == {"volatility", "breadth"}
    assert fearful["coverage"] == 30 and "credit" in fearful["missing"]
    with pytest.raises(ValueError):
        intel.build_fear_greed(vix=[], spx=[], hy=[], nfci=[], sectors_above=None, aaii=None, cnn=None, crypto_fng=None, cot_pct=None)


def test_fg_label_bands():
    assert [intel.fg_label(v) for v in (10, 30, 50, 60, 90)] == ["Extreme fear", "Fear", "Neutral", "Greed", "Extreme greed"]


# --- runner and health ------------------------------------------------------------------
def make(tmp_path, monkeypatch=None):
    cfg = {"quotes": {"watchlist": ["AAPL"]}, "markets": [], "news": {}, "calendar": {}, "server": {}, "refresh": {},
           "sectors": {"items": []}}
    store = Store(tmp_path / "t.db")
    return cfg, store, intel.Intel(cfg, store)


def test_runner_records_success_failure_and_missing_key(tmp_path, monkeypatch):
    _, store, it = make(tmp_path)
    monkeypatch.delenv("NOPE_KEY", raising=False)

    async def good():
        return [1, 2, 3]

    async def bad():
        raise RuntimeError("boom token=abc123 happened")

    jobs = [intel.Job("good", "Good", good, 60, 120), intel.Job("bad", "Bad", bad, 60, 120),
            intel.Job("keyed", "Keyed", good, 60, 120, needs="NOPE_KEY")]
    it.jobs = jobs
    asyncio.run(it.run_once())
    assert store.get("intel:good") == [1, 2, 3]
    assert it.meta["good"]["ok"] is True and it.meta["good"]["count"] == 3
    assert it.meta["bad"]["ok"] is False and "token=REDACTED" in it.meta["bad"]["error"] and "abc123" not in it.meta["bad"]["error"]
    assert store.get("intel:keyed") is None
    states = {j["name"]: j["state"] for j in it.health()["jobs"]}
    assert states == {"good": "fresh", "bad": "failing", "keyed": "needs_key"}

    # A job that worked long ago is stale; one that works again clears its error.
    it.meta["good"]["at"] = time.time() - 500
    assert {j["name"]: j["state"] for j in it.health()["jobs"]}["good"] == "stale"
    jobs[1].fn = good
    asyncio.run(it.run(jobs[1]))
    assert it.meta["bad"]["ok"] is True and "error" not in it.meta["bad"]
    # The record survives a restart.
    assert intel.Intel({}, store).meta["good"]["count"] == 3


def test_due_retries_failures_sooner_than_the_normal_cadence(tmp_path):
    _, _, it = make(tmp_path)
    job = intel.Job("x", "X", None, 6 * 3600, 99999)
    now = time.time()
    assert it.due(job, now)  # never run
    it.meta["x"] = {"ok": True, "at": now - 3600}
    assert not it.due(job, now)
    it.meta["x"] = {"ok": False, "error_at": now - 1000}
    assert it.due(job, now)
    it.meta["x"] = {"ok": False, "error_at": now - 100}
    assert not it.due(job, now)


def test_job_timeout_is_recorded_as_a_failure(tmp_path, monkeypatch):
    _, _, it = make(tmp_path)

    async def slow():
        await asyncio.sleep(5)

    real = asyncio.wait_for
    monkeypatch.setattr(intel.asyncio, "wait_for", lambda coro, timeout: real(coro, 0.01))
    job = intel.Job("slow", "Slow", slow, 60, 120)
    asyncio.run(it.run(job))
    assert it.meta["slow"]["ok"] is False and "Timeout" in it.meta["slow"]["error"]


def test_every_job_name_is_unique_and_has_sane_limits(tmp_path):
    _, _, it = make(tmp_path)
    names = [j.name for j in it.jobs]
    assert len(names) == len(set(names))
    assert all(j.max_age > j.every for j in it.jobs)


def test_probe_list_has_no_duplicate_names_and_uses_known_phases():
    names = [e[0] for e in intel.PROBE]
    assert len(names) == len(set(names))
    assert {e[2] for e in intel.PROBE} <= {"now", "markets", "map", "news"}


def test_system_stats_reports_disk_and_never_raises(tmp_path):
    s = intel.system_stats(str(tmp_path / "missing.db"))
    assert s["disk"]["total"] > 0 and "database" not in s


def test_extra_symbols_come_from_config_or_defaults():
    assert "GLD" in intel.extra_symbols({}) and "IBIT" in intel.extra_symbols({})
    custom = {"intel": {"commodities": [{"label": "Gold", "etf": "IAU"}], "btc_etfs": ["IBIT"]}}
    assert intel.extra_symbols(custom) == ["IAU", "IBIT"]


# --- API --------------------------------------------------------------------------------
def test_intel_and_health_routes(tmp_path):
    cfg, store, _ = make(tmp_path)
    app = create_app(cfg, store, background=False)
    it = app.state.intel
    store.put("quotes", {"GLD": {"symbol": "GLD", "price": 400.0, "change": 1.0, "change_pct": 0.25}})
    store.put("intel:commodities", {"rows": [{"label": "Gold", "etf": "GLD", "source": "ETF"}, {"label": "Brent", "price": 70.0}]})
    store.put("intel:filings", [
        {"id": "a", "company": "Watched Co", "symbol": "AAPL", "items": ["9.01"], "high": False, "filed": "2"},
        {"id": "b", "company": "Routine Co", "symbol": "ZZZ", "items": ["9.01", "7.01"], "high": False, "filed": "1"},
        {"id": "c", "company": "Broke Inc", "symbol": None, "items": ["1.03"], "high": True, "filed": "0"}])
    store.put("intel:earnings", [{"symbol": "AAPL", "date": "2026-12-15"}, {"symbol": "ZZZ", "date": "2026-12-15"}])
    it.meta["curve"] = {"ok": True, "at": time.time() - 60}
    with TestClient(app) as client:
        data = client.get("/api/intel").json()
        assert data["commodities"]["rows"][0]["quote"]["price"] == 400.0
        assert data["commodities"]["rows"][1]["quote"] is None
        assert [f["id"] for f in data["filings"]] == ["a", "c"]  # routine filings from unwatched companies are hidden
        assert data["filings"][0]["watched"] is True
        assert [e["watched"] for e in data["earnings"]] == [True, False]
        assert 55 < data["ages"]["curve"] < 70 and data["states"]["curve"] == "fresh" and data["states"]["debt"] == "pending"
        assert [e["symbol"] for e in data["btc_etfs"]][:2] == ["IBIT", "FBTC"]
        assert data["fear_greed"] is None

        h = client.get("/api/health").json()
        assert {j["name"] for j in h["jobs"]} >= {"probe", "curve", "fear_greed", "predictions"}
        assert "disk" in h["system"] and "core" in h
        assert client.post("/api/intel/refresh/nope").status_code == 404


def test_store_survives_many_threads_at_once(tmp_path):
    """Request threads and the refresh loops share one connection; unguarded, this raised sqlite3.InterfaceError."""
    from concurrent.futures import ThreadPoolExecutor
    store = Store(tmp_path / "t.db")
    store.put("k", list(range(2000)))

    def work(n):
        for i in range(60):
            store.put(f"w{n}", {"i": i})
            assert len(store.get("k")) == 2000
        return store.get(f"w{n}")

    with ThreadPoolExecutor(16) as pool:
        assert list(pool.map(work, range(16))) == [{"i": 59}] * 16


def _probe(handler, name, url, opts=None):
    import httpx

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
            return await intel.probe_one(c, name, url, "now", opts)
    return asyncio.run(go())


def test_probe_sends_the_sec_user_agent_and_says_so_when_it_is_missing(monkeypatch):
    import httpx
    seen = {}

    def sec(request):
        seen["ua"] = request.headers["user-agent"]
        return httpx.Response(200 if "Howard" in seen["ua"] else 403, json={})

    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    row = _probe(sec, "SEC EDGAR", "https://www.sec.gov/x", {"sec": True})
    assert not row["ok"] and "SEC_USER_AGENT" in row["error"] and "ua" not in seen
    monkeypatch.setenv("SEC_USER_AGENT", "Howard test@example.com")
    assert _probe(sec, "SEC EDGAR", "https://www.sec.gov/x", {"sec": True})["ok"]


def test_probe_treats_a_gate_page_as_unreachable_even_with_status_200():
    import httpx
    gate = lambda r: httpx.Response(200, html="<html>Verify you are human</html>")  # noqa: E731
    row = _probe(gate, "Stooq", "https://stooq.com/q/d/l/", {"expect": "Date,Open"})
    assert row["status"] == 200 and not row["ok"] and "instead of data" in row["error"]
    data = lambda r: httpx.Response(200, text="Date,Open,High,Low,Close,Volume\n")  # noqa: E731
    assert _probe(data, "Stooq", "https://stooq.com/q/d/l/", {"expect": "Date,Open"})["ok"]


def test_probe_never_calls_a_keyed_site_working_when_it_refuses_us(monkeypatch):
    import httpx
    seen = {}

    def finnhub(request):
        seen["token"] = request.url.params.get("token")
        return httpx.Response(200 if seen["token"] == "good" else 401, json={"error": "Invalid API key"})

    opts = {"key": ("FINNHUB_API_KEY", "param:token")}
    monkeypatch.delenv("FINNHUB_API_KEY", raising=False)
    row = _probe(finnhub, "Finnhub", "https://finnhub.io/x", opts)
    assert not row["ok"] and row["needs"] == "FINNHUB_API_KEY" and "needs a key" in row["error"]
    monkeypatch.setenv("FINNHUB_API_KEY", "bad")
    row = _probe(finnhub, "Finnhub", "https://finnhub.io/x", opts)
    assert not row["ok"] and "needs" not in row and "refused the key" in row["error"] and "bad" not in row["error"]
    monkeypatch.setenv("FINNHUB_API_KEY", "good")
    assert _probe(finnhub, "Finnhub", "https://finnhub.io/x", opts)["ok"]


def test_probe_sends_a_bearer_key_and_reports_plain_errors(monkeypatch):
    import httpx
    seen = {}

    def radar(request):
        seen["auth"] = request.headers.get("authorization")
        return httpx.Response(200 if seen["auth"] == "Bearer tok" else 400, json={})

    opts = {"key": ("CLOUDFLARE_API_TOKEN", "bearer")}
    monkeypatch.delenv("CLOUDFLARE_API_TOKEN", raising=False)
    assert _probe(radar, "Cloudflare Radar", "https://api.cloudflare.com/x", opts)["needs"] == "CLOUDFLARE_API_TOKEN"
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "tok")
    assert _probe(radar, "Cloudflare Radar", "https://api.cloudflare.com/x", opts)["ok"]
    gone = _probe(lambda r: httpx.Response(404, json={}), "Somewhere", "https://example.com/x")
    assert not gone["ok"] and "status 404" in gone["error"]
    wall = _probe(lambda r: httpx.Response(403, html="<html>blocked</html>"), "Somewhere", "https://example.com/x")
    assert not wall["ok"] and "block page" in wall["error"]


def test_probe_plain_option_drops_the_browser_user_agent():
    import httpx
    seen = []

    def echo(request):
        seen.append(request.headers["user-agent"])
        return httpx.Response(200, text="DGS10")
    _probe(echo, "FRED", "https://fred.stlouisfed.org/x", {"plain": True, "expect": "DGS10"})
    assert seen[0].startswith("python-httpx/")


def test_yahoo_errors_for_tiles_a_fallback_fills_are_reported_as_covered(tmp_path, monkeypatch):
    from dashboard import refresh
    from dashboard.config import load_config

    async def refused(client, symbols):
        index = [s for s in symbols if s.startswith("^")]  # Yahoo refuses the index symbols and serves the rest
        return {s: {"symbol": s, "price": 1.0} for s in symbols if s not in index}, {s: "429 Too Many Requests" for s in index}

    monkeypatch.setattr(refresh.yahoo, "fetch_quotes", refused)
    monkeypatch.delenv("TIINGO_API_KEY", raising=False)
    monkeypatch.delenv("ALPACA_API_KEY", raising=False)
    store = Store(tmp_path / "t.db")
    store.put("market_fallback", {"^GSPC": {"price": 1}, "^VIX": {"price": 1}})
    r = refresh.Refresher(load_config(), store)
    asyncio.run(r.refresh_quotes())
    status = store.get("status")["quotes"]
    assert status.get("covered") == ["^GSPC", "^VIX"]
    assert status["ok"] and "^GSPC" not in status["errors"] and "^RUT" in status["errors"]  # nothing fills ^RUT here


def test_yahoo_errors_for_tiles_shown_through_a_fund_are_covered_too(tmp_path, monkeypatch):
    from dashboard import refresh
    from dashboard.config import load_config

    async def refused(client, symbols):
        index = [s for s in symbols if s.startswith("^") or "=" in s]
        return {s: {"symbol": s, "price": 1.0} for s in symbols if s not in index}, {s: "429 Too Many Requests" for s in index}

    monkeypatch.setattr(refresh.yahoo, "fetch_quotes", refused)
    monkeypatch.delenv("TIINGO_API_KEY", raising=False)
    monkeypatch.delenv("ALPACA_API_KEY", raising=False)
    cfg = load_config()
    cfg["quotes"]["watchlist"] = ["SPY", "IWM"]  # the funds behind S&P futures and the Russell 2000
    store = Store(tmp_path / "t.db")
    asyncio.run(refresh.Refresher(cfg, store).refresh_quotes())
    status = store.get("status")["quotes"]
    assert {"ES=F", "^RUT"} <= set(status["covered"]) and "ES=F" not in status["errors"]
    assert "GC=F" in status["errors"]  # GLD was not quoted, so gold really is missing


def test_probe_reruns_when_the_host_list_changes(tmp_path, monkeypatch):
    store = Store(tmp_path / "t.db")
    runner = intel.Intel({"quotes": {}, "markets": []}, store)
    probe = next(j for j in runner.jobs if j.name == "probe")
    now = time.time()
    runner.meta["probe"] = {"ok": True, "at": now}
    store.put("intel:probe", {"at": now, "rows": [], "list": intel.PROBE_SIGNATURE})
    assert not runner.due(probe, now + 60)             # same list, checked a minute ago
    store.put("intel:probe", {"at": now, "rows": []})  # written by a version before the list was signed
    assert runner.due(probe, now + 60)
    store.put("intel:probe", {"at": now, "rows": [], "list": "an-older-list"})
    assert runner.due(probe, now + 60)
