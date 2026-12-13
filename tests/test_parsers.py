import datetime as dt

from dashboard.sources import calendar, fred, live, news, trending, yahoo


def test_fred_csv_and_transforms():
    text = "observation_date,X\n" + "\n".join(f"2024-{m:02d}-01,{100 + m}" for m in range(1, 13)) + "\n2025-01-01,.\n2025-02-01,115.0\n"
    obs = fred.parse_csv(text)
    assert len(obs) == 13 and obs[-1] == ("2025-02-01", 115.0)
    yoy = fred.transform(obs, "yoy")
    assert yoy == [("2025-02-01", (115 / 101 - 1) * 100)]
    assert fred.transform(obs, "change")[-1] == ("2025-02-01", 3.0)
    card = fred.summarize({"label": "X", "fred": "X"}, obs)
    assert card["latest"] == ("2025-02-01", 115.0) and card["prior"] == ("2024-12-01", 112.0)


def test_yahoo_chart():
    payload = {"chart": {"result": [{"meta": {"symbol": "^GSPC", "regularMarketPrice": 110.0, "chartPreviousClose": 100.0},
                                     "timestamp": [1, 2, 3], "indicators": {"quote": [{"close": [101.0, None, 110.0]}]}}], "error": None}}
    q = yahoo.parse_chart(payload)
    assert q["price"] == 110.0 and round(q["change_pct"], 6) == 10.0 and q["points"] == [[1, 101.0], [3, 110.0]]


def test_news_feed_tags_and_tickers():
    rss = b"""<?xml version="1.0"?><rss><channel>
    <item><title>Fed holds rates as inflation cools</title><link>https://x/a</link>
    <description>&lt;p&gt;Shares of $NVDA rose.&lt;/p&gt;</description><pubDate>Thu, 11 Dec 2026 14:00:00 GMT</pubDate></item>
    </channel></rss>"""
    items = news.parse_feed(rss, "Test", {"Fed & rates": ["fed "], "Inflation": ["inflation"], "Energy": ["oil"]})
    assert len(items) == 1
    it = items[0]
    assert it["topics"] == ["Fed & rates", "Inflation"] and it["tickers"] == ["NVDA"]
    assert it["summary"] == "Shares of $NVDA rose."


def test_ics_and_upcoming():
    ics = "BEGIN:VCALENDAR\r\nBEGIN:VEVENT\r\nDTSTART;TZID=America/New_York:20261217T083000\r\nSUMMARY:Consumer Price Index for\r\n  November 2026\r\nEND:VEVENT\r\nBEGIN:VEVENT\r\nDTSTART:20261218\r\nSUMMARY:County Employment\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"
    ev = calendar.parse_ics(ics, "BLS", ["Consumer Price Index"])
    assert ev == [{"source": "BLS", "kind": "release", "title": "Consumer Price Index for November 2026", "date": "2026-12-17", "time": "08:30"}]
    allev = ev + calendar.fomc_events([{"start": "2027-01-26", "end": "2027-01-27", "sep": False}])
    up = calendar.upcoming(allev, dt.date(2026, 12, 11), days=60)
    assert [e["date"] for e in up] == ["2026-12-17", "2027-01-27"]


def test_trending_rank_excludes_non_stocks():
    ranked = trending.rank(["^GSPC", "NVDA", "BTC-USD", "ORCL", "AAPL"], {"TSLA": 3, "ORCL": 1}, {"AAPL"}, 3)
    assert [r["symbol"] for r in ranked] == ["TSLA", "NVDA", "ORCL"]


def test_live_page():
    html = '<link rel="canonical" href="https://www.youtube.com/watch?v=abcdefghijk">"isLiveNow":true "playableInEmbed":true "channelId":"UC1234567890123456789012"'
    assert live.parse_live_page(html) == {"embeddable": True, "video_id": "abcdefghijk", "live": True, "channel_id": "UC1234567890123456789012"}
    assert live.parse_live_page("<html></html>")["video_id"] is None


def test_parse_equibles_congress_rows():
    from dashboard.sources import congress
    rows = [
        {"transactionDate": "2026-11-30", "filingDate": "2026-12-08", "ticker": "NVDA", "memberId": "m1",
         "memberName": "Jane Doe", "memberPosition": "Representative", "transactionType": "Purchase",
         "assetName": "NVIDIA Corporation - Common Stock (NVDA)", "assetType": "ST", "subholding": "", "ownerType": "",
         "amountFrom": 1001, "amountTo": 15000},
        {"ticker": "NVDA", "transactionType": "Purchase", "assetType": "OP", "memberId": "m2"},
        {"ticker": "BRK.B", "transactionType": "Sale", "memberPosition": "Senator", "memberName": "Sam Roe",
         "amountFrom": 50001, "amountTo": 100000, "transactionDate": "2026-11-01", "filingDate": "2026-11-20"},
    ]
    t = congress.parse_equibles(rows)
    assert [x["symbol"] for x in t] == ["NVDA", "BRK-B"]
    assert t[0]["chamber"] == "House" and t[0]["side"] == "buy" and t[0]["amount"] == "$1,001 - $15,000"
    assert t[0]["owner"] == "Self" and t[0]["value"] == (1001 + 15000) / 2
    assert t[1]["chamber"] == "Senate" and t[1]["side"] == "sell"


def test_match_bioguide_by_name():
    from dashboard.sources import congress
    yml = """
- id: {bioguide: S000168}
  name: {first: Maria, middle: Elvira, last: Salazar, official_full: María Elvira Salazar}
- id: {bioguide: T000490}
  name: {first: David, last: Taylor}
- id: {bioguide: T000001}
  name: {first: Jean, last: Taylor}
"""
    idx = congress.parse_legislators(yml)
    assert congress.match_bioguide("Maria Elvira Salazar", idx) == "S000168"
    assert congress.match_bioguide("David J. Taylor", idx) == "T000490"
    assert congress.match_bioguide("Pat Taylor", idx) is None  # two Taylors, no first-name match
    assert congress.match_bioguide("", idx) is None
