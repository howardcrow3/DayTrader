import io
import zipfile
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")  # the lab's deps live in lab/requirements.txt, not the dashboard's
pd = pytest.importorskip("pandas")

from lab import data, engine, gates, ledger, runner, stats
from lab.settings import load as load_settings
from lab.sources import alpaca_bars, dolthub, sec_form345
from lab.store import Store

STRATS = Path(__file__).resolve().parents[2] / "lab" / "strategies"


def prices(n_days=2600, n_sym=12, seed=0, start="2016-01-04", drift=0.0003):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(start, periods=n_days)
    rets = rng.normal(drift, 0.012, size=(n_days, n_sym))
    cols = [f"S{i:02d}" for i in range(n_sym)]
    return pd.DataFrame(100 * np.cumprod(1 + rets, axis=0), index=idx, columns=cols)


class Mod:
    """A strategy module made in a test."""
    def __init__(self, fn, params=None, costs=None):
        self.NAME, self.CARD = "t", "H-T"
        self.PARAMS = params or {}
        self.COSTS = costs or {"fee_bps": 1, "slippage_bps": 2}
        self.weights = fn


# -- stats -------------------------------------------------------------------
def test_sharpe_and_tstat():
    r = pd.Series([0.01, -0.005, 0.007, 0.002] * 100)
    assert stats.sharpe(r) > 0
    assert stats.t_stat(r) == pytest.approx(r.mean() / r.std() * np.sqrt(len(r)))
    assert stats.max_drawdown(pd.Series([0.1, -0.5, 0.2])) == pytest.approx(0.5)


def test_deflated_sharpe_falls_with_more_trials():
    rng = np.random.default_rng(1)
    r = pd.Series(rng.normal(0.0008, 0.01, 750))
    one = stats.deflated_sharpe(r, 1)
    many = stats.deflated_sharpe(r, 1000)
    assert 0 <= many < one <= 1


# -- engine ------------------------------------------------------------------
def test_engine_delays_trades_and_charges_costs():
    close = pd.DataFrame({"A": [100, 110, 121, 133.1]}, index=pd.bdate_range("2020-01-01", periods=4))
    w = pd.DataFrame({"A": [1.0, 1.0, 1.0, 1.0]}, index=close.index)
    pnl, held = engine.simulate(w, close, {"fee_bps": 0, "slippage_bps": 10}, lag=1)
    # decided day 0, traded at close of day 1, earns day 2 and 3
    assert list(held["A"]) == [0, 0, 1, 1]
    assert pnl.iloc[2] == pytest.approx(0.10 - 0.001)
    assert pnl.iloc[3] == pytest.approx(0.10)


def test_lookahead_is_caught():
    ctx = engine.Context(prices(400, 3), prices(400, 3))
    cheat = Mod(lambda c: (c.close.shift(-1) > c.close).astype(float))
    ok, bad = engine.lookahead_ok(cheat, ctx, {}, 4)
    assert not ok and bad
    fair = Mod(lambda c: (c.close > c.close.shift(20)).astype(float))
    assert engine.lookahead_ok(fair, ctx, {}, 4)[0]


def test_noise_strategy_is_killed():
    ctx = engine.Context(prices(), prices())
    noise = Mod(lambda c, lb: (c.close.pct_change(lb, fill_method=None) > 0).astype(float), {"lb": [5, 20, 60]})
    res = engine.run(noise, ctx)
    dsr = stats.deflated_sharpe(res["oos_returns"], 50)
    assert gates.judge(res, dsr)["verdict"] == "KILL"


def test_module_rules():
    bad = Mod(lambda c, a, b, d, e: None, {"a": [1], "b": [1], "d": [1], "e": [1]}, {"fee_bps": 0})
    problems = engine.check_module(bad)
    assert any("parameters" in p for p in problems) and any("costs" in p for p in problems)


def test_seed_strategies_have_no_lookahead():
    close = prices(700, 12)
    sectors = ["XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY", "SPY"]
    close.columns = sectors
    mom = engine.load_strategy(STRATS / "H-0002_sector_momentum.py")
    ctx = engine.Context(close, close)
    assert engine.lookahead_ok(mom, ctx, {"lookback": 126, "skip": 21}, 6)[0]

    ins = engine.load_strategy(STRATS / "H-0001_insider_buys.py")
    ev = pd.DataFrame({"accession": ["a", "b", "c"], "filed": ["2016-06-01", "2017-01-10", "2017-05-02"],
                       "trade_date": ["2016-05-30"] * 3, "symbol": ["XLB", "XLE", "XLB"],
                       "value": [300_000, 2_000_000, 500_000], "owner": ["x"] * 3, "role": ["CEO", "Director", "CFO"],
                       "top_role": [True, False, True]})
    ctx = engine.Context(close, close, {"insider_buys": ev})
    w = ins.weights(ctx, min_value=250_000, hold_days=21, top_role_only=False)
    assert w.loc["2016-06-01", "XLB"] == 1.0 and w.loc["2016-05-31", "XLB"] == 0.0
    assert engine.lookahead_ok(ins, ctx, {"min_value": 250_000, "hold_days": 21, "top_role_only": False}, 6)[0]


# -- sources -----------------------------------------------------------------
def test_alpaca_parsers():
    df = alpaca_bars.parse_bars({"bars": {"BRK.B": [{"t": "2020-01-02T05:00:00Z", "o": 1, "h": 2, "l": 0.5,
                                                     "c": 1.5, "v": 10}]}})
    assert df.iloc[0]["symbol"] == "BRK-B" and df.iloc[0]["date"] == "2020-01-02"
    a = alpaca_bars.parse_assets([{"symbol": "SIVB", "status": "inactive", "class": "us_equity", "tradable": False}])
    assert a.iloc[0]["status"] == "inactive"


def test_dolthub_query_and_parse():
    q = dolthub.query_for("BRK-B", "2023-01-01", "2023-04-01")
    assert "act_symbol = 'BRK.B'" in q and "`date` >= '2023-01-01'" in q and "ORDER BY" not in q
    with pytest.raises(ValueError):
        dolthub.query_for("X'; DROP", "2023-01-01", "2023-04-01")
    with pytest.raises(ValueError):
        dolthub.query_for("SIVB", "2023-01-01' OR 1=1 --", "2023-04-01")
    import datetime as dt
    assert dolthub.quarters("2016-02-15", dt.date(2016, 12, 1)) == [
        ("2016-01-01", "2016-04-01"), ("2016-04-01", "2016-07-01"), ("2016-07-01", "2016-10-01"),
        ("2016-10-01", "2017-01-01")]
    df = dolthub.parse_rows({"query_execution_status": "Success", "rows": [
        {"date": "2023-03-09", "act_symbol": "SIVB", "open": "1", "high": "2", "low": "1", "close": "1.5",
         "volume": "100"}]})
    assert df.iloc[0]["symbol"] == "SIVB" and df.iloc[0]["close"] == 1.5


def _form345_zip() -> bytes:
    sub = ("ACCESSION_NUMBER\tFILING_DATE\tPERIOD_OF_REPORT\tISSUERTRADINGSYMBOL\tDOCUMENT_TYPE\tAFF10B5ONE\n"
           "1\t05-MAR-2024\t04-MAR-2024\tabc\t4\t0\n"
           "2\t06-MAR-2024\t04-MAR-2024\tXYZ\t4\t1\n"
           "3\t07-MAR-2024\t04-MAR-2024\tQQQ\t4\t0\n")
    trans = ("ACCESSION_NUMBER\tTRANS_DATE\tTRANS_CODE\tTRANS_SHARES\tTRANS_PRICEPERSHARE\tTRANS_ACQUIRED_DISP_CD\n"
             "1\t04-MAR-2024\tP\t10000\t20\tA\n1\t04-MAR-2024\tP\t5000\t20\tA\n"
             "2\t04-MAR-2024\tP\t50000\t20\tA\n3\t04-MAR-2024\tS\t50000\t20\tD\n")
    own = ("ACCESSION_NUMBER\tRPTOWNERNAME\tRPTOWNER_RELATIONSHIP\tRPTOWNER_TITLE\n"
           "1\tJane Doe\tOfficer\tChief Executive Officer\n2\tJohn\tDirector\t\n3\tAl\tDirector\t\n")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("SUBMISSION.tsv", sub)
        z.writestr("NONDERIV_TRANS.tsv", trans)
        z.writestr("REPORTINGOWNER.tsv", own)
    return buf.getvalue()


def test_sec_form345_keeps_open_market_buys_only():
    df = sec_form345.parse_zip(_form345_zip(), min_value=250_000)
    assert list(df["symbol"]) == ["ABC"]  # XYZ is a 10b5-1 plan, QQQ a sale
    row = df.iloc[0]
    assert row["value"] == 300_000 and row["filed"] == "2024-03-05" and bool(row["top_role"])


# -- store, ledger, runner ---------------------------------------------------
class FakeS3:
    class exceptions:
        class NoSuchKey(Exception):
            pass

    def __init__(self):
        self.objects = {}

    def put_object(self, Bucket, Key, Body):
        self.objects[Key] = Body

    def head_object(self, Bucket, Key):
        if Key not in self.objects:
            raise self.exceptions.NoSuchKey()
        return {}

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise self.exceptions.NoSuchKey()
        return {"Body": io.BytesIO(self.objects[Key])}

    def list_objects_v2(self, Bucket, Prefix, **kw):
        return {"Contents": [{"Key": k} for k in self.objects if k.startswith(Prefix)], "IsTruncated": False}


def test_store_mirrors_to_s3(tmp_path):
    s3 = FakeS3()
    a = Store(tmp_path / "a", "bucket", "lab", client=s3)
    a.put_frame("bars/alpaca/2020.parquet", pd.DataFrame({"x": [1, 2]}))
    a.put_json("ledger/ledger.json", [{"k": 1}])
    assert "lab/bars/alpaca/2020.parquet" in s3.objects
    b = Store(tmp_path / "b", "bucket", "lab", client=s3)  # a rebuilt server: empty disk
    assert list(b.get_frame("bars/alpaca/2020.parquet")["x"]) == [1, 2]
    assert b.keys("bars/") == ["bars/alpaca/2020.parquet"]
    assert b.get_json("ledger/ledger.json") == [{"k": 1}]


def _seed_store(store: Store, close: pd.DataFrame):
    long = close.stack().rename("close").reset_index()
    long.columns = ["date", "symbol", "close"]
    long["date"] = long["date"].dt.strftime("%Y-%m-%d")
    for c in ("open", "high", "low"):
        long[c] = long["close"]
    long["volume"] = 1e6
    for year, part in long.groupby(long["date"].str[:4]):
        data.write_part(store, int(year), "p0000", part[alpaca_bars.COLUMNS])


def test_runner_records_trials_once(tmp_path):
    store = Store(tmp_path / "s")
    close = prices(2600, 11, seed=3)
    close.columns = ["XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY"]
    _seed_store(store, close)
    folder = tmp_path / "strats"
    folder.mkdir()
    (folder / "H-0002_sector_momentum.py").write_text((STRATS / "H-0002_sector_momentum.py").read_text())
    s = load_settings()
    first = runner.run_new(store, s, folder)
    assert len(first) == 1 and first[0]["trials"] == 4 and first[0]["verdict"] in ("PASS", "KILL")
    assert runner.run_new(store, s, folder) == []  # same file: not re-run
    (folder / "H-0002_sector_momentum.py").write_text(
        (STRATS / "H-0002_sector_momentum.py").read_text() + "\n# edited\n")
    runner.run_new(store, s, folder)
    entries = ledger.load(store)
    assert ledger.total_trials(entries) == 8
    md = runner.write_summary(store)
    assert "2 strategies tested, 8 trials counted" in md


def test_coverage_reports_sources(tmp_path):
    store = Store(tmp_path / "s")
    _seed_store(store, prices(30, 2))
    store.put_frame("bars/dolthub/fill.parquet", pd.DataFrame(
        {"date": ["2023-03-09"], "symbol": ["SIVB"], "open": [1.0], "high": [1.0], "low": [1.0], "close": [1.0],
         "volume": [1.0]}))
    cov = data.coverage(store, ["S00", "SIVB"])
    got = {(r.symbol, r.source): r.rows for r in cov.itertuples()}
    assert got[("S00", "alpaca")] == 30 and got[("SIVB", "fill")] == 1 and got[("SIVB", "alpaca")] == 0
    panel = data.load_panel(store, ["S00", "SIVB"], "2016-01-01")
    assert set(panel["close"].columns) == {"S00", "SIVB"}


def test_a_real_edge_can_pass():
    rng = np.random.default_rng(7)
    n, k = 2600, 12
    e = rng.normal(0, 0.01, size=(n, k))
    r = np.zeros_like(e)
    for t in range(2, n):
        r[t] = 0.4 * r[t - 2] + e[t]  # today's move predicts the one two days later
    idx = pd.bdate_range("2016-01-04", periods=n)
    close = pd.DataFrame(100 * np.cumprod(1 + r, axis=0), index=idx, columns=[f"S{i}" for i in range(k)])
    edge = Mod(lambda c: np.sign(c.close.pct_change(fill_method=None)).fillna(0) / k)
    res = engine.run(edge, engine.Context(close, close))
    dsr = stats.deflated_sharpe(res["oos_returns"], 10)
    verdict = gates.judge(res, dsr)
    assert verdict["verdict"] == "PASS", verdict


def test_store_s3_only_keeps_nothing_on_disk(tmp_path):
    s3 = FakeS3()
    st = Store(tmp_path / "c", "bucket", "lab", client=s3, keep_local=False)
    st.put_frame("bars/alpaca/2021.parquet", pd.DataFrame({"x": [1]}))
    assert st.exists("bars/alpaca/2021.parquet") and not st.exists("bars/alpaca/1999.parquet")
    assert list(st.get_frame("bars/alpaca/2021.parquet")["x"]) == [1]
    assert not any((tmp_path / "c").rglob("*.parquet"))


def test_alpaca_skips_bad_symbols_in_a_rejected_batch():
    import httpx
    asked = []

    def handler(request):
        syms = request.url.params["symbols"].split(",")
        asked.append(syms)
        if "BADX" in syms:
            return httpx.Response(400, json={"message": "invalid symbol: BADX"})
        return httpx.Response(200, json={"bars": {s: [{"t": "2020-01-02T05:00:00Z", "o": 1, "h": 1, "l": 1,
                                                        "c": 1, "v": 1}] for s in syms}})

    c = alpaca_bars.Client("k", "s", per_minute=60000, http=httpx.Client(transport=httpx.MockTransport(handler)))
    df = c.bars(["AAA", "BADX", "CCC", "DDD", "0029900E0"], "2020-01-01", "2020-01-03")
    assert sorted(df["symbol"]) == ["AAA", "CCC", "DDD"]
    assert all("0029900E0" not in a for a in asked)  # CUSIP-like ids never sent
    assert not alpaca_bars.valid("0029900E0") and alpaca_bars.valid("BRK.B")


def test_backfill_writes_parts_for_listed_symbols_and_resumes(tmp_path, monkeypatch):
    store = Store(tmp_path / "s")
    monkeypatch.setattr(data, "PART_SYMBOLS", 2)
    store.put_frame("universe/assets.parquet", pd.DataFrame({
        "symbol": ["AAA", "BBB", "CCC", "OTCX"], "name": "", "exchange": ["NYSE", "NASDAQ", "ARCA", "OTC"],
        "status": "active", "tradable": True}))
    calls = []

    class FakeClient:
        def bars(self, symbols, start, end):
            calls.append(tuple(symbols))
            return pd.DataFrame({"date": [start] * len(symbols), "symbol": symbols, "open": 1.0, "high": 1.0,
                                 "low": 1.0, "close": 1.0, "volume": 1.0})

    import datetime as dt
    today = dt.date(2017, 3, 1)
    assert data.backfill(store, FakeClient(), "2016-01-01", today) == [2016, 2017]
    assert all("OTCX" not in c for c in calls)
    assert data.bar_keys(store, 2016) == ["bars/alpaca/2016/p0000.parquet", "bars/alpaca/2016/p0001.parquet"]
    calls.clear()
    assert data.backfill(store, FakeClient(), "2016-01-01", today) == []  # resumes: nothing to do
    assert calls == []
    bars = data.read_bars(store, range(2016, 2018), ["AAA", "CCC"])
    assert sorted(bars["symbol"].unique()) == ["AAA", "CCC"]


def test_dolthub_timeouts_skip_the_symbol_without_failing(tmp_path):
    import datetime as dt
    import httpx
    calls = {"n": 0}

    def handler(request):
        calls["n"] += 1
        q = request.url.params["q"]
        if "BBBY" in q:
            return httpx.Response(200, json={"query_execution_status": "Error",
                                             "query_execution_message": "query error: context deadline exceeded"})
        return httpx.Response(200, json={"query_execution_status": "Success", "rows": [
            {"date": q.split("'")[1], "act_symbol": "SIVB", "open": 1, "high": 1, "low": 1, "close": 1,
             "volume": 1}]})

    http = httpx.Client(transport=httpx.MockTransport(handler))
    assert dolthub.bars("BBBY", http=http, today=dt.date(2016, 5, 1), wait=0) is None
    got = dolthub.bars("SIVB", http=http, today=dt.date(2016, 5, 1), wait=0)
    assert list(got["date"]) == ["2016-01-01", "2016-04-01"]


# --- delisted fill: Tiingo first, DoltHub fallback -------------------------

def test_tiingo_parse_uses_adjusted_prices():
    from lab.sources import tiingo_daily
    df = tiingo_daily.parse("SIVB", [{"date": "2023-03-09T00:00:00.000Z", "open": 300, "close": 106,
                                      "adjOpen": 290.0, "adjHigh": 291.0, "adjLow": 100.0,
                                      "adjClose": 105.0, "adjVolume": 1000}])
    assert list(df.columns) == tiingo_daily.COLUMNS
    assert df.iloc[0]["date"] == "2023-03-09" and df.iloc[0]["close"] == 105.0


def _fill_store(tmp_path):
    from lab.store import Store
    return Store(tmp_path, bucket=None, prefix="lab")


def test_fill_prefers_tiingo_and_respects_budget(tmp_path, monkeypatch):
    import datetime as dt
    import pandas as pd
    from lab import data
    from lab.sources import dolthub, tiingo_daily
    store = _fill_store(tmp_path)
    calls = {"tiingo": [], "dolthub": []}

    def fake_tiingo(sym, token, start):
        calls["tiingo"].append(sym)
        return pd.DataFrame([("2023-01-03", sym, 1.0, 1.0, 1.0, 1.0, 10.0)], columns=tiingo_daily.COLUMNS)

    def fake_dolt(sym, db, start):
        calls["dolthub"].append(sym)
        return pd.DataFrame(columns=dolthub.COLUMNS)

    monkeypatch.setattr(tiingo_daily, "bars", fake_tiingo)
    monkeypatch.setattr(dolthub, "bars", fake_dolt)
    fill = data.fill_delisted(store, ["AAA", "BBB", "CCC"], "db", tiingo_token="t", tiingo_budget=2,
                              today=dt.date(2026, 12, 1))
    assert calls["tiingo"] == ["AAA", "BBB"]          # budget of 2 distinct tickers
    assert calls["dolthub"] == ["CCC"]                # the rest falls back
    assert set(fill["symbol"]) == {"AAA", "BBB"}
    assert store.get_json("bars/dolthub/empty.json") == ["CCC"]
    usage = store.get_json("bars/tiingo/usage.json")
    assert usage["2026-12"] == ["AAA", "BBB"] and len(usage["calls"]) == 2


def test_fill_does_not_mark_empty_when_dolthub_fails(tmp_path, monkeypatch):
    import pandas as pd
    from lab import data
    from lab.sources import dolthub, tiingo_daily
    store = _fill_store(tmp_path)
    monkeypatch.setattr(tiingo_daily, "bars", lambda *a, **k: pd.DataFrame(columns=tiingo_daily.COLUMNS))
    monkeypatch.setattr(dolthub, "bars", lambda *a, **k: None)
    data.fill_delisted(store, ["AAA"], "db", tiingo_token="t")
    assert not store.get_json("bars/dolthub/empty.json")   # retried next run


def test_empty_events_are_data_missing_not_a_kill(tmp_path, monkeypatch):
    import types
    import pandas as pd
    import pytest
    from lab import runner
    monkeypatch.setitem(runner.EVENT_LOADERS, "insider_buys", lambda store: pd.DataFrame(columns=["symbol"]))
    mod = types.SimpleNamespace(EVENTS=["insider_buys"], universe=lambda ev: [])
    with pytest.raises(runner.DataMissing, match="insider"):
        runner.build_context(mod, None, "2016-01-01")


def test_fill_stops_at_tiingo_hourly_cap(tmp_path, monkeypatch):
    import pandas as pd
    from lab import data
    from lab.sources import dolthub, tiingo_daily
    store = _fill_store(tmp_path)
    got = []
    monkeypatch.setattr(tiingo_daily, "bars", lambda sym, *a, **k: got.append(sym) or pd.DataFrame(
        [("2023-01-03", sym, 1.0, 1.0, 1.0, 1.0, 1.0)], columns=tiingo_daily.COLUMNS))
    monkeypatch.setattr(dolthub, "bars", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no dolthub")))
    syms = [f"S{i}" for i in range(10)]
    data.fill_delisted(store, syms, "db", tiingo_token="t", tiingo_per_hour=3, now=1_000_000.0)
    assert got == ["S0", "S1", "S2"]
    data.fill_delisted(store, syms, "db", tiingo_token="t", tiingo_per_hour=3, now=1_000_100.0)
    assert len(got) == 3                       # same hour: nothing more
    data.fill_delisted(store, syms, "db", tiingo_token="t", tiingo_per_hour=3, tiingo_per_day=5,
                       now=1_004_000.0)
    assert got[3:] == ["S3", "S4"]             # next hour, but the daily cap of 5 stops it


# -- breadth -----------------------------------------------------------------
def test_breadth_counts_each_measure():
    from lab import breadth
    idx = pd.bdate_range("2025-01-01", periods=300)
    up = pd.Series(np.linspace(10, 40, 300), index=idx)          # rising all year: above both averages, new high
    down = pd.Series(np.linspace(40, 10, 300), index=idx)        # falling all year: below both, new low
    close = pd.DataFrame({f"U{i}": up * (1 + i / 100) for i in range(15)} | {f"D{i}": down * (1 + i / 100) for i in range(10)}
                         | {"PENNY": pd.Series(np.linspace(1, 2, 300), index=idx)})  # rising, but under the price floor
    out = breadth.compute(close, min_price=5.0, history=30)
    last = out["latest"]
    assert out["as_of"] == idx[-1].date().isoformat() and len(out["history"]) == 30
    assert last["universe"] == 25 and last["advancers"] == 15 and last["decliners"] == 10
    assert last["above50"] == 60.0 and last["above200"] == 60.0
    assert last["highs"] == 15 and last["lows"] == 10
    assert out["history"][-1]["ad_line"] - out["history"][-2]["ad_line"] == 5


def test_breadth_needs_history_and_reads_back_from_the_store(tmp_path):
    from lab import breadth
    assert breadth.compute(prices(n_days=30)) is None
    store = Store(tmp_path)
    close = prices(n_days=400, n_sym=30, start="2025-06-02")
    bars = close.stack().rename("close").reset_index()
    bars.columns = ["date", "symbol", "close"]
    bars["date"] = bars["date"].dt.date.astype(str)
    bars["open"] = bars["close"]
    for year, part in bars.groupby(bars["date"].str[:4]):
        store.put_frame(f"bars/alpaca/{year}/p0000.parquet", part)
    # a later update file: one more day for every symbol, and a corrected last day for one of them
    extra = close.index[-1] + pd.offsets.BDay(1)
    upd = pd.DataFrame({"date": [str(extra.date())] * 30 + [str(close.index[-1].date())], "symbol": list(close.columns) + ["S00"],
                        "close": [50.0] * 30 + [77.0]})
    upd["open"] = upd["close"]
    store.put_frame(f"bars/alpaca/{extra.year}/u{extra:%Y%m%d}.parquet", upd)
    panel = breadth.close_panel(store, None, "2025-01-01", str(extra.date()))
    assert panel.shape == (401, 30) and panel.index.is_monotonic_increasing and str(panel.dtypes.iloc[0]) == "float32"
    assert panel.iloc[-1]["S05"] == 50.0 and panel.iloc[-2]["S00"] == 77.0
    assert abs(panel.iloc[-2]["S05"] - close.iloc[-1]["S05"]) < 1e-3
    out = breadth.write(store, tmp_path, today=close.index[-1].date(), min_price=5.0)
    assert out["universe"] == 30 and store.get_json(breadth.KEY)["as_of"] == out["as_of"]
    assert (tmp_path / breadth.KEY).exists()


def test_fill_retries_an_empty_symbol_under_its_alias(tmp_path, monkeypatch):
    from lab import data
    from lab.sources import dolthub, tiingo_daily
    store = _fill_store(tmp_path)
    store.put_json("bars/dolthub/empty.json", ["BBBY"])     # tried before under its own ticker
    asked = []

    def fake(sym, *a, **k):
        asked.append(sym)
        return pd.DataFrame([("2023-01-03", sym, 1.0, 1.0, 1.0, 1.0, 1.0)], columns=tiingo_daily.COLUMNS)

    monkeypatch.setattr(tiingo_daily, "bars", fake)
    monkeypatch.setattr(dolthub, "bars", lambda *a, **k: None)
    fill = data.fill_delisted(store, ["BBBY"], "db", tiingo_token="t", aliases={"BBBY": "BBBYQ"})
    assert asked == ["BBBYQ"] and list(fill["symbol"]) == ["BBBY"]


def test_trim_fill_cuts_after_delisting_but_keeps_the_crash():
    from lab import data
    days = pd.bdate_range("2023-01-02", periods=200).strftime("%Y-%m-%d")
    frc = pd.DataFrame({"date": days, "symbol": "FRC", "close": [30.0] * 80 + [3.0] * 120})
    frc[["open", "high", "low", "volume"]] = 1.0
    out = data.trim_fill(frc, {"FRC": days[80]})
    assert len(out) == 80 + data.TAIL_DAYS and out["close"].iloc[-1] == 3.0   # the crash stays in


def test_trim_fill_penny_rule_and_untouched_names():
    from lab import data
    days = pd.bdate_range("2020-01-01", periods=300).strftime("%Y-%m-%d")
    shell = pd.DataFrame({"date": days, "symbol": "ZZZ", "close": [10.0] * 100 + [0.2] * 200})
    ok = pd.DataFrame({"date": days, "symbol": "OK", "close": [10.0] * 290 + [0.5] * 10})
    out = data.trim_fill(pd.concat([shell, ok]), {})
    assert (out["symbol"] == "ZZZ").sum() == 100 + data.PENNY_DAYS + data.TAIL_DAYS
    assert (out["symbol"] == "OK").sum() == 300                # under $1 for only 10 days: kept


def test_write_summary_leaves_a_local_copy_for_the_dashboard(tmp_path):
    import json
    from lab import runner
    store = Store(tmp_path / "s")
    md = runner.write_summary(store, tmp_path / "local")
    out = json.loads((tmp_path / "local" / runner.PUBLIC_KEY).read_text())
    assert out["summary"] == md and out["entries"] == []
