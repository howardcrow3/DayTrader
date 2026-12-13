import datetime as dt

from dashboard.sources import tiingo


def test_parse_iex_uses_last_then_tngo_last():
    rows = [
        {"ticker": "AAPL", "last": 200.0, "tngoLast": 199.0, "prevClose": 190.0, "timestamp": "2026-12-11T21:00:00+00:00"},
        {"ticker": "spy", "last": None, "tngoLast": 705.29, "prevClose": 703.5, "timestamp": "2026-12-11T21:00:00+00:00"},
        {"ticker": "", "last": 1},
    ]
    q = tiingo.parse_iex(rows)
    assert set(q) == {"AAPL", "SPY"}
    assert q["AAPL"]["price"] == 200.0
    assert round(q["AAPL"]["change_pct"], 4) == round(10 / 190 * 100, 4)
    assert q["SPY"]["price"] == 705.29
    assert q["SPY"]["source"] == "tiingo-iex"


def test_symbol_budget_keeps_watchlist_and_caps_extras():
    month = dt.date.today().strftime("%Y-%m")
    seen = {"month": month, "symbols": ["A", "B"]}
    keep, rec = tiingo.within_symbol_budget(seen, ["A", "W", "X", "Y"], priority=["W"], cap=3)
    assert keep == ["A", "W"]  # W is priority; X and Y would exceed the cap
    assert rec["symbols"] == ["A", "B", "W"]


def test_symbol_budget_resets_each_month():
    keep, rec = tiingo.within_symbol_budget({"month": "2000-01", "symbols": ["A", "B", "C"]}, ["X"], [], cap=1)
    assert keep == ["X"]


def test_parse_prices_keeps_last_session_and_previous_close():
    from dashboard.sources import tiingo
    rows = [{"date": "2026-12-10T20:55:00.000Z", "close": 100.0},
            {"date": "2026-12-11T14:35:00.000Z", "close": 101.0},
            {"date": "2026-12-11T20:55:00.000Z", "close": 102.0},
            {"date": "bad", "close": 5}, {"date": "2026-12-11T21:00:00.000Z", "close": None}]
    pts, prev = tiingo.parse_prices(rows, keep_days=1)
    assert [p[1] for p in pts] == [101.0, 102.0] and prev == 100.0
    pts, prev = tiingo.parse_prices(rows)
    assert len(pts) == 3 and prev is None
