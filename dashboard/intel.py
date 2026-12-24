"""Market-intelligence gauges: collectors on a schedule, each with a freshness record.

Design: every dataset is one job with a cadence and a maximum allowed age. Jobs run
one at a time (the server is small), write their result to the cache under
"intel:<name>", and record when they last worked. /api/health reports each one as
fresh, stale, failing or waiting for a key. Scoring functions are pure and tested.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import hashlib
import json
import logging
import os
import re
import shutil
import statistics
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Awaitable, Callable

import httpx

from . import heal, net
from .db import Store
from .sources import fred, gauges, tiingo, world, supply

log = logging.getLogger("dashboard.intel")
Obs = list[tuple[str, float]]

# --- pure helpers -----------------------------------------------------------------------


def pct_rank(history: list[float], value: float) -> float | None:
    """Where `value` sits in `history`, 0-100 (share of observations at or below it)."""
    if len(history) < 20:
        return None
    return 100.0 * sum(1 for h in history if h <= value) / len(history)


def roc(values: list[float], n: int) -> float | None:
    """Percent change over the last n observations."""
    if len(values) <= n or not values[-n - 1]:
        return None
    return (values[-1] / values[-n - 1] - 1) * 100


def sma(values: list[float], n: int) -> float | None:
    return sum(values[-n:]) / n if len(values) >= n else None


def clamp(v: float, lo: float = 0.0, hi: float = 100.0) -> float:
    return max(lo, min(hi, v))


def at_or_before(obs: Obs, date: str) -> tuple[str, float] | None:
    for d, v in reversed(obs):
        if d <= date:
            return d, v
    return None


def days_ago(iso: str, n: int) -> str:
    return (dt.date.fromisoformat(iso) - dt.timedelta(days=n)).isoformat()


# --- yield curve ------------------------------------------------------------------------
TENORS = [("1M", "DGS1MO", 1 / 12), ("3M", "DGS3MO", 0.25), ("6M", "DGS6MO", 0.5), ("1Y", "DGS1", 1), ("2Y", "DGS2", 2),
          ("3Y", "DGS3", 3), ("5Y", "DGS5", 5), ("7Y", "DGS7", 7), ("10Y", "DGS10", 10), ("20Y", "DGS20", 20), ("30Y", "DGS30", 30)]


def build_curve(series: dict[str, Obs]) -> dict:
    """Treasury par yields by tenor: today, a month ago, a year ago, plus the two watched spreads."""
    dates = [obs[-1][0] for obs in series.values() if obs]
    if not dates:
        raise ValueError("no Treasury yields")
    as_of = max(dates)
    points = []
    for label, sid, years in TENORS:
        obs = series.get(sid) or []
        now, m1, y1 = at_or_before(obs, as_of), at_or_before(obs, days_ago(as_of, 30)), at_or_before(obs, days_ago(as_of, 365))
        if now:
            points.append({"tenor": label, "years": years, "now": now[1], "month_ago": m1[1] if m1 else None,
                           "year_ago": y1[1] if y1 else None})

    def spread(long_id: str, short_id: str) -> dict | None:
        short = dict(series.get(short_id) or [])
        s = [(d, round(v - short[d], 3)) for d, v in series.get(long_id) or [] if d in short]
        if not s:
            return None
        inverted_days = 0
        for _, v in reversed(s):
            if v >= 0:
                break
            inverted_days += 1
        return {"latest": s[-1][1], "date": s[-1][0], "inverted": s[-1][1] < 0, "inverted_days": inverted_days,
                "series": s[-500:]}

    return {"as_of": as_of, "points": points, "spread_10y_2y": spread("DGS10", "DGS2"), "spread_10y_3m": spread("DGS10", "DGS3MO")}


# --- stress gauges ----------------------------------------------------------------------
STRESS = [
    ("STLFSI4", "St. Louis Fed stress index", "", 2, "Weekly. Zero is average stress; above zero is tighter than normal."),
    ("NFCI", "Chicago Fed financial conditions", "", 2, "Weekly. Positive means tighter than average conditions."),
    ("BAMLH0A0HYM2", "High-yield bond spread", "%", 2, "Extra yield on junk bonds over Treasuries. Rises when credit fear rises."),
    ("BAMLC0A0CM", "Investment-grade spread", "%", 2, "Extra yield on investment-grade corporate bonds over Treasuries."),
    ("VIXCLS", "VIX", "", 1, "Expected S&P 500 volatility over 30 days, from option prices."),
    ("T10Y2Y", "10-year minus 2-year yield", "pt", 2, "Negative means the curve is inverted."),
]


def stress_card(sid: str, label: str, unit: str, decimals: int, note: str, obs: Obs, higher_is_stress: bool = True) -> dict | None:
    if len(obs) < 2:
        return None
    vals = [v for _, v in obs]
    rank = pct_rank(vals, vals[-1])
    level = None
    if rank is not None:
        stress = rank if higher_is_stress else 100 - rank
        level = "high" if stress >= 85 else "elevated" if stress >= 65 else "normal" if stress >= 20 else "calm"
    return {"id": sid, "label": label, "unit": unit, "decimals": decimals, "note": note, "latest": obs[-1], "prior": obs[-2],
            "percentile": round(rank) if rank is not None else None, "level": level, "series": obs[-260:]}


def build_stress(series: dict[str, Obs]) -> dict:
    cards = []
    for sid, label, unit, decimals, note in STRESS:
        card = stress_card(sid, label, unit, decimals, note, series.get(sid) or [], higher_is_stress=sid != "T10Y2Y")
        if card:
            cards.append(card)
    if not cards:
        raise ValueError("no stress series")
    ranked = [c["percentile"] for c in cards if c["percentile"] is not None and c["id"] != "T10Y2Y"]
    score = round(sum(ranked) / len(ranked)) if ranked else None
    return {"cards": cards, "score": score,
            "label": None if score is None else "High stress" if score >= 80 else "Elevated" if score >= 60 else "Normal" if score >= 25 else "Calm"}


# --- national debt ----------------------------------------------------------------------
def build_debt(rows: list[dict]) -> dict:
    if len(rows) < 2:
        raise ValueError("no debt rows")
    last = rows[-1]

    def back(days: int) -> dict | None:
        target = days_ago(last["date"], days)
        prior = [r for r in rows if r["date"] <= target]
        return prior[-1] if prior else None

    y1, m1 = back(365), back(30)
    per_second = None
    if y1:
        span = (dt.date.fromisoformat(last["date"]) - dt.date.fromisoformat(y1["date"])).days * 86400
        per_second = (last["total"] - y1["total"]) / span if span else None
    return {"as_of": last["date"], "total": last["total"], "public": last["public"], "intragov": last["intragov"],
            "change_1d": last["total"] - rows[-2]["total"], "change_30d": last["total"] - m1["total"] if m1 else None,
            "change_1y": last["total"] - y1["total"] if y1 else None, "per_second": per_second,
            "series": [(r["date"], r["total"]) for r in rows[-260:]]}


# --- foreign exchange from ECB reference rates ------------------------------------------
FX_PAIRS = [("EUR/USD", "EUR", "USD"), ("USD/JPY", "USD", "JPY"), ("GBP/USD", "GBP", "USD"), ("USD/CNY", "USD", "CNY"),
            ("USD/CAD", "USD", "CAD"), ("USD/CHF", "USD", "CHF"), ("AUD/USD", "AUD", "USD"), ("USD/MXN", "USD", "MXN"),
            ("USD/INR", "USD", "INR"), ("USD/KRW", "USD", "KRW")]


def cross(rates: dict[str, float], base: str, quote: str) -> float | None:
    """Units of `quote` per one `base`, from EUR-based reference rates."""
    b = 1.0 if base == "EUR" else rates.get(base)
    q = 1.0 if quote == "EUR" else rates.get(quote)
    return q / b if b and q else None


def build_fx(days: list[tuple[str, dict[str, float]]]) -> dict:
    if len(days) < 2:
        raise ValueError("no ECB rates")
    rows = []
    for label, base, quote in FX_PAIRS:
        series = [(d, cross(r, base, quote)) for d, r in days]
        series = [(d, v) for d, v in series if v]
        if len(series) < 2:
            continue
        vals = [v for _, v in series]
        rows.append({"pair": label, "rate": vals[-1], "chg_1d": roc(vals, 1), "chg_30d": roc(vals, min(21, len(vals) - 1)),
                     "series": [round(v, 5) for v in vals[-60:]]})
    # Broad dollar move: average of USD's change against the listed currencies (positive = dollar stronger).
    usd = [r["chg_1d"] if r["pair"].startswith("USD/") else -r["chg_1d"] for r in rows if r["chg_1d"] is not None]
    return {"as_of": days[-1][0], "pairs": rows, "dollar_1d": sum(usd) / len(usd) if usd else None}


# --- CFTC positioning -------------------------------------------------------------------
def build_cot(data: dict[str, list[dict]]) -> dict:
    rows = []
    for code, label in gauges.COT_CONTRACTS.items():
        hist = data.get(code) or []
        if len(hist) < 2:
            continue
        nets = [h["net"] for h in hist]
        rank = pct_rank(nets, nets[-1])
        rows.append({"code": code, "label": label, "date": hist[-1]["date"], "net": nets[-1], "change": nets[-1] - nets[-2],
                     "oi": hist[-1]["oi"], "net_pct_oi": nets[-1] / hist[-1]["oi"] * 100 if hist[-1]["oi"] else None,
                     "percentile": round(rank) if rank is not None else None, "series": nets[-104:]})
    if not rows:
        raise ValueError("no COT rows")
    return {"as_of": max(r["date"] for r in rows), "rows": rows}


# --- regime radar -----------------------------------------------------------------------
def vwap(closes: list[float], volumes: list[float], n: int = 30) -> float | None:
    pairs = [(c, v) for c, v in zip(closes[-n:], volumes[-n:]) if c and v]
    total = sum(v for _, v in pairs)
    return sum(c * v for c, v in pairs) / total if total else None


def build_regime(*, usdjpy: list[float], qqq: list[float], xlp: list[float], btc: list[float], btc_vol: list[float],
                 hashrate: list[float], hy_spread: list[float], crypto_fng: int | None) -> dict:
    """Seven independent risk-on / risk-off checks. A check with missing data is left out of the tally."""
    def sig(name: str, ok: bool | None, value: str, rule: str) -> dict:
        return {"name": name, "bullish": ok, "value": value, "rule": rule}

    signals = []
    r = roc(usdjpy, 21)
    signals.append(sig("Liquidity", None if r is None else r > -2, "–" if r is None else f"USD/JPY {r:+.1f}% in a month",
                       "Risk-on unless the yen jumps more than 2% in a month (a carry-trade squeeze)"))
    b5, q5 = roc(btc, 5), roc(qqq, 5)
    gap = None if b5 is None or q5 is None else abs(b5 - q5)
    signals.append(sig("Flow alignment", None if gap is None else gap < 5,
                       "–" if gap is None else f"Bitcoin {b5:+.1f}% vs Nasdaq {q5:+.1f}% over 5 days",
                       "Risk-on when Bitcoin and the Nasdaq move within 5 points of each other"))
    q20, x20 = roc(qqq, 20), roc(xlp, 20)
    signals.append(sig("Risk appetite", None if q20 is None or x20 is None else q20 > x20,
                       "–" if q20 is None or x20 is None else f"Nasdaq {q20:+.1f}% vs staples {x20:+.1f}% over 20 days",
                       "Risk-on when growth stocks beat consumer staples"))
    s50, vw = sma(btc, 50), vwap(btc, btc_vol)
    signals.append(sig("Bitcoin trend", None if not btc or s50 is None or vw is None else btc[-1] > s50 and btc[-1] > vw,
                       "–" if not btc or s50 is None else f"${btc[-1]:,.0f} vs 50-day average ${s50:,.0f}",
                       "Risk-on above both the 50-day average and the 30-day volume-weighted price"))
    h = roc(hashrate, 30)
    signals.append(sig("Bitcoin hash rate", None if h is None else h > 3, "–" if h is None else f"{h:+.1f}% in 30 days",
                       "Risk-on when miners add more than 3% capacity in a month"))
    hy50 = sma(hy_spread, 50)
    signals.append(sig("Credit", None if hy50 is None else hy_spread[-1] < hy50,
                       "–" if hy50 is None else f"Junk spread {hy_spread[-1]:.2f}% vs 50-day average {hy50:.2f}%",
                       "Risk-on while the high-yield spread is below its 50-day average"))
    signals.append(sig("Crypto sentiment", None if crypto_fng is None else crypto_fng > 50,
                       "–" if crypto_fng is None else f"{crypto_fng} of 100", "Risk-on above 50 on the crypto fear and greed index"))
    known = [s for s in signals if s["bullish"] is not None]
    bullish = sum(1 for s in known if s["bullish"])
    share = bullish / len(known) if known else None
    s200 = sma(btc, 200)
    return {"signals": signals, "bullish": bullish, "known": len(known), "share": share,
            "verdict": None if share is None else "Risk on" if share >= 0.57 else "Defensive",
            "mayer": btc[-1] / s200 if btc and s200 else None}


# --- fear and greed composite -----------------------------------------------------------
FG_WEIGHTS = {"volatility": 15, "trend": 15, "momentum": 10, "credit": 15, "liquidity": 10, "breadth": 15,
              "sentiment": 10, "positioning": 10}
FG_NOTES = {
    "volatility": "VIX against its last year; a low VIX reads as greed",
    "trend": "S&P 500 against its 125-day average, ranked over the last year",
    "momentum": "S&P 500 change over 20 days, ranked over the last year",
    "credit": "High-yield bond spread against its last year; a narrow spread reads as greed",
    "liquidity": "Chicago Fed financial conditions; loose conditions read as greed",
    "breadth": "Share of the 11 sector funds trading above their 50-day average",
    "sentiment": "Average of the surveys and indexes that could be reached",
    "positioning": "Large speculators' net S&P 500 futures position against three years",
}


def fg_label(score: float) -> str:
    return ("Extreme fear" if score < 25 else "Fear" if score < 45 else "Neutral" if score < 55
            else "Greed" if score < 75 else "Extreme greed")


def rolling_ratio(values: list[float], n: int) -> list[float]:
    """value / its n-observation average - 1, for every point that has n observations behind it."""
    out, run = [], sum(values[:n])
    for i in range(n, len(values) + 1):
        out.append(values[i - 1] / (run / n) - 1)
        if i < len(values):
            run += values[i] - values[i - n]
    return out


def build_fear_greed(*, vix: list[float], spx: list[float], hy: list[float], nfci: list[float],
                     sectors_above: tuple[int, int] | None, aaii: dict | None, cnn: float | None,
                     crypto_fng: int | None, cot_pct: float | None, year: int = 252) -> dict:
    parts: dict[str, dict] = {}

    def put(key: str, score: float | None, detail: str):
        if score is not None:
            parts[key] = {"key": key, "score": round(clamp(score)), "weight": FG_WEIGHTS[key], "detail": detail,
                          "note": FG_NOTES[key]}

    if len(vix) >= 60:
        r = pct_rank(vix[-year:], vix[-1])
        put("volatility", None if r is None else 100 - r, f"VIX {vix[-1]:.1f}")
    if len(spx) >= 125 + 60:
        ratio = rolling_ratio(spx, 125)
        put("trend", pct_rank(ratio[-year:], ratio[-1]), f"S&P 500 {ratio[-1] * 100:+.1f}% from its 125-day average")
    if len(spx) >= 20 + 60:
        rocs = [(spx[i] / spx[i - 20] - 1) * 100 for i in range(20, len(spx))]
        put("momentum", pct_rank(rocs[-year:], rocs[-1]), f"S&P 500 {rocs[-1]:+.1f}% over 20 days")
    if len(hy) >= 60:
        r = pct_rank(hy[-year:], hy[-1])
        put("credit", None if r is None else 100 - r, f"Junk spread {hy[-1]:.2f}%")
    if len(nfci) >= 20:
        r = pct_rank(nfci[-104:], nfci[-1])
        put("liquidity", None if r is None else 100 - r, f"Conditions index {nfci[-1]:+.2f}")
    if sectors_above and sectors_above[1]:
        put("breadth", 100 * sectors_above[0] / sectors_above[1], f"{sectors_above[0]} of {sectors_above[1]} sectors above their 50-day average")
    feels, names = [], []
    if aaii:
        feels.append(clamp(50 + (aaii["bullish"] - aaii["bearish"]) * 1.25))
        names.append(f"AAII bulls {aaii['bullish']:.0f}% vs bears {aaii['bearish']:.0f}%")
    if cnn is not None:
        feels.append(cnn)
        names.append(f"CNN index {cnn:.0f}")
    if crypto_fng is not None:
        feels.append(float(crypto_fng))
        names.append(f"crypto index {crypto_fng}")
    if feels:
        put("sentiment", sum(feels) / len(feels), "; ".join(names))
    if cot_pct is not None:
        put("positioning", cot_pct, f"Speculators' S&P futures position at the {cot_pct:.0f}th percentile")

    if not parts:
        raise ValueError("no inputs for the fear and greed composite")
    weight = sum(p["weight"] for p in parts.values())
    score = sum(p["score"] * p["weight"] for p in parts.values()) / weight
    return {"score": round(score), "label": fg_label(score), "parts": [parts[k] for k in FG_WEIGHTS if k in parts],
            "missing": [k for k in FG_WEIGHTS if k not in parts], "coverage": round(100 * weight / sum(FG_WEIGHTS.values()))}


# --- host reachability probe ------------------------------------------------------------
# Hosts the dashboard uses now, or plans to use for the map and news phases. The probe runs on
# the server, because cloud hosts are refused by some sites that answer a home connection.
# An optional fourth item tunes one check: `plain` sends a plain client user agent (FRED and some
# government hosts stall browser-like ones), `sec` sends SEC_USER_AGENT, `timeout` overrides 20 s,
# `expect` is text the body must contain (some sites answer 200 with a "verify you are human" page),
# and `key` names the environment variable holding the site's key and how it is sent ("param:<name>"
# or "bearer"). A keyed site that refuses us is never reported as working.
PROBE = [
    ("FRED", fred.API_URL + "?series_id=DGS10&file_type=json&observation_start=2026-01-01", "now",
     {"plain": True, "timeout": 75, "expect": "observations", "key": (fred.KEY_ENV, "param:api_key")}),
    ("Tiingo", "https://api.tiingo.com/api/test", "now"),
    ("SEC EDGAR", "https://www.sec.gov/files/company_tickers.json", "now", {"sec": True}),
    ("Polymarket data", "https://data-api.polymarket.com/v2/trades?limit=1", "now"),
    ("Treasury fiscal data", gauges.DEBT_URL + "?page[size]=1", "markets"),
    ("CoinGecko", gauges.COINGECKO + "/ping", "markets"),
    ("mempool.space", "https://mempool.space/api/v1/mining/hashrate/1m", "markets"),
    ("alternative.me", "https://api.alternative.me/fng/?limit=1", "markets"),
    ("ECB", "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml", "markets"),
    ("CFTC", gauges.COT_URL + "?$limit=1", "markets"),
    ("AAII", gauges.AAII_URL, "markets"),
    ("CNN fear and greed", "https://production.dataviz.cnn.io/index/fearandgreed/graphdata", "markets"),
    ("Polymarket events", gauges.GAMMA_EVENTS + "?limit=1", "markets"),
    ("Kalshi", gauges.KALSHI + "/events?limit=1", "markets"),
    ("Stooq", gauges.STOOQ_DAILY + "?s=es.f&i=d", "markets", {"expect": "Date,Open"}),
    ("Finnhub", "https://finnhub.io/api/v1/calendar/earnings", "markets", {"key": ("FINNHUB_API_KEY", "param:token")}),
    ("Yahoo Finance", "https://query1.finance.yahoo.com/v8/finance/chart/SPY?range=1d&interval=1h", "markets"),
    ("BIS", "https://stats.bis.org/api/v2/structure/dataflow/BIS/WS_CBPOL/1.0", "markets"),
    ("USGS earthquakes", "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/4.5_day.geojson", "map", {"plain": True}),
    ("GDACS", world.GDACS_URL, "map", {"plain": True, "expect": "<rss"}),
    ("NASA EONET", "https://eonet.gsfc.nasa.gov/api/v3/events?limit=1", "map"),
    ("NASA FIRMS", "https://firms.modaps.eosdis.nasa.gov/api/", "map"),
    ("NWS alerts", "https://api.weather.gov/alerts/active?status=actual&severity=Extreme", "map", {"plain": True}),
    ("UCDP", "https://ucdpapi.pcr.uu.se/api/gedevents/24.1?pagesize=1", "map"),
    ("Cloudflare Radar", "https://api.cloudflare.com/client/v4/radar/annotations/outages?limit=1", "map",
     {"key": ("CLOUDFLARE_API_TOKEN", "bearer")}),
    ("adsb.lol", "https://api.adsb.lol/v2/mil", "map"),
    ("IMF PortWatch", "https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services?f=json", "map"),
    ("OFAC sanctions", "https://sanctionslistservice.ofac.treas.gov/api/PublicationPreview/exports/SDN.XML", "map"),
    ("OpenFreeMap tiles", "https://tiles.openfreemap.org/styles/dark", "map"),
    ("GDELT", "http://data.gdeltproject.org/gdeltv2/lastupdate.txt", "news"),
    ("GDELT API", "https://api.gdeltproject.org/api/v2/doc/doc?query=sanctions&mode=timelinevol&format=json&timespan=1d", "news"),
    ("Reddit", "https://www.reddit.com/r/wallstreetbets/hot.json?limit=1", "news"),
]


PROBE_SIGNATURE = hashlib.sha1(repr(PROBE).encode()).hexdigest()[:12]


async def probe_one(client, name: str, url: str, phase: str, opts: dict | None = None) -> dict:
    opts = opts or {}
    t0 = time.time()
    row = {"name": name, "host": re.sub(r"^https?://([^/]+).*", r"\1", url), "phase": phase}
    headers = dict(gauges.PLAIN_UA) if opts.get("plain") else {}
    if opts.get("sec"):
        if not os.environ.get("SEC_USER_AGENT"):
            return {**row, "status": None, "ok": False, "ms": 0, "error": "SEC_USER_AGENT is not set, and the SEC refuses requests without it"}
        headers["User-Agent"] = os.environ["SEC_USER_AGENT"]
    env, how = opts.get("key") or (None, "")
    secret = os.environ.get(env) if env else None
    params = None
    if secret and how == "bearer":
        headers["Authorization"] = f"Bearer {secret}"
    elif secret and how.startswith("param:"):
        # httpx replaces a URL's own query with `params`, so keep the probe URL's arguments too
        params = {**dict(httpx.URL(url).params), how.split(":", 1)[1]: secret}
    try:
        # headers and the first bytes are enough; never hold a big body
        async with client.stream("GET", url, headers=headers or None, params=params, timeout=opts.get("timeout", 20)) as r:
            head = b""
            async for chunk in r.aiter_bytes():
                head += chunk
                if len(head) > 20_000:
                    break
            code, page = r.status_code, "html" in r.headers.get("content-type", "")
            row.update(status=code, ok=code < 400, ms=round((time.time() - t0) * 1000))
            if code < 400:
                if opts.get("expect") and opts["expect"].encode() not in head:
                    row.update(ok=False, error="answered, but with a page instead of data (the site gates automated requests)")
            elif env and not secret and code in (400, 401, 403) and not page:
                # The site answers this server; it only wants a key we have not been given.
                row.update(needs=env, error=f"reachable, but it needs a key: set {env}")
            elif env and secret:
                row.update(error=f"the site refused the key in {env} (status {code})")
            elif page:
                row.update(error="answered with a block page (the site gates automated requests)")
            else:
                row.update(error=f"answered with an error (status {code})")
    except Exception as e:  # noqa: BLE001
        row.update(status=None, ok=False, ms=round((time.time() - t0) * 1000), error=f"{type(e).__name__}: {e}"[:160])
    return row


# --- server vitals ----------------------------------------------------------------------
def system_stats(db_path: str | None = None) -> dict:
    out: dict = {}
    try:
        info = {}
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":", 1)
                info[k] = int(v.split()[0]) * 1024
        out["memory"] = {"total": info.get("MemTotal"), "available": info.get("MemAvailable"),
                         "swap_total": info.get("SwapTotal"), "swap_free": info.get("SwapFree")}
        with open("/proc/self/status") as f:
            for line in f:
                if line.startswith("VmRSS:"):
                    out["process_rss"] = int(line.split()[1]) * 1024
    except OSError:
        pass  # not Linux (a Mac during development)
    try:
        du = shutil.disk_usage(os.path.dirname(db_path) if db_path else "/")
        out["disk"] = {"total": du.total, "free": du.free}
        if db_path and os.path.exists(db_path):
            out["database"] = os.path.getsize(db_path)
    except OSError:
        pass
    try:
        out["load"] = os.getloadavg()[0]
    except OSError:
        pass
    return out


LAB_BREADTH_FILE = "/opt/lab/data/lab/derived/breadth.json"


def read_lab_breadth(path: Path, history: int = 90) -> tuple[dict | None, str | None]:
    """(breadth, None) from the lab's nightly file, or (None, why there is none)."""
    try:
        raw = json.loads(path.read_text())
        latest, hist = raw["latest"], raw["history"][-history:]
        return {"as_of": raw["as_of"], "universe": raw["universe"], "min_price": raw.get("min_price"),
                "latest": latest, "history": hist}, None
    except FileNotFoundError:
        return None, "the research lab has not written its breadth file yet"
    except Exception as e:  # noqa: BLE001 - a half-written or odd file must not take the sector view down with it
        return None, f"the lab's breadth file could not be read ({type(e).__name__})"


# --- the job runner ---------------------------------------------------------------------
@dataclass
class Job:
    name: str
    label: str
    fn: Callable[[], Awaitable[object]]
    every: int       # seconds between runs
    max_age: int     # older than this is "stale" on the health panel
    needs: str | None = None  # environment variable this job cannot run without


class Intel:
    def __init__(self, cfg: dict, store: Store):
        self.cfg = cfg
        self.icfg = cfg.get("intel", {})
        self.store = store
        self.meta: dict[str, dict] = store.get("intel_meta", {})
        self._fred: dict[str, tuple[float, Obs]] = {}
        self._daily: dict[str, tuple[float, list]] = {}
        H = 3600
        self.jobs = [
            Job("probe", "Host reachability check", self.job_probe, 24 * H, 48 * H),
            Job("curve", "Treasury yield curve", self.job_curve, 6 * H, 96 * H),
            Job("stress", "Financial stress gauges", self.job_stress, 6 * H, 96 * H),
            Job("debt", "National debt", self.job_debt, 12 * H, 120 * H),
            Job("fx", "Currencies (ECB)", self.job_fx, 6 * H, 96 * H),
            Job("rates", "Central bank rates", self.job_rates, 24 * H, 120 * H),
            Job("commodities", "Commodities", self.job_commodities, 6 * H, 96 * H),
            Job("crypto", "Crypto prices", self.job_crypto, 300, 1800),
            Job("cot", "CFTC positioning", self.job_cot, 12 * H, 9 * 24 * H),
            Job("aaii", "AAII sentiment survey", self.job_aaii, 12 * H, 9 * 24 * H),
            Job("regime", "Regime radar", self.job_regime, H, 6 * H),
            Job("fear_greed", "Fear and greed composite", self.job_fear_greed, H, 6 * H),
            Job("filings", "SEC 8-K filings", self.job_filings, 600, 6 * H, needs="SEC_USER_AGENT"),
            Job("earnings", "Earnings calendar", self.job_earnings, 12 * H, 48 * H, needs="FINNHUB_API_KEY"),
            Job("predictions", "Prediction markets", self.job_predictions, 600, 2 * H),
            Job("world", "World events map", self.job_world, 900, 3 * H),
            Job("breadth", "Market breadth", self.job_breadth, 900, 3 * H),
            Job("energy", "Energy prices", self.job_energy, 6 * H, 96 * H),
            Job("shipping", "Shipping chokepoints", self.job_shipping, 12 * H, 6 * 24 * H),
        ]

    # bookkeeping -------------------------------------------------------------
    def data(self, name: str, default=None):
        return self.store.get(f"intel:{name}", default)

    def _record(self, job: Job, ok: bool, started: float, error: str | None = None, count: int | None = None):
        m = self.meta.setdefault(job.name, {})
        m["ms"] = round((time.time() - started) * 1000)
        if ok:
            m.update(ok=True, at=time.time(), count=count)
            for k in ("error", "fails", "failing_since", "retry_at"):
                m.pop(k, None)
        else:
            error = re.sub(r"(?i)(apikey|api_key|token)=[^&\s'\"]+", r"\1=REDACTED", error or "failed")
            now, fails = time.time(), (m.get("fails") or 0) + 1
            # A failure recorded before these counters existed began at the last good run, as far as anyone knows.
            since = m.get("failing_since") or (m.get("at") if m.get("ok") is False else None) or now
            m.update(ok=False, error=error[:300], error_at=now, fails=fails, failing_since=since,
                     retry_at=now + heal.wait(fails, job.every, error))
            log.warning("intel %s failed: %s", job.name, error)
        self.store.put("intel_meta", self.meta)

    async def run(self, job: Job) -> None:
        started = time.time()
        if job.needs and not os.environ.get(job.needs):
            self.meta.setdefault(job.name, {}).update(ok=None, waiting_for=job.needs, checked=started)
            self.store.put("intel_meta", self.meta)
            return
        try:
            with net.recording() as answers:
                result = await asyncio.wait_for(job.fn(), timeout=180)
            self.store.put(f"intel:{job.name}", result)
            count = len(result) if isinstance(result, list) else None
            self.meta.setdefault(job.name, {}).pop("waiting_for", None)
            self._record(job, True, started, count=count)
        except Exception as e:  # noqa: BLE001
            self._record(job, False, started, f"{type(e).__name__}: {e}")
            self.store.put(f"sample:{job.name}", net.describe(answers))

    def due(self, job: Job, now: float) -> bool:
        m = self.meta.get(job.name, {})
        if job.name == "probe" and m.get("ok") and (self.data("probe") or {}).get("list") != PROBE_SIGNATURE:
            return True  # the list of hosts changed with an update: yesterday's answers describe the old list
        if m.get("ok") is False and m.get("retry_at") is not None:
            return now >= m["retry_at"]
        last = max(m.get("at") or 0, m.get("error_at") or 0, m.get("checked") or 0)
        wait = job.every if m.get("ok") else min(job.every, 900)  # retry failures sooner, at most every 15 minutes
        return now - last >= wait

    async def run_forever(self) -> None:
        for m in self.meta.values():
            if m.get("ok") is False:
                m["retry_at"] = 0  # a restart usually carries the fix, so do not sit out the rest of the wait
        await asyncio.sleep(20)  # let the main quote and news jobs start first
        while True:
            for job in self.jobs:
                if self.due(job, time.time()):
                    try:
                        await self.run(job)
                    except Exception:  # noqa: BLE001 - e.g. the database was locked; the other jobs still run
                        log.exception("intel %s could not be recorded", job.name)
                    await asyncio.sleep(2)  # one at a time, with a breath between: the server is small
            await asyncio.sleep(30)

    async def run_once(self) -> None:
        for job in self.jobs:
            await self.run(job)

    def health(self, db_path: str | None = None) -> dict:
        now, rows = time.time(), []
        for job in self.jobs:
            m = self.meta.get(job.name, {})
            age = now - m["at"] if m.get("at") else None
            if m.get("waiting_for") and not os.environ.get(job.needs or ""):
                state = "needs_key"
            elif age is None:
                state = "failing" if m.get("error") else "pending"
            elif age > job.max_age:
                state = "stale"
            elif m.get("ok") is False:
                state = "failing"  # has older data, but the latest run failed
            else:
                state = "fresh"
            rows.append({"name": job.name, "label": job.label, "state": state, "age": age, "every": job.every,
                         "max_age": job.max_age, "error": m.get("error"), "needs": job.needs if state == "needs_key" else None,
                         "ms": m.get("ms"), "count": m.get("count"), "fails": m.get("fails") or 0,
                         "failing_since": m.get("failing_since"), "retry_at": m.get("retry_at")})
        return {"now": now, "jobs": rows, "probe": self.data("probe", {}), "system": system_stats(db_path)}

    # shared fetch helpers ----------------------------------------------------
    async def fred(self, client, sid: str, days: int = 800, ttl: int = 3 * 3600) -> Obs:
        hit = self._fred.get(sid)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
        start = (dt.date.today() - dt.timedelta(days=days)).isoformat()
        obs = await fred.fetch_series(client, sid, start)
        self._fred[sid] = (time.time(), obs)
        return obs

    async def fred_many(self, client, ids: list[str], days: int = 800) -> dict[str, Obs]:
        out, errors = {}, {}
        for sid in ids:
            try:
                out[sid] = await self.fred(client, sid, days)
            except Exception as e:  # noqa: BLE001
                errors[sid] = str(e)[:120]
        if not out:
            raise RuntimeError(f"FRED: every series failed, e.g. {next(iter(errors.values()), '')}")
        return out

    async def daily(self, client, symbol: str, days: int = 200) -> list[float]:
        """Adjusted daily closes from Tiingo, oldest first; [] without a Tiingo key."""
        token = os.environ.get("TIINGO_API_KEY")
        if not token:
            return []
        # Daily closes change once a day. They are kept in the store as well as in memory, so a restart
        # does not spend a dozen calls of Tiingo's 50 an hour fetching them again.
        hit = self._daily.get(symbol)
        if not hit:
            saved = self.store.get(f"daily:{symbol}")
            hit = (saved["at"], saved["closes"]) if saved else None
        if hit and time.time() - hit[0] < 12 * 3600 and len(hit[1]) >= min(days, 30):
            self._daily[symbol] = hit
            return hit[1]
        start = (dt.date.today() - dt.timedelta(days=days)).isoformat()
        r = await client.get(tiingo.DAILY_URL.format(t=tiingo.to_tiingo(symbol)), params={"startDate": start},
                             headers={"Authorization": f"Token {token}", "Content-Type": "application/json"})
        r.raise_for_status()
        closes = [float(row.get("adjClose") or row["close"]) for row in r.json() if row.get("close") is not None]
        self._daily[symbol] = (time.time(), closes)
        self.store.put(f"daily:{symbol}", {"at": time.time(), "closes": closes})
        return closes

    # jobs --------------------------------------------------------------------
    async def job_probe(self) -> dict:
        rows = []
        async with net.client(timeout=20) as c:
            for entry in PROBE:
                rows.append(await probe_one(c, *entry))
        return {"at": time.time(), "rows": rows, "list": PROBE_SIGNATURE}

    async def job_curve(self) -> dict:
        async with net.client(timeout=90) as c:
            return build_curve(await self.fred_many(c, [sid for _, sid, _ in TENORS]))

    async def job_stress(self) -> dict:
        async with net.client(timeout=90) as c:
            return build_stress(await self.fred_many(c, [s[0] for s in STRESS], days=5 * 366))

    async def job_debt(self) -> dict:
        async with net.client(timeout=60) as c:
            return build_debt(await gauges.fetch_debt(c))

    async def job_fx(self) -> dict:
        async with net.client(timeout=60) as c:
            return build_fx(await gauges.fetch_ecb(c))

    async def job_rates(self) -> dict:
        banks = self.icfg.get("central_banks") or DEFAULT_BANKS
        async with net.client(timeout=90) as c:
            series = await self.fred_many(c, [b["fred"] for b in banks], days=3 * 366)
        rows = []
        for b in banks:
            obs = series.get(b["fred"]) or []
            if not obs:
                continue
            changed = next((d for (d, v), (_, pv) in zip(reversed(obs[1:]), reversed(obs[:-1])) if abs(v - pv) >= 0.05), None)
            year = at_or_before(obs, days_ago(obs[-1][0], 365))
            rows.append({"bank": b["bank"], "label": b.get("label", ""), "rate": obs[-1][1], "date": obs[-1][0],
                         "last_change": changed, "year_ago": year[1] if year else None, "fred": b["fred"]})
        if not rows:
            raise ValueError("no central bank rates")
        return {"rows": rows}

    async def job_commodities(self) -> dict:
        items = self.icfg.get("commodities") or DEFAULT_COMMODITIES
        async with net.client(timeout=90) as c:
            series = await self.fred_many(c, [i["fred"] for i in items if i.get("fred")], days=400)
        rows = []
        for i in items:
            obs = series.get(i["fred"]) or [] if i.get("fred") else []
            if obs:
                vals = [v for _, v in obs]
                rows.append({"label": i["label"], "unit": i.get("unit", ""), "price": vals[-1], "date": obs[-1][0],
                             "chg_1d": roc(vals, 1), "chg_30d": roc(vals, 21), "chg_1y": roc(vals, min(252, len(vals) - 1)),
                             "series": vals[-120:], "source": "FRED", "etf": i.get("etf")})
            elif i.get("etf"):
                rows.append({"label": i["label"], "unit": "", "etf": i["etf"], "source": "ETF"})  # live quote joined at read time
        return {"rows": rows}

    async def job_energy(self) -> dict:
        async with net.client(timeout=90) as c:
            return build_energy(await self.fred_many(c, [e["fred"] for e in ENERGY], days=420))

    async def job_shipping(self) -> dict:
        async with net.client(timeout=60) as c:
            return await supply.fetch_chokepoints(c)

    async def job_crypto(self) -> dict:
        ids = self.icfg.get("coins") or DEFAULT_COINS
        stable = set(self.icfg.get("stablecoins") or DEFAULT_STABLES)
        async with net.client(timeout=30) as c:
            coins = await gauges.fetch_coins(c, list(dict.fromkeys(ids + sorted(stable))))
        if not coins:
            raise ValueError("CoinGecko returned no coins")
        order = {cid: n for n, cid in enumerate(ids)}
        pegs = [{**c_, "deviation": (c_["price"] - 1) * 100,
                 "state": "on peg" if abs(c_["price"] - 1) <= 0.005 else "slight" if abs(c_["price"] - 1) <= 0.01 else "off peg"}
                for c_ in coins if c_["id"] in stable]
        for p in pegs:
            p.pop("spark", None)
        return {"coins": sorted((c_ for c_ in coins if c_["id"] not in stable), key=lambda c_: order.get(c_["id"], 99)),
                "stablecoins": sorted(pegs, key=lambda p: -(p.get("market_cap") or 0))}

    async def job_cot(self) -> dict:
        async with net.client(timeout=90) as c:
            return build_cot(await gauges.fetch_cot(c, list(gauges.COT_CONTRACTS)))

    async def job_aaii(self) -> dict:
        async with net.client(timeout=30) as c:
            rows = await gauges.fetch_aaii(c)
        latest = rows[0]
        return {"latest": latest, "spread": latest["bullish"] - latest["bearish"], "history": rows[:26],
                "averages": {"bullish": 37.5, "neutral": 31.5, "bearish": 31.0}}  # AAII's published long-run averages

    async def _btc(self, client) -> tuple[list[float], list[float]]:
        hist = await gauges.fetch_coin_history(client, "bitcoin", 365)
        return [h[1] for h in hist], [h[2] for h in hist]

    async def job_regime(self) -> dict:
        got: dict = {}

        async def attempt(key: str, coro):
            try:
                got[key] = await coro
            except Exception as e:  # noqa: BLE001
                got.setdefault("errors", {})[key] = f"{type(e).__name__}: {e}"[:140]

        async with net.client(timeout=60) as c:
            await attempt("usdjpy", self.fred(c, "DEXJPUS", 200))
            await attempt("hy", self.fred(c, "BAMLH0A0HYM2", 5 * 366))
            await attempt("qqq", self.daily(c, "QQQ"))
            await attempt("xlp", self.daily(c, "XLP"))
            await attempt("btc", self._btc(c))
            await attempt("hash", gauges.fetch_hashrate(c))
            await attempt("fng", gauges.fetch_crypto_fng(c))
            if not got.get("qqq"):  # no Tiingo key: the Nasdaq-100 index from FRED stands in for QQQ
                await attempt("ndx", self.fred(c, "NASDAQ100", 200))
                got["qqq"] = [v for _, v in got.get("ndx") or []]
        btc, vol = got.get("btc") or ([], [])
        fng = got.get("fng") or []
        self.store.put("intel:crypto_fng", {"value": fng[-1][1], "label": fng[-1][2], "series": [v for _, v, _ in fng]} if fng else None)
        out = build_regime(usdjpy=[v for _, v in got.get("usdjpy") or []], qqq=got.get("qqq") or [], xlp=got.get("xlp") or [],
                           btc=btc, btc_vol=vol, hashrate=[v for _, v in got.get("hash") or []],
                           hy_spread=[v for _, v in got.get("hy") or []], crypto_fng=fng[-1][1] if fng else None)
        if not out["known"]:
            raise RuntimeError(f"no regime inputs: {got.get('errors')}")
        return {**out, "errors": got.get("errors", {})}

    async def job_fear_greed(self) -> dict:
        errors: dict = {}
        async with net.client(timeout=90) as c:
            series = await self.fred_many(c, ["VIXCLS", "SP500", "BAMLH0A0HYM2", "NFCI"], days=800)
            above = total = 0
            for s in self.cfg.get("sectors", {}).get("items", []):
                try:
                    closes = await self.daily(c, s["symbol"], 120)
                except Exception as e:  # noqa: BLE001
                    errors[s["symbol"]] = str(e)[:100]
                    continue
                avg = sma(closes, 50)
                if avg:
                    total += 1
                    above += closes[-1] > avg
            cnn = None
            try:
                cnn = (await gauges.fetch_cnn_fng(c))["score"]
            except Exception as e:  # noqa: BLE001
                errors["cnn"] = f"{type(e).__name__}: {e}"[:100]
        aaii = (self.data("aaii") or {}).get("latest")
        fng = (self.data("crypto_fng") or {}).get("value")
        cot = next((r["percentile"] for r in (self.data("cot") or {}).get("rows", []) if r["code"] == "13874A"), None)
        vals = {k: [v for _, v in o] for k, o in series.items()}
        out = build_fear_greed(vix=vals.get("VIXCLS", []), spx=vals.get("SP500", []), hy=vals.get("BAMLH0A0HYM2", []),
                               nfci=vals.get("NFCI", []), sectors_above=(above, total) if total else None, aaii=aaii,
                               cnn=cnn, crypto_fng=fng, cot_pct=cot)
        hist = dict(self.store.get("intel_hist:fear_greed", []))
        hist[dt.date.today().isoformat()] = out["score"]
        hist = sorted(hist.items())[-400:]
        self.store.put("intel_hist:fear_greed", hist)
        return {**out, "history": hist, "errors": errors}

    async def job_filings(self) -> list[dict]:
        ua = os.environ["SEC_USER_AGENT"]
        async with net.client(timeout=30) as c:
            new = await gauges.fetch_8k(c, ua)
        tickers = {cik: sym for sym, cik in (self.store.get("ticker_ciks") or {}).items()}
        merged = {f["id"]: f for f in (self.data("filings") or [])}
        for f in new:
            merged[f["id"]] = {**f, "symbol": tickers.get(f["cik"])}
        rows = sorted(merged.values(), key=lambda f: f["filed"], reverse=True)[:400]
        return rows

    async def job_earnings(self) -> list[dict]:
        async with net.client(timeout=30) as c:
            return await gauges.fetch_earnings(c, os.environ["FINNHUB_API_KEY"])

    async def job_predictions(self) -> list[dict]:
        """Polymarket and Kalshi together; either one alone is enough for the job to succeed."""
        rows, errors = [], {}
        async with net.client(timeout=30) as c:
            for name, fetch in (("Polymarket", gauges.fetch_events), ("Kalshi", gauges.fetch_kalshi)):
                try:
                    rows += await fetch(c)
                except Exception as e:  # noqa: BLE001
                    errors[name] = f"{type(e).__name__}: {e}"[:160]
        self.store.put("intel:predictions_errors", errors)
        if not rows:
            raise RuntimeError(f"no prediction markets: {errors}")
        return sorted(rows, key=lambda r: -(r["volume_24h"] or 0))[:40]

    async def job_breadth(self) -> dict:
        """Two views of how widely a move is shared: the sector funds now, and every listed stock as of the last close.

        The whole-market numbers are worked out nightly by the research lab (lab/breadth.py) and only read here,
        so this job costs no network calls and almost no memory.
        """
        quotes = self.store.get("quotes", {})
        rows = []
        for s in self.cfg.get("sectors", {}).get("items", []):
            q = quotes.get(s["symbol"])
            if q and not q.get("stale") and q.get("change_pct") is not None:
                rows.append({"symbol": s["symbol"], "name": s.get("label", s["symbol"]), "change_pct": q["change_pct"]})
        rows.sort(key=lambda r: -r["change_pct"])
        sectors = {"up": sum(r["change_pct"] > 0 for r in rows), "down": sum(r["change_pct"] < 0 for r in rows),
                   "total": len(rows), "rows": rows} if rows else None
        market, why = read_lab_breadth(Path(os.environ.get("LAB_BREADTH_FILE", LAB_BREADTH_FILE)))
        if not sectors and not market:
            raise RuntimeError(f"no sector quotes yet, and {why}")
        return {"sectors": sectors, "market": market, "market_missing": why}

    async def job_world(self) -> dict:
        """Each source stands alone: the map shows whatever answered, and names what did not."""
        events, errors, counts = [], {}, {}
        async with net.client(timeout=45) as c:
            for name, fetch, cap in world.SOURCES:
                try:
                    rows = world.trim(await fetch(c), cap)
                    counts[name] = len(rows)
                    events += rows
                except Exception as e:  # noqa: BLE001
                    errors[name] = f"{type(e).__name__}: {e}"[:160]
        if not counts:
            raise RuntimeError(f"no world event source answered: {errors}")
        return {"events": sorted(events, key=lambda r: -r["time"]), "counts": counts, "errors": errors}


# Energy prices on FRED (from the US Energy Information Administration). Daily unless noted.
ENERGY = [
    {"fred": "DCOILBRENTEU", "label": "Brent crude", "unit": "$/barrel"},
    {"fred": "DCOILWTICO", "label": "WTI crude", "unit": "$/barrel"},
    {"fred": "DHHNGSP", "label": "Natural gas (Henry Hub)", "unit": "$/MMBtu"},
    {"fred": "GASREGW", "label": "US gasoline, regular", "unit": "$/gallon, weekly"},
    {"fred": "GASDESW", "label": "US diesel", "unit": "$/gallon, weekly"},
    {"fred": "DJFUELUSGULF", "label": "Jet fuel (Gulf Coast)", "unit": "$/gallon"},
    {"fred": "DPROPANEMBTX", "label": "Propane (Mont Belvieu)", "unit": "$/gallon"},
]


def build_energy(series: dict[str, Obs]) -> dict:
    """Each price with its change over a week, a month and a year (by date, since some series are weekly),
    plus the gap between Brent and WTI, which widens when crude has trouble leaving the US or reaching Europe."""
    rows = []
    for e in ENERGY:
        obs = series.get(e["fred"]) or []
        if len(obs) < 2:
            continue
        date, price = obs[-1]

        def since(days: int) -> float | None:
            hit = at_or_before(obs, days_ago(date, days))
            return round((price / hit[1] - 1) * 100, 2) if hit and hit[1] else None

        rows.append({"id": e["fred"], "label": e["label"], "unit": e["unit"], "price": price, "date": date,
                     "chg_1w": since(7), "chg_1m": since(30), "chg_1y": since(365), "series": [v for _, v in obs[-120:]]})
    if not rows:
        raise ValueError("no energy series had data")
    by = {r["id"]: r for r in rows}
    spread = None
    if "DCOILBRENTEU" in by and "DCOILWTICO" in by:
        wti = dict(series["DCOILWTICO"])
        gaps = [(d, round(v - wti[d], 2)) for d, v in series["DCOILBRENTEU"] if d in wti]
        if gaps:
            month = at_or_before(gaps, days_ago(gaps[-1][0], 30))
            spread = {"latest": gaps[-1][1], "date": gaps[-1][0], "month_ago": month[1] if month else None, "series": [g for _, g in gaps[-120:]]}
    return {"rows": rows, "brent_wti": spread, "as_of": max(r["date"] for r in rows)}


DEFAULT_COINS = ["bitcoin", "ethereum", "solana", "ripple", "binancecoin", "dogecoin", "cardano", "chainlink"]
DEFAULT_STABLES = ["tether", "usd-coin", "dai", "ethena-usde", "first-digital-usd"]
DEFAULT_BANKS = [
    {"bank": "Federal Reserve", "label": "Target range, upper bound", "fred": "DFEDTARU"},
    {"bank": "European Central Bank", "label": "Deposit facility rate", "fred": "ECBDFR"},
    {"bank": "Bank of England", "label": "SONIA overnight rate (tracks Bank Rate)", "fred": "IUDSOIA"},
    {"bank": "Bank of Japan", "label": "Overnight call rate, monthly", "fred": "IRSTCI01JPM156N"},
    {"bank": "Bank of Canada", "label": "Overnight rate, monthly", "fred": "IRSTCI01CAM156N"},
    {"bank": "Swiss National Bank", "label": "Overnight rate, monthly", "fred": "IRSTCI01CHM156N"},
    {"bank": "Reserve Bank of Australia", "label": "Overnight rate, monthly", "fred": "IRSTCI01AUM156N"},
]
DEFAULT_COMMODITIES = [
    {"label": "WTI crude", "fred": "DCOILWTICO", "unit": "$/bbl", "etf": "USO"},
    {"label": "Brent crude", "fred": "DCOILBRENTEU", "unit": "$/bbl"},
    {"label": "Natural gas (Henry Hub)", "fred": "DHHNGSP", "unit": "$/MMBtu", "etf": "UNG"},
    {"label": "Gold", "etf": "GLD"},
    {"label": "Silver", "etf": "SLV"},
    {"label": "Copper", "etf": "CPER"},
    {"label": "Agriculture basket", "etf": "DBA"},
]
DEFAULT_BTC_ETFS = ["IBIT", "FBTC", "GBTC", "ARKB", "BITB"]


def extra_symbols(cfg: dict) -> list[str]:
    """ETF tickers the gauges want in the regular quote refresh."""
    icfg = cfg.get("intel", {})
    etfs = [i["etf"] for i in (icfg.get("commodities") or DEFAULT_COMMODITIES) if i.get("etf")]
    # Strip tiles with no FRED series (futures, Russell 2000, dollar index, gold) ride on the fund that tracks them.
    proxies = [m["proxy"] for m in cfg.get("markets", []) if m.get("proxy") and not m.get("fred")]
    return list(dict.fromkeys(proxies + etfs + (icfg.get("btc_etfs") or DEFAULT_BTC_ETFS)))
