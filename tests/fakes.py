"""A stand-in internet for tests and for previewing the page without a network.

`handler` answers every URL the gauge jobs call with a small, made-up payload in the same wire
format the real host uses (CSV, XML, JSON or HTML), so each job runs its real fetch and parse code.
The numbers are invented and deterministic; they are shaped to look plausible, nothing more.
"""
import datetime as dt
import email.utils
import json
import math

import httpx

TODAY = dt.date.today()


def _wave(i: int, base: float, drift: float = 0.0, amp: float = 0.02, period: float = 37.0) -> float:
    return base * (1 + drift * i) * (1 + amp * math.sin(i / period * 2 * math.pi) + amp / 3 * math.sin(i / 5.3))


def _weekdays(n: int) -> list[dt.date]:
    out, d = [], TODAY
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d -= dt.timedelta(days=1)
    return out[::-1]


# series id -> (start level, drift per observation, wiggle)
FRED = {
    "DGS1MO": (4.30, -0.0002, 0.01), "DGS3MO": (4.25, -0.0002, 0.01), "DGS6MO": (4.15, -0.0002, 0.012),
    "DGS1": (4.00, -0.0002, 0.015), "DGS2": (3.85, -0.0001, 0.02), "DGS3": (3.80, -0.0001, 0.02),
    "DGS5": (3.90, 0.0, 0.02), "DGS7": (4.05, 0.0001, 0.02), "DGS10": (4.20, 0.0001, 0.02),
    "DGS20": (4.70, 0.0001, 0.015), "DGS30": (4.75, 0.0001, 0.015),
    "STLFSI4": (-0.4, 0.0, 0.6), "NFCI": (-0.5, 0.0, 0.08), "BAMLH0A0HYM2": (3.2, 0.0001, 0.12),
    "BAMLC0A0CM": (0.9, 0.0, 0.08), "VIXCLS": (16.0, 0.0001, 0.18), "T10Y2Y": (0.35, 0.0005, 0.3),
    "SP500": (5200.0, 0.0006, 0.025), "NASDAQ100": (18500.0, 0.0008, 0.03), "DEXJPUS": (150.0, 0.0002, 0.02),
    "DFEDTARU": (4.5, 0.0, 0.0), "ECBDFR": (2.5, 0.0, 0.0), "IUDSOIA": (4.2, 0.0, 0.002),
    "DCOILWTICO": (72.0, -0.0002, 0.06), "DCOILBRENTEU": (76.0, -0.0002, 0.06), "DHHNGSP": (3.1, 0.0004, 0.12),
}


def fred_csv(sid: str, start: str | None) -> str:
    base, drift, amp = FRED.get(sid, (2.0, 0.0, 0.03))
    days = _weekdays(1400)
    monthly = sid.startswith("IRSTCI")
    lines = ["observation_date," + sid]
    for i, d in enumerate(days):
        if start and d.isoformat() < start:
            continue
        if monthly and d.day > 3:
            continue
        v = _wave(i - len(days) + 1, base, drift, amp)  # the newest value sits near `base`
        if sid == "DFEDTARU":  # two quarter-point cuts, so "last change" has something to find
            v = 5.0 if i < 1100 else 4.75 if i < 1250 else 4.5
        lines.append(f"{d.isoformat()},{v:.4f}" if i % 61 else f"{d.isoformat()},.")  # FRED marks holidays with "."
    return "\n".join(lines) + "\n"


def debt_json() -> dict:
    rows = []
    for i, d in enumerate(reversed(_weekdays(400))):
        total = 38.9e12 - i * 6.2e9
        rows.append({"record_date": d.isoformat(), "tot_pub_debt_out_amt": f"{total:.2f}",
                     "debt_held_public_amt": f"{total * 0.8:.2f}", "intragov_hold_amt": f"{total * 0.2:.2f}"})
    return {"data": rows}


COINS = [("bitcoin", "btc", "Bitcoin", 97250.0, 1.93e12), ("ethereum", "eth", "Ethereum", 3620.0, 4.4e11),
         ("solana", "sol", "Solana", 212.0, 1.0e11), ("ripple", "xrp", "XRP", 2.31, 1.3e11),
         ("binancecoin", "bnb", "BNB", 688.0, 1.0e11), ("dogecoin", "doge", "Dogecoin", 0.381, 5.6e10),
         ("cardano", "ada", "Cardano", 1.02, 3.6e10), ("chainlink", "link", "Chainlink", 24.6, 1.5e10),
         ("tether", "usdt", "Tether", 1.0004, 1.4e11), ("usd-coin", "usdc", "USDC", 0.9998, 4.2e10),
         ("dai", "dai", "Dai", 1.0011, 5.3e9), ("ethena-usde", "usde", "Ethena USDe", 0.9921, 5.9e9),
         ("first-digital-usd", "fdusd", "First Digital USD", 0.9979, 1.9e9)]


def coins_json(ids: list[str]) -> list:
    out = []
    for n, (cid, sym, name, price, cap) in enumerate(COINS):
        if cid not in ids:
            continue
        out.append({"id": cid, "symbol": sym, "name": name, "current_price": price, "market_cap": cap,
                    "total_volume": cap / 30, "price_change_percentage_24h_in_currency": math.sin(n * 1.7) * 3.1,
                    "price_change_percentage_7d_in_currency": math.cos(n * 1.3) * 8.4,
                    "sparkline_in_7d": {"price": [_wave(i + n * 9, price, 0.0002, 0.03, 60) for i in range(168)]}})
    return out


def market_chart_json(days: int) -> dict:
    now = dt.datetime.now(dt.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    prices, vols = [], []
    for i in range(days):
        t = int((now - dt.timedelta(days=days - 1 - i)).timestamp() * 1000)
        prices.append([t, _wave(i, 60000.0, 0.0018, 0.06, 90)])
        vols.append([t, 3.0e10 * (1 + 0.4 * math.sin(i / 7))])
    return {"prices": prices, "total_volumes": vols}


def hashrate_json() -> dict:
    now = int(dt.datetime.now(dt.timezone.utc).timestamp())
    return {"hashrates": [{"timestamp": now - (89 - i) * 86400, "avgHashrate": 7.5e20 * (1 + 0.001 * i)} for i in range(90)]}


def crypto_fng_json(n: int) -> dict:
    now = int(dt.datetime.now(dt.timezone.utc).timestamp())
    def label(v):
        return "Extreme Fear" if v < 25 else "Fear" if v < 45 else "Neutral" if v < 55 else "Greed" if v < 75 else "Extreme Greed"
    vals = [int(60 + 18 * math.sin(i / 6)) for i in range(n)]
    return {"data": [{"value": str(v), "value_classification": label(v), "timestamp": str(now - i * 86400)}
                     for i, v in enumerate(vals)]}  # newest first, as the site returns it


ECB = {"USD": 1.052, "JPY": 161.3, "GBP": 0.829, "CHF": 0.932, "CAD": 1.497, "AUD": 1.652, "CNY": 7.66, "MXN": 21.3,
       "INR": 89.3, "BRL": 6.35, "KRW": 1508.0, "SEK": 11.5, "NOK": 11.7, "PLN": 4.27, "TRY": 36.7, "ZAR": 18.8}


def ecb_xml() -> str:
    cubes = []
    for i, d in enumerate(reversed(_weekdays(64))):
        rates = "".join(f'<Cube currency="{c}" rate="{_wave(64 - i + n * 5, v, 0.0003, 0.012, 30):.4f}"/>'
                        for n, (c, v) in enumerate(ECB.items()))
        cubes.append(f'<Cube time="{d.isoformat()}">{rates}</Cube>')
    return ('<?xml version="1.0" encoding="UTF-8"?><gesmes:Envelope xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01" '
            'xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref"><gesmes:subject>Reference rates</gesmes:subject>'
            f'<Cube>{"".join(cubes)}</Cube></gesmes:Envelope>')


def cot_json(codes: list[str]) -> list:
    rows = []
    for n, code in enumerate(codes):
        for w in range(150):
            d = TODAY - dt.timedelta(days=TODAY.weekday() + 6 + 7 * w)  # Tuesdays
            net = 120_000 * math.sin((150 - w) / (9 + n) + n) + 20_000 * math.cos(n * 2.1)
            rows.append({"cftc_contract_market_code": code, "report_date_as_yyyy_mm_dd": d.isoformat() + "T00:00:00.000",
                         "noncomm_positions_long_all": str(int(300_000 + net / 2)),
                         "noncomm_positions_short_all": str(int(300_000 - net / 2)), "open_interest_all": "2100000"})
    return rows


def aaii_html() -> str:
    rows = []
    for w in range(30):
        d = TODAY - dt.timedelta(days=(TODAY.weekday() - 2) % 7 + 7 * w)
        bull = 38 + 9 * math.sin(w / 3)
        bear = 30 - 7 * math.sin(w / 3) + 2 * math.cos(w)
        rows.append(f"<tr><td>{d:%b} {d.day}</td><td>{bull:.1f}%</td><td>{100 - bull - bear:.1f}%</td><td>{bear:.1f}%</td></tr>")
    return ("<html><body><table><tr><th>Reported Date</th><th>Bullish</th><th>Neutral</th><th>Bearish</th></tr>"
            + "".join(rows) + "</table></body></html>")


EVENTS = [("Fed decision in January", "fed-decision-in-january", ["Economy", "Fed"], "No change", 0.87, 0.02, 4.1e6),
          ("US recession in 2027?", "us-recession-in-2027", ["Economy"], "Yes", 0.23, -0.01, 9.2e5),
          ("Will the 10-year yield close above 4.5% this month?", "ten-year-above-4-5", ["Economy", "Rates"], "Yes", 0.31, 0.04, 6.4e5),
          ("Bitcoin above $100,000 on December 31?", "btc-above-100k-dec-31", ["Crypto"], "Yes", 0.44, -0.06, 2.8e6),
          ("Government shutdown before February?", "shutdown-before-february", ["Politics"], "Yes", 0.18, 0.03, 5.1e5),
          ("Next Fed chair confirmed by March?", "fed-chair-confirmed-by-march", ["Politics", "Fed"], "Yes", 0.62, 0.0, 3.3e5),
          ("Largest company by market value on December 31", "largest-company-dec-31", ["Business", "Tech"], "NVIDIA", 0.71, 0.05, 1.2e6),
          ("Championship winner", "championship-winner", ["Sports", "NFL"], "Yes", 0.2, 0.0, 9.9e6)]


def events_json() -> list:
    out = []
    for n, (title, slug, tags, outcome, p, chg, vol) in enumerate(EVENTS):
        out.append({"id": 1000 + n, "title": title, "slug": slug, "volume24hr": vol, "volume": vol * 40,
                    "endDate": (TODAY + dt.timedelta(days=20 + 11 * n)).isoformat() + "T00:00:00Z",
                    "tags": [{"label": t, "slug": t.lower()} for t in tags],
                    "markets": [{"question": title, "groupItemTitle": outcome if outcome != "Yes" else "", "closed": False,
                                 "outcomes": json.dumps(["Yes", "No"]), "outcomePrices": json.dumps([str(p), str(round(1 - p, 2))]),
                                 "oneDayPriceChange": chg, "volume24hr": vol * 0.8},
                                {"question": "an older, closed market", "closed": True, "outcomes": '["Yes","No"]',
                                 "outcomePrices": '["1","0"]', "volume24hr": vol * 5}]})
    return out


FILINGS = [("Apple Inc.", 320193, "Item 2.02: Results of Operations<br>Item 9.01: Financial Statements and Exhibits"),
           ("Northwind Regional Bancorp", 1900001, "Item 4.02: Non-Reliance on Previously Issued Financial Statements"),
           ("JPMorgan Chase & Co", 19617, "Item 5.02: Departure of Directors or Certain Officers"),
           ("Halcyon Retail Holdings", 1900002, "Item 1.03: Bankruptcy or Receivership<br>Item 2.04: Triggering Events"),
           ("Tesla, Inc.", 1318605, "Item 1.01: Entry into a Material Definitive Agreement"),
           ("Quiet Utility Co", 1900003, "Item 5.07: Submission of Matters to a Vote<br>Item 9.01: Exhibits"),
           ("Meridian Data Systems", 1900004, "Item 1.05: Material Cybersecurity Incidents"),
           ("Exxon Mobil Corp", 34088, "Item 2.03: Creation of a Direct Financial Obligation")]


def filings_atom() -> str:
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    entries = []
    for n, (company, cik, summary) in enumerate(FILINGS):
        acc = f"{cik:010d}-26-{n + 1:06d}"
        entries.append(
            f"<entry><title>8-K - {company.replace('&', '&amp;')} ({cik:010d}) (Filer)</title>"
            f'<link rel="alternate" type="text/html" href="https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace("-", "")}/{acc}-index.htm"/>'
            f"<summary type=\"html\">&lt;b&gt;Filed:&lt;/b&gt; today {summary.replace('<br>', ' &lt;br&gt; ')}</summary>"
            f"<updated>{(now - dt.timedelta(minutes=17 * n + 4)).isoformat()}</updated>"
            f"<id>urn:tag:sec.gov,2008:accession-number={acc}</id></entry>")
    return f'<?xml version="1.0" encoding="ISO-8859-1"?><feed xmlns="http://www.w3.org/2005/Atom"><title>Latest Filings</title>{"".join(entries)}</feed>'


def earnings_json() -> dict:
    names = ["ORCL", "ADBE", "AVGO", "COST", "MSFT", "LEN", "MU", "FDX", "NKE", "AAPL", "KMX", "GIS"]
    rows = [{"symbol": s, "date": (TODAY + dt.timedelta(days=n // 2)).isoformat(), "hour": "amc" if n % 2 else "bmo",
             "epsEstimate": round(1.1 + n * 0.37, 2), "epsActual": None, "revenueEstimate": 4.0e9 * (n + 1),
             "revenueActual": None, "quarter": 4, "year": TODAY.year} for n, s in enumerate(names)]
    rows.append({"symbol": "", "date": TODAY.isoformat()})  # rows without a symbol are dropped
    return {"earningsCalendar": rows}


KALSHI = [("KXFEDDECISION-27JAN", "KXFEDDECISION", "Fed decision in January?", "Economics",
           [("Hold", "0.8600", "0.8800", "0.8500", "410000.00"), ("Cut 25bps", "0.1100", "0.1300", "0.1400", "250000.00")]),
          ("KXCPI-26DEC", "KXCPI", "CPI inflation in December?", "Economics", [("Above 3.0%", "0.4000", "0.4200", "0.3500", "180000.00")]),
          ("KXNFLGAME-26DEC13", "KXNFLGAME", "Sunday football winner?", "", [("Home team", "0.5000", "0.5200", "0.5000", "9000000.00")]),
          ("KXOSCARS-27", "KXOSCARS", "Best picture?", "Entertainment", [("Film A", "0.3000", "0.3200", "0.3000", "700000.00")]),
          ("KXGOVSHUT-27", "KXGOVSHUT", "Government shutdown in January?", "Politics", [("Yes", "0.1000", "0.4000", "0.2000", "90000.00")]),
          ("KXDEAD-27", "KXDEAD", "A market nobody trades", "Economics", [("Yes", "0.5000", "0.5200", "0.5000", "0.00")])]


def kalshi_json(cursor: str | None) -> dict:
    """Two pages; the second repeats one event, as live paging can."""
    def event(ticker, series, title, category, markets):
        return {"event_ticker": ticker, "series_ticker": series, "title": title, "category": category,
                "markets": [{"ticker": f"{ticker}-{n}", "yes_sub_title": name, "status": "active", "yes_bid_dollars": bid,
                             "yes_ask_dollars": ask, "last_price_dollars": bid, "previous_price_dollars": prev,
                             "volume_24h_fp": vol, "volume_fp": str(float(vol) * 30),
                             "close_time": (TODAY + dt.timedelta(days=30 + n)).isoformat() + "T15:00:00Z"}
                            for n, (name, bid, ask, prev, vol) in enumerate(markets)]}
    if not cursor:
        return {"events": [event(*e) for e in KALSHI[:4]], "cursor": "page2"}
    return {"events": [event(*e) for e in KALSHI[3:]] + [event(*KALSHI[0])], "cursor": ""}


NOW_MS = int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)
QUAKES = [("us7000a", 7.1, "85 km SE of Hualien City, Taiwan", 121.9, 23.7, 22.0, 1, 3), ("us7000b", 5.8, "Central Chile", -71.2, -33.0, 60.0, 0, 9),
          ("us7000c", 4.6, "Fiji region", 178.3, -17.9, 540.0, 0, 30), ("us7000d", 4.9, "off the coast of Oregon", -126.0, 43.5, 10.0, 0, 50),
          ("us7000e", 6.0, "Hindu Kush region, Afghanistan", 70.7, 36.4, 190.0, 0, 70), ("us7000f", 5.1, "Crete, Greece", 25.1, 35.0, 15.0, 0, 100)]


def quakes_json() -> dict:
    feats = [{"type": "Feature", "id": i, "properties": {"mag": m, "place": place, "time": NOW_MS - h * 3_600_000, "tsunami": ts,
                                                           "url": f"https://earthquake.usgs.gov/earthquakes/eventpage/{i}"},
              "geometry": {"type": "Point", "coordinates": [lon, lat, depth]}} for i, m, place, lon, lat, depth, ts, h in QUAKES]
    feats.append({"type": "Feature", "id": "bad", "properties": {"mag": None, "place": "no magnitude yet", "time": NOW_MS}, "geometry": None})
    return {"type": "FeatureCollection", "features": feats}


def eonet_json() -> dict:
    def iso(hours):
        return (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    def ev(i, title, cat, track):
        return {"id": i, "title": title, "link": f"https://eonet.gsfc.nasa.gov/api/v3/events/{i}", "categories": [{"id": cat, "title": cat}],
                "geometry": [{"date": iso(h), "type": "Point", "coordinates": [lon, lat], "magnitudeValue": v, "magnitudeUnit": u}
                             for h, lon, lat, v, u in track]}
    return {"events": [
        ev("EONET_1", "Tropical Cyclone Mara", "severeStorms", [(48, 130.0, 12.0, 45, "kts"), (2, 126.5, 15.2, 100, "kts")]),
        ev("EONET_2", "Ridge Fire, California", "wildfires", [(30, -120.4, 37.1, 24000, "acres")]),
        ev("EONET_3", "Mount Etna Volcano, Italy", "volcanoes", [(20, 15.0, 37.75, None, None)]),
        ev("EONET_4", "Savanna fire, Northern Territory", "wildfires", [(60, 133.0, -15.5, 1200, "acres")]),
        ev("EONET_5", "Iceberg A-99", "seaLakeIce", [(5, -40.0, -60.0, None, None)]),
        {"id": "EONET_6", "title": "Flood with an outline only", "categories": [{"id": "floods"}],
         "geometry": [{"date": iso(3), "type": "Polygon", "coordinates": [[[1, 1], [2, 2], [1, 2], [1, 1]]]}]}]}


def gdacs_rss() -> str:
    def item(etype, eid, title, level, lat, lon, country, hours):
        when = email.utils.format_datetime(dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours), usegmt=True)
        return (f"<item><title>{title}</title><link>https://www.gdacs.org/report.aspx?eventtype={etype}&amp;eventid={eid}</link>"
                f"<pubDate>{when}</pubDate><gdacs:fromdate>{when}</gdacs:fromdate><gdacs:alertlevel>{level}</gdacs:alertlevel>"
                f"<gdacs:eventtype>{etype}</gdacs:eventtype><gdacs:eventid>{eid}</gdacs:eventid><gdacs:country>{country}</gdacs:country>"
                f"<geo:Point><geo:lat>{lat}</geo:lat><geo:long>{lon}</geo:long></geo:Point><georss:point>{lat} {lon}</georss:point></item>")
    items = [item("TC", 1001, "Red alert for tropical cyclone MARA-26 in Philippines", "Red", 15.2, 126.5, "Philippines", 4),
             item("FL", 1002, "Orange flood alert in Bangladesh", "Orange", 24.0, 90.3, "Bangladesh", 40),
             item("EQ", 1003, "Green earthquake alert (Magnitude 5.1M) in Greece", "Green", 35.0, 25.1, "Greece", 100),
             item("DR", 1004, "Orange drought alert in Southern Africa", "Orange", -19.0, 29.0, "Zimbabwe", 300)]
    return ('<?xml version="1.0" encoding="utf-8"?><rss version="2.0" xmlns:gdacs="http://www.gdacs.org" '
            'xmlns:geo="http://www.w3.org/2003/01/geo/wgs84_pos#" xmlns:georss="http://www.georss.org/georss">'
            f'<channel><title>GDACS RSS information</title>{"".join(items)}</channel></rss>')


def nws_json() -> dict:
    def alert(i, event, severity, area, ring, hours_left=3):
        now = dt.datetime.now(dt.timezone.utc)
        return {"id": f"https://api.weather.gov/alerts/{i}", "type": "Feature",
                "geometry": {"type": "Polygon", "coordinates": [ring]} if ring else None,
                "properties": {"id": i, "event": event, "severity": severity, "areaDesc": area, "sent": (now - dt.timedelta(hours=1)).isoformat(),
                               "expires": (now + dt.timedelta(hours=hours_left)).isoformat(), "headline": f"{event} for {area}"}}
    return {"type": "FeatureCollection", "features": [
        alert("urn:oid:1", "Tornado Warning", "Extreme", "Moore, OK; Norman, OK", [[-97.6, 35.2], [-97.2, 35.2], [-97.2, 35.5], [-97.6, 35.5], [-97.6, 35.2]]),
        alert("urn:oid:2", "Severe Thunderstorm Warning", "Severe", "Tarrant, TX", [[-97.5, 32.6], [-97.0, 32.6], [-97.0, 33.0], [-97.5, 32.6]]),
        alert("urn:oid:3", "Blizzard Warning", "Severe", "Zone-coded, no outline", None),
        alert("urn:oid:4", "Flash Flood Warning", "Severe", "Already over", [[-90.0, 30.0], [-89.5, 30.0], [-89.5, 30.4], [-90.0, 30.0]], hours_left=-2)]}


def tiingo_daily(symbol: str) -> list:
    n = sum(map(ord, symbol))
    return [{"date": d.isoformat(), "close": _wave(i + n, 80 + n % 90, 0.001 * (1 if n % 3 else -1), 0.03, 45),
             "adjClose": _wave(i + n, 80 + n % 90, 0.001 * (1 if n % 3 else -1), 0.03, 45)}
            for i, d in enumerate(_weekdays(130))]


BLOCKED = {"query1.finance.yahoo.com", "www.reddit.com", "production.dataviz.cnn.io"}  # refuse servers, as in real life


def handler(request: httpx.Request) -> httpx.Response:
    host, path, q = request.url.host, request.url.path, request.url.params
    if host in BLOCKED:
        return httpx.Response(403, html="<html>Access denied</html>")
    if host == "api.stlouisfed.org":
        if not q.get("api_key"):
            return httpx.Response(400, json={"error_code": 400, "error_message": "Bad Request.  Variable api_key is not set."})
        rows = [line.split(",") for line in fred_csv(q.get("series_id"), q.get("observation_start")).splitlines()[1:]]
        return httpx.Response(200, json={"observations": [{"date": d, "value": v} for d, v in rows]})
    if host == "fred.stlouisfed.org":
        return httpx.Response(200, text=fred_csv(q.get("id"), q.get("cosd")))
    if host == "api.fiscaldata.treasury.gov":
        return httpx.Response(200, json=debt_json())
    if host == "api.coingecko.com":
        if path.endswith("/coins/markets"):
            return httpx.Response(200, json=coins_json(q.get("ids", "").split(",")))
        if path.endswith("/market_chart"):
            return httpx.Response(200, json=market_chart_json(int(q.get("days", 365))))
        return httpx.Response(200, json={"gecko_says": "(V3) To the Moon!"})
    if host == "mempool.space":
        return httpx.Response(200, json=hashrate_json())
    if host == "api.alternative.me":
        return httpx.Response(200, json=crypto_fng_json(int(q.get("limit", 60))))
    if host == "www.ecb.europa.eu":
        return httpx.Response(200, text=ecb_xml())
    if host == "publicreporting.cftc.gov":
        where = q.get("$where", "")
        codes = [c.strip("'") for c in where.split("in(")[1].split(")")[0].split(",")] if "in(" in where else ["13874A"]
        return httpx.Response(200, json=cot_json(codes))
    if host == "www.aaii.com":
        return httpx.Response(200, html=aaii_html())
    if host == "gamma-api.polymarket.com":
        return httpx.Response(200, json=events_json())
    if host == "earthquake.usgs.gov":
        return httpx.Response(200, json=quakes_json())
    if host == "eonet.gsfc.nasa.gov":
        return httpx.Response(200, json=eonet_json())
    if host == "www.gdacs.org":
        return httpx.Response(200, text=gdacs_rss())
    if host == "api.weather.gov":
        if "limit" in q:
            return httpx.Response(400, json={"title": "Bad Request", "detail": "limit is not a recognized parameter"})
        return httpx.Response(200, json=nws_json())
    if host == "external-api.kalshi.com":
        return httpx.Response(200, json=kalshi_json(q.get("cursor")))
    if host == "stooq.com":
        return httpx.Response(200, html="<html><body>Verify you are human</body></html>")  # gated since 2026
    if host == "www.sec.gov" and "browse-edgar" in path:
        return httpx.Response(200, text=filings_atom())
    if host == "finnhub.io":
        if not q.get("token"):
            return httpx.Response(401, json={"error": "Please use an API key."})
        return httpx.Response(200, json=earnings_json())
    if host == "api.tiingo.com" and "/tiingo/daily/" in path:
        return httpx.Response(200, json=tiingo_daily(path.split("/")[-2]))
    if host == "services9.arcgis.com" and "Daily_Chokepoints_Data" in path:
        return httpx.Response(200, json=chokepoints_json())
    if host == "api.adsb.lol":
        return httpx.Response(200, json=military_json())
    return httpx.Response(200, json={"ok": True})  # every other host the reachability check visits


def chokepoints_json() -> dict:
    """IMF PortWatch, newest first as asked for: 40 days for three places. Suez drops by half in the last week,
    Panama is steady, and one place has too few days to judge."""
    import datetime as dt
    today = dt.datetime(2026, 12, 10, tzinfo=dt.timezone.utc)
    feats = []
    for back in range(40):
        ms = int((today - dt.timedelta(days=back)).timestamp() * 1000)
        suez = 30 if back < 7 else 60
        feats.append({"attributes": {"portid": "chokepoint1", "portname": "Suez Canal", "date": ms, "n_total": suez, "n_tanker": suez // 3, "n_container": suez // 3, "n_dry_bulk": 5}})
        feats.append({"attributes": {"portid": "chokepoint2", "portname": "Panama Canal", "date": ms, "n_total": 35 + back % 2, "n_tanker": 9, "n_container": 12, "n_dry_bulk": 6}})
        if back < 5:
            feats.append({"attributes": {"portid": "chokepoint9", "portname": "New Strait", "date": ms, "n_total": 4, "n_tanker": 1, "n_container": 1, "n_dry_bulk": 1}})
    feats.append({"attributes": {"portid": "x", "portname": "", "date": None, "n_total": None}})
    return {"features": feats}


def military_json() -> dict:
    """adsb.lol: two aircraft in the air, one parked, one without a position, one with a stale position."""
    return {"ac": [
        {"hex": "ae1234", "flight": "RCH421  ", "t": "C17", "lat": 49.4, "lon": 7.6, "alt_baro": 31000, "gs": 452.3, "seen_pos": 2},
        {"hex": "43c001", "r": "ZZ330", "t": "A332", "lat": 51.7, "lon": -1.6, "alt_baro": 18000, "seen_pos": 10},
        {"hex": "ae0001", "flight": "PARKED", "t": "C130", "lat": 38.8, "lon": -76.9, "alt_baro": "ground"},
        {"hex": "ae0002", "flight": "NOPOS", "t": "F16", "alt_baro": 20000},
        {"hex": "ae0003", "flight": "STALE", "t": "KC135", "lat": 30.0, "lon": 30.0, "alt_baro": 25000, "seen_pos": 900},
    ], "total": 5}


def client(timeout: float = 20.0) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=timeout, follow_redirects=True)
