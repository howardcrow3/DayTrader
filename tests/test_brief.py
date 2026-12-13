"""The brief: sentences filled in from stored numbers, with missing data left out, never invented."""
import datetime as dt

from fastapi.testclient import TestClient

from dashboard import brief
from dashboard.app import create_app
from dashboard.config import load_config
from dashboard.db import Store

NOW = dt.datetime(2026, 12, 14, 14, 0, tzinfo=dt.timezone.utc).timestamp()   # Monday 9:00 AM in New York
TODAY = dt.date(2026, 12, 14)


def tile(label, symbol, chg=None, **q):
    return {"label": label, "symbol": symbol, "quote": None if chg is None else {"change_pct": chg, **q}}


def test_markets_line_names_indexes_funds_and_sectors():
    tiles = [tile("S&P 500", "^GSPC", 0.42, source="fred"), tile("Nasdaq", "^IXIC", -0.71, source="fred"), tile("Dow", "^DJI"),
             tile("Russell 2000", "^RUT", 1.04, proxy="IWM"), tile("VIX", "^VIX", 5.0)]
    sectors = [tile("Technology", "XLK", 1.2), tile("Energy", "XLE", -0.9), tile("Financials", "XLF", 0.3), tile("Utilities", "XLU", 0.5, stale=True)]
    text = brief.markets_line(tiles, sectors)
    assert text == ("S&P 500 +0.4%, Nasdaq −0.7%, Russell 2000 +1.0% (via IWM). "
                    "2 of 3 sectors higher; Technology strongest (+1.2%), Energy weakest (−0.9%).")
    assert brief.markets_line(tiles[:2], []) == "S&P 500 +0.4%, Nasdaq −0.7% at the last close."
    assert brief.markets_line([tile("Dow", "^DJI")], sectors[:2]) is None  # nothing known, nothing said


def test_mood_and_rates_lines():
    fg, regime = {"score": 31, "label": "Fear"}, {"verdict": "Defensive", "bullish": 3, "known": 7}
    b = {"market": {"latest": {"above50": 38.4}}}
    assert brief.mood_line(fg, regime, b) == ("Fear and greed is at 31 (fear). Regime reads defensive, with 3 of 7 checks positive. "
                                              "38% of stocks closed above their 50-day average.")
    assert brief.mood_line(None, None, {"market": None}) is None
    curve = {"points": [{"tenor": "2Y", "now": 3.861}, {"tenor": "10Y", "now": 4.212}, {"tenor": "30Y", "now": None}],
             "spread_10y_2y": {"latest": 0.35}}
    assert brief.rates_line(curve) == "2-year Treasury 3.86%, 10-year Treasury 4.21%. The 10-year sits 0.35 points above the 2-year."
    assert brief.rates_line({"points": [], "spread_10y_2y": {"latest": -0.2}}).endswith("below the 2-year, an inverted curve.")
    assert brief.rates_line(None) is None


def test_today_line_lists_events_and_earnings_or_looks_ahead():
    cal = [{"date": "2026-12-14", "time": "08:30", "title": "Consumer Price Index"}, {"date": "2026-12-14", "time": None, "title": "Treasury auction"},
           {"date": "2026-12-16", "time": "14:00", "title": "FOMC decision"}]
    earnings = [{"symbol": "ZZZ", "date": "2026-12-14"}, {"symbol": "ORCL", "date": "2026-12-14"}, {"symbol": "ADBE", "date": "2026-12-15"}]
    assert brief.today_line(cal, earnings, {"ORCL"}, TODAY) == ("On the calendar: 8:30 AM Consumer Price Index; Treasury auction. "
                                                               "Reporting earnings: ORCL, ZZZ.")  # watched names first
    assert brief.today_line(cal, earnings, set(), dt.date(2026, 12, 13)) == "Nothing scheduled today. Next up: Consumer Price Index on Monday, December 14."
    assert brief.today_line([], [], set(), TODAY) is None


def test_brief_route_assembles_what_exists(tmp_path):
    cfg = load_config()
    store = Store(tmp_path / "t.db")
    api = TestClient(create_app(cfg, store, background=False))
    empty = api.get("/api/brief").json()
    assert empty["lines"] == [] and empty["headline"] is None and empty["stories"] == []  # an empty site says nothing

    store.put("quotes", {"SPY": {"symbol": "SPY", "change_pct": 0.8}, "NVDA": {"symbol": "NVDA", "change_pct": 5.0},
                         **{s["symbol"]: {"symbol": s["symbol"], "change_pct": 0.2 * i - 1} for i, s in enumerate(cfg["sectors"]["items"])}})
    store.put("market_fallback", {"^GSPC": {"symbol": "^GSPC", "price": 6000.0, "change_pct": 0.5, "source": "fred"}})
    import time
    now = time.time()
    store.put("stories", [{"id": "s1", "title": "Chipmaker lifts outlook", "tickers": ["NVDA"], "outlets": ["a", "b", "c"], "last": now - 600, "score": 2},
                          {"id": "s2", "title": "Old news", "tickers": [], "outlets": ["a"], "last": now - 3 * 86400, "score": 9}])
    store.put("calendar", [{"date": "2099-01-05", "time": "08:30", "title": "Jobs report"}])
    out = TestClient(create_app(cfg, store, background=False)).get("/api/brief").json()
    assert [line["label"] for line in out["lines"]] == ["Markets", "Today"]
    assert out["lines"][0]["text"].startswith("S&P 500 +0.5% at the last close.") and "sectors higher" in out["lines"][0]["text"]
    assert out["lines"][1]["text"] == "Nothing scheduled today. Next up: Jobs report on Monday, January 5."
    assert out["headline"].startswith("NVDA: 3 outlets on one story") and out["signals"] == 1
    assert out["stories"] == [{"id": "s1", "title": "Chipmaker lifts outlook", "outlets": 3}]
