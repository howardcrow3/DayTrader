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
