"""Parsers for the market-intelligence sources, on small hand-made payloads."""
import json

from dashboard.sources import gauges


def test_parse_debt_sorts_oldest_first_and_reads_dollars():
    payload = {"data": [
        {"record_date": "2026-12-10", "tot_pub_debt_out_amt": "38500000000000.50", "debt_held_public_amt": "30000000000000", "intragov_hold_amt": "8500000000000.50"},
        {"record_date": "2026-12-09", "tot_pub_debt_out_amt": "38490000000000", "debt_held_public_amt": "null", "intragov_hold_amt": ""},
        {"record_date": "2026-12-08", "tot_pub_debt_out_amt": None},
    ]}
    rows = gauges.parse_debt(payload)
    assert [r["date"] for r in rows] == ["2026-12-09", "2026-12-10"]
    assert rows[1]["total"] == 38500000000000.50
    assert rows[0]["public"] is None


def test_parse_coins_keeps_change_fields_and_thins_the_sparkline():
    payload = [
        {"id": "bitcoin", "symbol": "btc", "name": "Bitcoin", "current_price": 100000, "market_cap": 2e12, "total_volume": 5e10,
         "price_change_percentage_24h_in_currency": 1.5, "price_change_percentage_7d_in_currency": -3.0,
         "sparkline_in_7d": {"price": list(range(168))}},
        {"id": "dead", "symbol": "x", "current_price": None},
    ]
    coins = gauges.parse_coins(payload)
    assert len(coins) == 1
    assert coins[0]["symbol"] == "BTC" and coins[0]["chg_24h"] == 1.5 and coins[0]["chg_7d"] == -3.0
    assert len(coins[0]["spark"]) == 42


def test_parse_market_chart_gives_one_row_per_day():
    day = 86_400_000
    payload = {"prices": [[20000 * day, 10.0], [20000 * day + 5000, 11.0], [20001 * day, 12.0]],
               "total_volumes": [[20000 * day, 100.0], [20001 * day, 200.0]]}
    rows = gauges.parse_market_chart(payload)
    assert [(r[1], r[2]) for r in rows] == [(11.0, 100.0), (12.0, 200.0)]
    assert rows[0][0] < rows[1][0]


def test_parse_hashrate_and_crypto_fng():
    assert gauges.parse_hashrate({"hashrates": [{"timestamp": 1, "avgHashrate": 5e20}, {"timestamp": 2, "avgHashrate": 0}]}) == [(1, 5e20)]
    rows = gauges.parse_crypto_fng({"data": [{"value": "70", "value_classification": "Greed", "timestamp": "200"},
                                             {"value": "20", "value_classification": "Fear", "timestamp": "100"}]})
    assert rows == [(100, 20, "Fear"), (200, 70, "Greed")]


ECB = """<?xml version="1.0" encoding="UTF-8"?>
<gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01" xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref">
<Cube>
<Cube time="2026-12-11"><Cube currency="USD" rate="1.2000"/><Cube currency="JPY" rate="180.00"/></Cube>
<Cube time="2026-12-10"><Cube currency="USD" rate="1.1900"/><Cube currency="JPY" rate="179.00"/></Cube>
</Cube></gesmes:Envelope>"""


def test_parse_ecb_reads_dated_cubes_oldest_first():
    days = gauges.parse_ecb(ECB)
    assert [d for d, _ in days] == ["2026-12-10", "2026-12-11"]
    assert days[1][1] == {"USD": 1.2, "JPY": 180.0}


def test_parse_cot_nets_long_minus_short_per_contract():
    rows = [
        {"cftc_contract_market_code": "13874A", "report_date_as_yyyy_mm_dd": "2026-12-08T00:00:00.000",
         "noncomm_positions_long_all": "300", "noncomm_positions_short_all": "500", "open_interest_all": "2000"},
        {"cftc_contract_market_code": "13874A", "report_date_as_yyyy_mm_dd": "2026-12-01T00:00:00.000",
         "noncomm_positions_long_all": "400", "noncomm_positions_short_all": "100", "open_interest_all": "1900"},
        {"cftc_contract_market_code": "088691", "report_date_as_yyyy_mm_dd": "2026-12-08T00:00:00.000",
         "noncomm_positions_long_all": "bad", "noncomm_positions_short_all": "1"},
    ]
    out = gauges.parse_cot(rows)
    assert list(out) == ["13874A"]
    assert [(r["date"], r["net"]) for r in out["13874A"]] == [("2026-12-01", 300.0), ("2026-12-08", -200.0)]


AAII = """<table><tr><th>Reported Date</th><th>Bullish</th><th>Neutral</th><th>Bearish</th></tr>
<tr><td>Dec 10</td><td>44.0%</td><td>26.0%</td><td>30.0%</td></tr>
<tr><td> Dec 3 </td><td><b>38.5%</b></td><td>30.5%</td><td>31.0%</td></tr>
<tr><td>Historical view</td><td>1</td><td>2</td><td>3</td></tr></table>"""


def test_parse_aaii_keeps_only_rows_that_sum_to_100():
    rows = gauges.parse_aaii(AAII)
    assert rows == [{"date": "Dec 10", "bullish": 44.0, "neutral": 26.0, "bearish": 30.0},
                    {"date": "Dec 3", "bullish": 38.5, "neutral": 30.5, "bearish": 31.0}]
    assert gauges.parse_aaii("<html>Access denied</html>") == []


def test_parse_events_drops_sports_and_ranks_by_24h_volume():
    payload = [
        {"id": 1, "title": "Fed decision in January?", "slug": "fed-jan", "volume24hr": 5000, "volume": 90000, "endDate": "2027-01-27T00:00:00Z",
         "tags": [{"label": "Economy"}], "markets": [
             {"question": "Cut 25", "groupItemTitle": "25 bps cut", "outcomes": json.dumps(["Yes", "No"]), "outcomePrices": json.dumps(["0.62", "0.38"]),
              "oneDayPriceChange": 0.05, "volume24hr": 4000},
             {"question": "Hold", "outcomes": ["Yes", "No"], "outcomePrices": ["0.30", "0.70"], "volume24hr": 1000},
             {"question": "Old", "closed": True, "outcomePrices": ["1", "0"], "volume24hr": 99999}]},
        {"id": 2, "title": "Super Bowl winner", "slug": "sb", "volume24hr": 900000, "tags": [{"label": "Sports"}],
         "markets": [{"outcomePrices": ["0.5", "0.5"], "volume24hr": 1}]},
        {"id": 3, "title": "Ceasefire by March?", "slug": "cf", "volume24hr": 9000, "tags": [{"label": "Geopolitics"}],
         "markets": [{"question": "Ceasefire by March?", "outcomePrices": '["0.11", "0.89"]', "volume24hr": 9000}]},
        {"id": 4, "title": "No prices", "slug": "np", "tags": [], "markets": [{"outcomePrices": None}]},
    ]
    rows = gauges.parse_events(payload)
    assert [r["id"] for r in rows] == ["3", "1"]
    fed = rows[1]
    assert fed["lead"]["question"] == "25 bps cut" and fed["lead"]["yes"] == 0.62 and fed["lead"]["chg_1d"] == 0.05
    assert fed["markets"] == 2 and fed["end"] == "2027-01-27" and fed["url"].endswith("/event/fed-jan")


EIGHT_K = """<?xml version="1.0" encoding="ISO-8859-1" ?>
<feed xmlns="http://www.w3.org/2005/Atom">
<entry><title>8-K - ACME CORP (0000012345) (Filer)</title>
<link rel="alternate" type="text/html" href="https://www.sec.gov/Archives/edgar/data/12345/000001234526000010/0000012345-26-000010-index.htm"/>
<summary type="html">&lt;b&gt;Filed:&lt;/b&gt; 2026-12-11 &lt;b&gt;AccNo:&lt;/b&gt; 0000012345-26-000010 &lt;br&gt;Item 2.02: Results of Operations&lt;br&gt;Item 9.01: Financial Statements</summary>
<updated>2026-12-11T16:05:00-05:00</updated><id>urn:tag:sec.gov,2008:accession-number=0000012345-26-000010</id></entry>
<entry><title>8-K - ACME CORP (0000012345) (Filer)</title>
<link rel="alternate" type="text/html" href="https://www.sec.gov/Archives/edgar/data/12345/000001234526000010/0000012345-26-000010-index.htm"/>
<summary type="html">Item 2.02</summary><updated>2026-12-11T16:05:00-05:00</updated>
<id>urn:tag:sec.gov,2008:accession-number=0000012345-26-000010</id></entry>
<entry><title>8-K/A - Broke Inc (0000099999) (Filer)</title>
<link rel="alternate" type="text/html" href="https://www.sec.gov/Archives/edgar/data/99999/000009999926000002/0000099999-26-000002-index.htm"/>
<summary type="html">Item 1.03: Bankruptcy or Receivership</summary>
<updated>2026-12-11T15:00:00-05:00</updated><id>urn:tag:sec.gov,2008:accession-number=0000099999-26-000002</id></entry>
<entry><title>4 - Someone (0000000001) (Reporting)</title><id>urn:tag:sec.gov,2008:accession-number=0000000001-26-000001</id></entry>
</feed>"""


def test_parse_8k_dedupes_reads_items_and_flags_serious_ones():
    rows = gauges.parse_8k(EIGHT_K)
    assert [r["id"] for r in rows] == ["0000012345-26-000010", "0000099999-26-000002"]
    assert rows[0]["company"] == "ACME CORP" and rows[0]["cik"] == 12345 and rows[0]["items"] == ["2.02", "9.01"]
    assert rows[0]["high"] is False
    assert rows[1]["form"] == "8-K/A" and rows[1]["high"] is True
    assert all(i in gauges.ITEMS for r in rows for i in r["items"])


def test_parse_earnings_sorts_and_skips_incomplete_rows():
    payload = {"earningsCalendar": [
        {"symbol": "MSFT", "date": "2026-12-16", "hour": "amc", "epsEstimate": 3.1, "epsActual": None, "revenueEstimate": 7e10},
        {"symbol": "AAPL", "date": "2026-12-15", "hour": "bmo"}, {"symbol": "", "date": "2026-12-15"}, {"symbol": "X"}]}
    rows = gauges.parse_earnings(payload)
    assert [r["symbol"] for r in rows] == ["AAPL", "MSFT"]
    assert rows[1]["eps_est"] == 3.1 and rows[1]["hour"] == "amc"
    assert gauges.parse_earnings({}) == []


def test_parse_stooq_reads_bars_and_treats_refusals_as_empty():
    text = "Date,Open,High,Low,Close,Volume\n2026-12-10,1,2,0.5,1.5,10\n2026-12-11,1.5,2,1,1.75,\n"
    assert gauges.parse_stooq(text) == [("2026-12-10", 1.5), ("2026-12-11", 1.75)]
    assert gauges.parse_stooq("No data") == [] and gauges.parse_stooq("") == []
    assert gauges.parse_stooq("<html><body>Verify you are human</body></html>") == []
    assert gauges.parse_stooq("Date,Open,High,Low,Close,Volume\n2026-12-11,1,2,1,N/D,0\n") == []


def test_parse_kalshi_ignores_impossible_prices_and_closed_markets():
    ev = {"event_ticker": "E", "series_ticker": "KXE", "title": "T", "markets": [
        {"status": "finalized", "last_price_dollars": "0.9900", "volume_24h_fp": "500.00"},
        {"status": "active", "last_price_dollars": "1.7000", "volume_24h_fp": "40.00"},
        {"status": "active", "yes_sub_title": "B", "last_price_dollars": "0.2500", "volume_24h_fp": "30.00"}]}
    [row] = gauges.parse_kalshi({"events": [ev, {"title": ""}, {"title": "no markets", "markets": []}]})
    assert row["markets"] == 2 and row["lead"]["question"] == "B" and row["lead"]["yes"] == 0.25
    assert row["lead"]["chg_1d"] is None and row["volume_24h"] == 70
    assert gauges.parse_kalshi({}) == []
