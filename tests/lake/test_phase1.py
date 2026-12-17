import io
import zipfile

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("pyarrow")

from lab.store import Store
from lake import jobs, master, pit, prices
from lake.sources import alpaca_actions, sec_tickers


# -- corporate actions ------------------------------------------------------------------------------
PAYLOAD = {"corporate_actions": {
    "forward_splits": [{"symbol": "NVDA", "cusip": "67066G104", "new_rate": 10, "old_rate": 1,
                        "process_date": "2024-06-10", "ex_date": "2024-06-10", "record_date": "2024-06-06"}],
    "cash_dividends": [{"symbol": "KO", "cusip": "191216100", "rate": 0.5, "special": False, "foreign": False,
                        "process_date": "2024-06-14", "ex_date": "2024-06-14"}],
    "name_changes": [{"old_symbol": "FB", "old_cusip": "30303M102", "new_symbol": "META",
                      "new_cusip": "30303M102", "process_date": "2022-06-09"}],
    "cash_mergers": [{"acquiree_symbol": "TWTR", "acquiree_cusip": "90184L102", "rate": 54.2,
                      "process_date": "2022-10-28", "effective_date": "2022-10-28"}],
}, "next_page_token": None}


def test_actions_parse_every_shape():
    df = alpaca_actions.parse(PAYLOAD).set_index("type")
    assert df.loc["forward_split", "symbol"] == "NVDA" and df.loc["forward_split", "new_rate"] == 10
    assert df.loc["forward_split", "known_at"] == "2024-06-10"
    assert df.loc["cash_dividend", "rate"] == 0.5
    nc = df.loc["name_change"]
    assert (nc["symbol"], nc["new_symbol"], nc["known_at"]) == ("FB", "META", "2022-06-09")
    assert df.loc["cash_merger", "symbol"] == "TWTR" and df.loc["cash_merger", "known_at"] == "2022-10-28"


def test_actions_fetch_follows_pages():
    pages = [{"corporate_actions": {"cash_dividends": PAYLOAD["corporate_actions"]["cash_dividends"]},
              "next_page_token": "t2"},
             {"corporate_actions": {"forward_splits": PAYLOAD["corporate_actions"]["forward_splits"]},
              "next_page_token": None}]
    seen = []

    class C:
        def _get(self, url, params):
            seen.append(params.get("page_token"))
            return pages[len(seen) - 1]

    df, raw = alpaca_actions.fetch(C(), "2024-06-01", "2024-06-30")
    assert seen == [None, "t2"] and len(df) == 2 and len(raw) == 2


def test_months_are_whole_and_past():
    import datetime as dt
    assert jobs.months("2016-01-01", dt.date(2016, 4, 15)) == ["2016-01", "2016-02", "2016-03"]
    assert jobs.months("2016-01-01", dt.date(2016, 1, 15)) == []


def test_actions_backfill_resumes(tmp_path):
    import datetime as dt
    store = Store(tmp_path / "s")
    calls = []

    class C:
        def _get(self, url, params):
            calls.append(params["start"])
            return {"corporate_actions": {}, "next_page_token": None}

    jobs.actions_backfill(store, C(), "2016-01-01", dt.date(2016, 3, 2))
    jobs.actions_backfill(store, C(), "2016-01-01", dt.date(2016, 3, 2))
    assert calls == ["2016-01-01", "2016-02-01"]


# -- SEC ticker observations -----------------------------------------------------------------------
def form345_zip(rows):
    head = "ACCESSION_NUMBER\tFILING_DATE\tISSUERCIK\tISSUERNAME\tISSUERTRADINGSYMBOL\n"
    body = "".join(f"{a}\t{d}\t{c}\t{n}\t{s}\n" for a, d, c, n, s in rows)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("SUBMISSION.tsv", head + body)
    return buf.getvalue()


def test_form345_ticker_observations():
    data = form345_zip([("a1", "02-JAN-2022", "1326801", "Meta", "FB"),
                        ("a2", "20-JUN-2022", "1326801", "Meta", "meta"),
                        ("a3", "21-JUN-2022", "1326801", "Meta", "META"),
                        ("a4", "21-JUN-2022", "1326801", "Meta", "NONE")])
    obs = sec_tickers.parse_form345(data).set_index("symbol")
    assert set(obs.index) == {"FB", "META"}
    assert obs.loc["META", "n"] == 2 and obs.loc["META", "first"] == "2022-06-20"


def test_current_tickers():
    df = sec_tickers.parse_current({"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple Inc."},
                                    "1": {"cik_str": 1652044, "ticker": "GOOGL", "title": "Alphabet"},
                                    "2": {"cik_str": 1652044, "ticker": "GOOG", "title": "Alphabet"},
                                    "3": {"cik_str": 1067983, "ticker": "BRK.B", "title": "Berkshire"}}, "2026-12-17")
    assert set(df["symbol"]) == {"AAPL", "GOOGL", "GOOG", "BRK-B"}


# -- security master -------------------------------------------------------------------------------
def obs(rows):
    return pd.DataFrame(rows, columns=sec_tickers.OBS)


OBS = obs([
    # Meta: FB until mid 2022, then META (a ticker change: one security)
    (1326801, "FB", "2016-01-05", "2022-06-01", 300, "Meta", "form345"),
    (1326801, "META", "2022-06-20", "2026-11-30", 200, "Meta", "form345"),
    (1326801, "META", "2026-12-17", "2026-12-17", 1, "Meta", "sec_current"),
    # Alphabet: two classes at once (two securities)
    (1652044, "GOOGL", "2015-10-02", "2026-11-30", 400, "Alphabet", "form345"),
    (1652044, "GOOG", "2015-10-02", "2026-11-30", 380, "Alphabet", "form345"),
    # FB reused by another company after Meta gave it up
    (9999999, "FB", "2024-03-01", "2026-10-01", 20, "Newco", "form345"),
    # a filer's typo: one filing
    (1111111, "AAPL", "2019-05-01", "2019-05-01", 1, "Typo", "form345"),
    (320193, "AAPL", "2016-01-05", "2026-11-30", 500, "Apple", "form345"),
    # Twitter, delisted 2022
    (1418091, "TWTR", "2016-01-05", "2022-10-20", 250, "Twitter", "form345"),
])
ACTIONS = alpaca_actions.parse({"corporate_actions": {"name_changes": [
    {"old_symbol": "OLDETF", "old_cusip": "x", "new_symbol": "NEWETF", "new_cusip": "y", "process_date": "2021-03-01"}]}})


@pytest.fixture
def m():
    return master.build(OBS, ["AAPL", "META", "GOOG", "GOOGL", "SPY", "FRC", "NEWETF", "OLDETF"], ACTIONS)


def test_ticker_change_keeps_one_id(m):
    assert master.resolve(m, "FB", "2019-01-02") == master.resolve(m, "META", "2025-01-02") == "C0001326801"


def test_reused_symbol_goes_to_the_new_company(m):
    assert master.resolve(m, "FB", "2025-01-02") == "C0009999999"
    assert master.resolve(m, "FB", "2024-02-29") == "C0001326801"


def test_share_classes_get_separate_ids(m):
    a, b = master.resolve(m, "GOOGL", "2020-01-02"), master.resolve(m, "GOOG", "2020-01-02")
    assert (a, b) == ("C0001652044-GOOGL", "C0001652044")


def test_typos_are_ignored_and_no_cik_gets_symbol_id(m):
    assert master.resolve(m, "AAPL", "2019-05-01") == "C0000320193"
    assert master.resolve(m, "FRC", "2020-01-02") == "S-FRC"
    assert master.resolve(m, "SPY", "2020-01-02") == "S-SPY"


def test_name_change_links_symbol_ids(m):
    assert master.resolve(m, "OLDETF", "2020-01-02") == master.resolve(m, "NEWETF", "2022-01-03") == "S-OLDETF"


def test_delisted_company_keeps_its_id(m):
    assert master.resolve(m, "TWTR", "2018-01-02") == "C0001418091"


# -- prices and look-ahead -------------------------------------------------------------------------
def bars(symbol, dates, closes):
    return pd.DataFrame({"date": dates, "symbol": symbol, "open": closes, "high": closes, "low": closes,
                         "close": closes, "volume": 100.0})


def acts(rows):
    return alpaca_actions.parse({"corporate_actions": rows})


def test_split_adjusts_only_once_it_has_gone_ex():
    b = bars("NVDA", ["2024-06-06", "2024-06-07", "2024-06-10", "2024-06-11"], [1200.0, 1210.0, 121.0, 122.0])
    a = acts({"forward_splits": PAYLOAD["corporate_actions"]["forward_splits"]})
    before = prices.adjusted_as_of(b, a, "2024-06-07")
    assert list(before["close"]) == [1200.0, 1210.0]          # split not yet known
    after = prices.adjusted_as_of(b, a, "2024-06-11")
    assert list(after["close"]) == pytest.approx([120.0, 121.0, 121.0, 122.0])
    assert list(after["volume"]) == [1000.0, 1000.0, 100.0, 100.0]


def test_cash_dividend_factor_uses_prior_close():
    b = bars("KO", ["2024-06-12", "2024-06-13", "2024-06-14"], [60.0, 50.0, 49.5])
    a = acts({"cash_dividends": PAYLOAD["corporate_actions"]["cash_dividends"]})
    adj = prices.adjusted_as_of(b, a, "2024-06-14")
    assert list(adj["close"]) == pytest.approx([60.0 * 0.99, 50.0 * 0.99, 49.5])


def test_cut_and_rebuild_passes_for_as_of_builder_and_catches_a_leaky_one(monkeypatch):
    dates = list(pd.bdate_range("2024-05-01", "2024-07-31").strftime("%Y-%m-%d"))
    closes = [1000.0 + i for i in range(len(dates))]
    closes = [c / 10 if d >= "2024-06-10" else c for c, d in zip(closes, dates)]
    b = bars("NVDA", dates, closes)
    a = acts({"forward_splits": PAYLOAD["corporate_actions"]["forward_splits"]})
    cuts = pit.cutoffs(b, 6)
    assert pit.check_prices(b, a, cuts) == []

    real = prices.factors

    def leaky(bars_, actions, as_of):   # ignores as_of: uses every action ever
        return real(bars_, actions, "9999-12-31")
    monkeypatch.setattr(prices, "factors", leaky)
    assert pit.check_prices(b, a, cuts) != []


def test_history_follows_ticker_change_and_prefers_alpaca(tmp_path, m):
    store = Store(tmp_path / "lake")
    jobs.lab_data.write_part(store, 2022, "p0000", pd.concat([
        bars("FB", ["2022-06-01", "2022-06-08"], [190.0, 195.0]),
        bars("META", ["2022-06-09", "2022-06-10"], [196.0, 197.0]),
    ]), prices.RAW_ROOT)
    h = prices.history(store, m, "C0001326801")
    assert list(h["date"]) == ["2022-06-01", "2022-06-08", "2022-06-09", "2022-06-10"]
    assert list(h["symbol"]) == ["FB", "FB", "META", "META"]
    fill = bars("TWTR", ["2022-10-27"], [53.7])
    t = prices.history(store, master.build(OBS, ["TWTR"], ACTIONS), "C0001418091", fill=fill)
    assert list(t["source"]) == ["fill"] and len(t) == 1
