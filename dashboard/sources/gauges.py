"""Free, mostly keyless sources behind the market-intelligence panels.

Each fetcher returns plain data; scoring lives in dashboard/intel.py. Parsers are
separate functions so they can be tested without the network.
"""
from __future__ import annotations

import datetime as dt
import re
import xml.etree.ElementTree as ET

import httpx

PLAIN_UA = {"User-Agent": f"python-httpx/{httpx.__version__}"}  # some government CDNs stall browser-like agents


def _num(v) -> float | None:
    try:
        return float(str(v).replace(",", "").replace("%", "").strip())
    except (TypeError, ValueError):
        return None


# --- US Treasury: total public debt ("Debt to the Penny") -------------------------------
DEBT_URL = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v2/accounting/od/debt_to_penny"


def parse_debt(payload: dict) -> list[dict]:
    """-> oldest-first [{date, total, public, intragov}] in dollars."""
    out = []
    for r in payload.get("data", []):
        total = _num(r.get("tot_pub_debt_out_amt"))
        if r.get("record_date") and total:
            out.append({"date": r["record_date"], "total": total,
                        "public": _num(r.get("debt_held_public_amt")), "intragov": _num(r.get("intragov_hold_amt"))})
    return sorted(out, key=lambda r: r["date"])


async def fetch_debt(client: httpx.AsyncClient, rows: int = 400) -> list[dict]:
    r = await client.get(DEBT_URL, params={"sort": "-record_date", "page[size]": rows}, headers=PLAIN_UA)
    r.raise_for_status()
    return parse_debt(r.json())


# --- CoinGecko: crypto prices (keyless, rate-limited) -----------------------------------
COINGECKO = "https://api.coingecko.com/api/v3"


def parse_coins(payload: list) -> list[dict]:
    out = []
    for c in payload or []:
        if c.get("current_price") is None:
            continue
        spark = (c.get("sparkline_in_7d") or {}).get("price") or []
        out.append({
            "id": c.get("id"), "symbol": (c.get("symbol") or "").upper(), "name": c.get("name"),
            "price": c["current_price"], "market_cap": c.get("market_cap"), "volume": c.get("total_volume"),
            "chg_24h": c.get("price_change_percentage_24h_in_currency", c.get("price_change_percentage_24h")),
            "chg_7d": c.get("price_change_percentage_7d_in_currency"),
            "spark": [round(v, 6) for v in spark[::4]],  # about 42 points for a week
        })
    return out


async def fetch_coins(client: httpx.AsyncClient, ids: list[str]) -> list[dict]:
    r = await client.get(f"{COINGECKO}/coins/markets", params={
        "vs_currency": "usd", "ids": ",".join(ids), "sparkline": "true", "price_change_percentage": "24h,7d"})
    r.raise_for_status()
    return parse_coins(r.json())


def parse_market_chart(payload: dict) -> list[tuple[str, float, float]]:
    """CoinGecko market_chart -> oldest-first [(YYYY-MM-DD, close, volume)], one row per day."""
    vols = {int(t // 86_400_000): v for t, v in payload.get("total_volumes", [])}
    days: dict[int, tuple[str, float, float]] = {}
    for t, p in payload.get("prices", []):
        day = int(t // 86_400_000)
        iso = dt.datetime.fromtimestamp(t / 1000, dt.timezone.utc).date().isoformat()
        days[day] = (iso, float(p), float(vols.get(day) or 0))
    return [days[k] for k in sorted(days)]


async def fetch_coin_history(client: httpx.AsyncClient, coin: str = "bitcoin", days: int = 365):
    r = await client.get(f"{COINGECKO}/coins/{coin}/market_chart", params={"vs_currency": "usd", "days": days, "interval": "daily"})
    r.raise_for_status()
    return parse_market_chart(r.json())


# --- Bitcoin network and crypto sentiment -------------------------------------------------
def parse_hashrate(payload: dict) -> list[tuple[int, float]]:
    return [(int(h["timestamp"]), float(h["avgHashrate"])) for h in payload.get("hashrates", []) if h.get("avgHashrate")]


async def fetch_hashrate(client: httpx.AsyncClient) -> list[tuple[int, float]]:
    r = await client.get("https://mempool.space/api/v1/mining/hashrate/3m")
    r.raise_for_status()
    return parse_hashrate(r.json())


def parse_crypto_fng(payload: dict) -> list[tuple[int, int, str]]:
    """alternative.me -> oldest-first [(unix ts, value 0-100, label)]."""
    rows = [(int(d["timestamp"]), int(d["value"]), d.get("value_classification", "")) for d in payload.get("data", [])]
    return sorted(rows)


async def fetch_crypto_fng(client: httpx.AsyncClient, days: int = 60):
    r = await client.get("https://api.alternative.me/fng/", params={"limit": days})
    r.raise_for_status()
    return parse_crypto_fng(r.json())


# --- ECB daily reference rates (EUR base) -------------------------------------------------
ECB_90D = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist-90d.xml"


def parse_ecb(text: str) -> list[tuple[str, dict[str, float]]]:
    """-> oldest-first [(date, {CCY: units per 1 EUR})]."""
    out = []
    for cube in ET.fromstring(text).iter():
        if cube.tag.endswith("Cube") and cube.get("time"):
            rates = {c.get("currency"): float(c.get("rate")) for c in cube if c.get("currency") and c.get("rate")}
            if rates:
                out.append((cube.get("time"), rates))
    return sorted(out)


async def fetch_ecb(client: httpx.AsyncClient):
    r = await client.get(ECB_90D, headers=PLAIN_UA)
    r.raise_for_status()
    return parse_ecb(r.text)


# --- CFTC Commitments of Traders (legacy, futures only) -----------------------------------
COT_URL = "https://publicreporting.cftc.gov/resource/6dca-aqww.json"
# CFTC contract market codes.
COT_CONTRACTS = {
    "13874A": "S&P 500 (E-mini)", "209742": "Nasdaq-100 (E-mini)", "239742": "Russell 2000 (E-mini)",
    "1170E1": "VIX", "043602": "10-year Treasury", "042601": "2-year Treasury", "098662": "US dollar index",
    "099741": "Euro", "097741": "Japanese yen", "067651": "Crude oil (WTI)", "023651": "Natural gas",
    "088691": "Gold", "084691": "Silver", "085692": "Copper", "133741": "Bitcoin",
}


def parse_cot(rows: list[dict]) -> dict[str, list[dict]]:
    """-> {code: oldest-first [{date, net, oi}]}; net = large speculators' long minus short."""
    out: dict[str, list[dict]] = {}
    for r in rows or []:
        code = r.get("cftc_contract_market_code")
        long_, short = _num(r.get("noncomm_positions_long_all")), _num(r.get("noncomm_positions_short_all"))
        date = (r.get("report_date_as_yyyy_mm_dd") or "")[:10]
        if not code or long_ is None or short is None or not date:
            continue
        out.setdefault(code, []).append({"date": date, "net": long_ - short, "oi": _num(r.get("open_interest_all"))})
    for rows_ in out.values():
        rows_.sort(key=lambda x: x["date"])
    return out


async def fetch_cot(client: httpx.AsyncClient, codes: list[str], weeks: int = 156) -> dict[str, list[dict]]:
    since = (dt.date.today() - dt.timedelta(weeks=weeks)).isoformat()
    quoted = ",".join(f"'{c}'" for c in codes)
    r = await client.get(COT_URL, headers=PLAIN_UA, params={
        "$select": "cftc_contract_market_code,report_date_as_yyyy_mm_dd,noncomm_positions_long_all,"
                   "noncomm_positions_short_all,open_interest_all",
        "$where": f"cftc_contract_market_code in({quoted}) AND report_date_as_yyyy_mm_dd > '{since}'",
        "$limit": 50000})
    r.raise_for_status()
    return parse_cot(r.json())


# --- AAII investor sentiment survey (weekly, scraped) -------------------------------------
AAII_URL = "https://www.aaii.com/sentimentsurvey/sent_results"
_ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S | re.I)
_CELL = re.compile(r"<t[dh][^>]*>(.*?)</t[dh]>", re.S | re.I)
_TAG = re.compile(r"<[^>]+>")


def parse_aaii(html: str) -> list[dict]:
    """Results table -> newest-first [{date: 'Dec 10', bullish, neutral, bearish}] in percent."""
    out = []
    for row in _ROW.findall(html):
        cells = [_TAG.sub("", c).replace("&nbsp;", " ").strip() for c in _CELL.findall(row)]
        if len(cells) < 4:
            continue
        nums = [_num(c) for c in cells[1:4]]
        if any(n is None for n in nums) or not 95 <= sum(nums) <= 105:
            continue
        out.append({"date": cells[0], "bullish": nums[0], "neutral": nums[1], "bearish": nums[2]})
    return out


async def fetch_aaii(client: httpx.AsyncClient) -> list[dict]:
    r = await client.get(AAII_URL)
    r.raise_for_status()
    rows = parse_aaii(r.text)
    if not rows:
        raise ValueError("AAII page had no survey rows (layout changed or the request was blocked)")
    return rows


# --- CNN Fear & Greed (one input to our own composite; often refuses servers) -------------
async def fetch_cnn_fng(client: httpx.AsyncClient) -> dict:
    r = await client.get("https://production.dataviz.cnn.io/index/fearandgreed/graphdata")
    r.raise_for_status()
    fg = r.json().get("fear_and_greed", {})
    if fg.get("score") is None:
        raise ValueError("no score in CNN response")
    return {"score": float(fg["score"]), "rating": fg.get("rating")}


# --- Polymarket: most-traded open events (Gamma API) --------------------------------------
GAMMA_EVENTS = "https://gamma-api.polymarket.com/events"
SKIP_TAGS = {"sports", "esports", "nba", "nfl", "nhl", "mlb", "soccer", "tennis", "golf", "ufc", "mma", "cricket",
             "f1", "boxing", "pop culture", "culture", "movies", "music", "celebrities", "games", "awards"}


def _jsonish(v):
    if isinstance(v, str):
        import json
        try:
            return json.loads(v)
        except ValueError:
            return None
    return v


def parse_events(payload: list, limit: int = 30) -> list[dict]:
    """Gamma events -> ranked rows; sports and entertainment are dropped."""
    out = []
    for e in payload or []:
        tags = {(t.get("label") or t.get("slug") or "").lower() for t in e.get("tags") or []}
        if tags & SKIP_TAGS or not e.get("title"):
            continue
        markets = [m for m in e.get("markets") or [] if not m.get("closed")]
        best = None
        for m in markets:
            prices, names = _jsonish(m.get("outcomePrices")) or [], _jsonish(m.get("outcomes")) or []
            p = _num(prices[0]) if prices else None
            if p is None:
                continue
            row = {"question": m.get("groupItemTitle") or m.get("question") or e["title"], "yes": p,
                   "outcome": names[0] if names else "Yes", "chg_1d": _num(m.get("oneDayPriceChange")),
                   "volume_24h": _num(m.get("volume24hr")) or 0.0}
            if best is None or row["volume_24h"] > best["volume_24h"]:
                best = row
        if not best:
            continue
        out.append({"id": str(e.get("id")), "title": e["title"], "url": f"https://polymarket.com/event/{e.get('slug')}",
                    "volume_24h": _num(e.get("volume24hr")) or best["volume_24h"], "volume": _num(e.get("volume")),
                    "end": (e.get("endDate") or "")[:10] or None, "markets": len(markets), "lead": best, "source": "Polymarket",
                    "tags": sorted(t for t in tags if t)[:4]})
    out.sort(key=lambda r: -(r["volume_24h"] or 0))
    return out[:limit]


async def fetch_events(client: httpx.AsyncClient, limit: int = 30) -> list[dict]:
    r = await client.get(GAMMA_EVENTS, params={"closed": "false", "active": "true", "order": "volume24hr",
                                               "ascending": "false", "limit": 100})
    r.raise_for_status()
    return parse_events(r.json(), limit)


# --- Kalshi: open events (public market data, no key) --------------------------------------
KALSHI = "https://external-api.kalshi.com/trade-api/v2"
KALSHI_SKIP = {"sports", "entertainment", "culture", "mentions"}
# Kalshi no longer reliably labels an event's category, so sports series are also caught by ticker.
KALSHI_SPORT = re.compile(r"^KX(NFL|NBA|WNBA|MLB|NHL|NCAA|MLS|EPL|UFC|ATP|WTA|PGA|F1|NASCAR|SOCCER|TENNIS|GOLF|CFB|CBB|"
                          r"UCL|LALIGA|SERIEA|BUNDES|LIGUE|BOXING|CRICKET|ESPORT|MVE|MULTIGAME)", re.I)


def parse_kalshi(payload: dict) -> list[dict]:
    """One page of Kalshi events with nested markets -> rows shaped like parse_events' rows.
    Volumes are contracts, each worth at most $1, so they sit on roughly the same scale as dollars."""
    out = []
    for e in payload.get("events") or []:
        series = e.get("series_ticker") or ""
        if not e.get("title") or (e.get("category") or "").lower() in KALSHI_SKIP or KALSHI_SPORT.match(series):
            continue
        markets = [m for m in e.get("markets") or [] if m.get("status") in (None, "active", "open")]
        best, total = None, 0.0
        for m in markets:
            vol = _num(m.get("volume_24h_fp")) or 0.0
            total += vol
            p = _num(m.get("last_price_dollars"))
            bid, ask = _num(m.get("yes_bid_dollars")), _num(m.get("yes_ask_dollars"))
            if bid is not None and ask is not None and 0 < ask - bid <= 0.1:
                p = (bid + ask) / 2  # a tight quote says more than the last trade, which can be hours old
            if p is None or not 0 <= p <= 1:
                continue
            prev = _num(m.get("previous_price_dollars"))
            row = {"question": m.get("yes_sub_title") or m.get("title") or e["title"], "yes": p, "outcome": "Yes",
                   "chg_1d": p - prev if prev else None, "volume_24h": vol}
            if best is None or vol > best["volume_24h"]:
                best = row
        if not best or total <= 0:
            continue
        closes = sorted(m["close_time"][:10] for m in markets if m.get("close_time"))
        out.append({"id": f"kalshi:{e.get('event_ticker')}", "title": e["title"],
                    "url": f"https://kalshi.com/markets/{series.lower()}" if series else "https://kalshi.com",
                    "volume_24h": total, "volume": sum(_num(m.get("volume_fp")) or 0.0 for m in markets),
                    "end": closes[0] if closes else None, "markets": len(markets), "lead": best, "source": "Kalshi",
                    "tags": [e["category"].lower()] if e.get("category") else []})
    return out


async def fetch_kalshi(client: httpx.AsyncClient, limit: int = 20, pages: int = 5) -> list[dict]:
    """Kalshi cannot sort by volume, so read a bounded number of pages and rank what was seen."""
    rows, cursor, seen = [], None, set()
    for _ in range(pages):
        params = {"status": "open", "with_nested_markets": "true", "limit": 200}
        if cursor:
            params["cursor"] = cursor
        r = await client.get(f"{KALSHI}/events", params=params, headers=PLAIN_UA)
        r.raise_for_status()
        body = r.json()
        for row in parse_kalshi(body):
            if row["id"] not in seen:  # pages are not a snapshot, so an event can repeat
                seen.add(row["id"])
                rows.append(row)
        rows = sorted(rows, key=lambda x: -x["volume_24h"])[:limit]  # never hold more than the keepers
        cursor = body.get("cursor")
        if not cursor:
            break
    return rows


# --- Stooq: keyless daily bars, for index tiles no other free source covers -----------------
STOOQ_DAILY = "https://stooq.com/q/d/l/"


def parse_stooq(text: str) -> list[tuple[str, float]]:
    """Daily CSV (Date,Open,High,Low,Close,Volume) -> oldest-first [(date, close)]. Stooq answers
    "No data" or an HTML page instead of an error status, and both parse to []."""
    lines = [ln.split(",") for ln in text.strip().splitlines()]
    if not lines or [c.strip().lower() for c in lines[0][:5]] != ["date", "open", "high", "low", "close"]:
        return []
    out = []
    for row in lines[1:]:
        close = _num(row[4]) if len(row) >= 5 else None
        if close is not None and re.fullmatch(r"\d{4}-\d{2}-\d{2}", row[0]):
            out.append((row[0], close))
    return sorted(out)


async def fetch_stooq(client: httpx.AsyncClient, symbol: str, days: int = 14) -> list[tuple[str, float]]:
    today = dt.date.today()
    r = await client.get(STOOQ_DAILY, params={"s": symbol.lower(), "i": "d", "d1": f"{today - dt.timedelta(days=days):%Y%m%d}",
                                              "d2": f"{today:%Y%m%d}"})
    r.raise_for_status()
    rows = parse_stooq(r.text)
    if len(rows) < 2:
        raise ValueError(f"Stooq had no daily bars for {symbol}: {r.text[:60]!r}")
    return rows


# --- SEC 8-K "current report" filings -----------------------------------------------------
EIGHT_K_URL = ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=8-K&company=&dateb="
               "&owner=include&start=0&count=100&output=atom")
ATOM = "{http://www.w3.org/2005/Atom}"
ITEM_RE = re.compile(r"Item (\d\.\d\d)")
TITLE_RE = re.compile(r"^(8-K(?:/A)?) - (.+?) \((\d+)\)")
# 8-K item numbers worth a trader's attention, with plain labels.
ITEMS = {
    "1.01": "Material agreement", "1.02": "Agreement terminated", "1.03": "Bankruptcy", "1.05": "Cybersecurity incident",
    "2.01": "Acquisition or disposal completed", "2.02": "Earnings results", "2.03": "New debt obligation",
    "2.04": "Debt acceleration", "2.05": "Restructuring costs", "2.06": "Impairment", "3.01": "Delisting notice",
    "3.02": "Unregistered share sale", "4.01": "Auditor change", "4.02": "Past financials unreliable",
    "5.01": "Change of control", "5.02": "Executive or director change", "5.03": "Bylaw change",
    "5.07": "Shareholder vote", "7.01": "Regulation FD disclosure", "8.01": "Other event", "9.01": "Exhibits",
}
HIGH_ITEMS = {"1.03", "1.05", "2.04", "2.06", "3.01", "4.02", "5.01"}
NOISE_ITEMS = {"9.01", "5.07", "5.03", "7.01", "8.01"}


def parse_8k(text: str) -> list[dict]:
    """Latest-filings Atom feed -> one row per filing with its item numbers."""
    out, seen = [], set()
    for e in ET.fromstring(text).iter(f"{ATOM}entry"):
        m = TITLE_RE.match((e.findtext(f"{ATOM}title") or "").strip())
        link = e.find(f"{ATOM}link")
        href = link.get("href", "") if link is not None else ""
        acc = re.search(r"(\d{10}-\d{2}-\d{6})", (e.findtext(f"{ATOM}id") or "") + href)
        if not m or not acc or acc.group(1) in seen:
            continue
        seen.add(acc.group(1))
        items = sorted(set(ITEM_RE.findall(e.findtext(f"{ATOM}summary") or "")))
        out.append({"id": acc.group(1), "form": m.group(1), "company": m.group(2).strip(), "cik": int(m.group(3)),
                    "filed": e.findtext(f"{ATOM}updated") or "", "url": href, "items": items,
                    "high": bool(set(items) & HIGH_ITEMS)})
    return out


async def fetch_8k(client: httpx.AsyncClient, user_agent: str) -> list[dict]:
    r = await client.get(EIGHT_K_URL, headers={"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"})
    r.raise_for_status()
    return parse_8k(r.text)


# --- Finnhub earnings calendar (free key) -------------------------------------------------
def parse_earnings(payload: dict) -> list[dict]:
    out = []
    for r in payload.get("earningsCalendar", []):
        if r.get("symbol") and r.get("date"):
            out.append({"symbol": r["symbol"], "date": r["date"], "hour": r.get("hour") or "",
                        "eps_est": r.get("epsEstimate"), "eps": r.get("epsActual"),
                        "rev_est": r.get("revenueEstimate"), "rev": r.get("revenueActual"),
                        "quarter": r.get("quarter"), "year": r.get("year")})
    return sorted(out, key=lambda r: (r["date"], r["symbol"]))


async def fetch_earnings(client: httpx.AsyncClient, token: str, days: int = 14) -> list[dict]:
    today = dt.date.today()
    r = await client.get("https://finnhub.io/api/v1/calendar/earnings", params={
        "from": (today - dt.timedelta(days=2)).isoformat(), "to": (today + dt.timedelta(days=days)).isoformat(), "token": token})
    r.raise_for_status()
    return parse_earnings(r.json())
