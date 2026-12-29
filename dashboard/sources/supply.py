"""Energy and shipping: sources that need no key.

- Shipping chokepoints from IMF PortWatch (a public ArcGIS table): how many ships passed through
  Suez, Hormuz, Panama and the other narrow places each day. A falling count is the first sign of a
  disruption, days before it shows in prices.
- Military aircraft in the air from adsb.lol, a volunteer network of receivers. Positions only, as a
  layer on the map.

Energy prices come from FRED through the same reader the other gauges use; the list is in intel.py.
"""
from __future__ import annotations

import datetime as dt
import time

import httpx

PORTWATCH_URL = "https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/Daily_Chokepoints_Data/FeatureServer/0/query"
CACHE_SLACK = 2 * 3600     # both the table's description and its answers may be an hour old (cacheMaxAge 3600)
PORTWATCH_FIELDS = "portid,portname,date,n_total,n_tanker,n_container,n_dry_bulk"
ADSB_MIL_URL = "https://api.adsb.lol/v2/mil"
# The ones that move markets come first; the rest follow by traffic.
KEY_PLACES = ["Suez Canal", "Strait of Hormuz", "Bab el-Mandeb Strait", "Panama Canal", "Malacca Strait", "Bosporus Strait",
              "Taiwan Strait", "Cape of Good Hope", "Gibraltar Strait"]


def _day(value) -> str | None:
    """ArcGIS dates arrive as milliseconds since 1970; some mirrors send ISO text."""
    try:
        if isinstance(value, (int, float)):
            return dt.datetime.fromtimestamp(value / 1000, dt.timezone.utc).date().isoformat()
        return dt.date.fromisoformat(str(value)[:10]).isoformat()
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def parse_chokepoints(payload: dict) -> dict:
    """One row per chokepoint: the latest week against the four weeks before it."""
    if payload.get("error"):
        # Whole text, because a "too many requests" ends with how long to wait, and heal.wait reads that.
        e = payload["error"]
        text = " ".join(str(t) for t in [e.get("message"), *(e.get("details") or [])] if t)
        raise ValueError(f"PortWatch refused the query ({e.get('code')}): {text[:240]}")
    days: dict[str, dict[str, dict]] = {}
    for f in payload.get("features") or []:
        a = f.get("attributes") or {}
        name, day = (a.get("portname") or "").strip(), _day(a.get("date"))
        if not name or not day or a.get("n_total") is None:
            continue
        days.setdefault(name, {})[day] = a
    rows = []
    for name, by_day in days.items():
        dates = sorted(by_day)
        totals = [float(by_day[d]["n_total"]) for d in dates]
        if len(totals) < 14:
            continue
        week, before = totals[-7:], totals[-35:-7]
        now_avg, base = _mean(week), _mean(before)
        change = (now_avg / base - 1) * 100 if base else None
        last = by_day[dates[-1]]
        state = None if change is None else "disrupted" if change <= -30 else "slow" if change <= -15 else "busy" if change >= 25 else "normal"
        rows.append({"name": name, "as_of": dates[-1], "ships_7d": round(now_avg, 1), "usual": round(base, 1) if base else None,
                     "change_pct": round(change, 1) if change is not None else None, "state": state,
                     "tankers_7d": round(_mean([float(by_day[d].get("n_tanker") or 0) for d in dates[-7:]]), 1),
                     "containers_7d": round(_mean([float(by_day[d].get("n_container") or 0) for d in dates[-7:]]), 1),
                     "latest": int(last["n_total"]), "series": [int(t) for t in totals[-35:]]})
    if not rows:
        raise ValueError("PortWatch returned no usable chokepoint rows")
    order = {n: i for i, n in enumerate(KEY_PLACES)}
    rows.sort(key=lambda r: (order.get(r["name"], len(order)), -r["ships_7d"]))
    return {"as_of": max(r["as_of"] for r in rows), "rows": rows}


async def unchanged_since(client: httpx.AsyncClient, at: float | None) -> bool:
    """Whether PortWatch's table was last edited before `at`, our last good run. Its description comes from Esri's
    cache, so it answers even when the shared query quota is used up. False when it does not say."""
    if not at:
        return False
    try:
        r = await client.get(PORTWATCH_URL.removesuffix("/query"), params={"f": "json"})
        edited = r.raise_for_status().json()["editingInfo"]["dataLastEditDate"] / 1000
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return False
    return edited + CACHE_SLACK < at


async def fetch_chokepoints(client: httpx.AsyncClient) -> dict:
    # Newest first with no date filter: whatever the server's page size is, the rows that come back are the latest ones.
    r = await client.get(PORTWATCH_URL, params={"where": "1=1", "outFields": PORTWATCH_FIELDS, "orderByFields": "date DESC",
                                                "resultRecordCount": 2000, "returnGeometry": "false", "f": "json",
                                                "cacheHint": "true"})     # Esri's advice for a query that never varies
    r.raise_for_status()
    return parse_chokepoints(r.json())


def parse_military(payload: dict, now: float | None = None) -> list[dict]:
    """Aircraft in the air with a position, in the map's common row shape."""
    now = now or time.time()
    out = []
    for a in payload.get("ac") or []:
        lat, lon, alt = a.get("lat"), a.get("lon"), a.get("alt_baro")
        if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)) or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        if alt == "ground" or not isinstance(alt, (int, float)) or (a.get("seen_pos") or 0) > 300:
            continue                    # parked, or a position too old to draw
        call = (a.get("flight") or "").strip() or a.get("r") or a.get("hex") or "aircraft"
        kind = a.get("t") or "type unknown"
        speed = a.get("gs")
        out.append({"id": f"mil:{a.get('hex') or call}", "layer": "military", "title": f"{call} ({kind})", "lat": lat, "lon": lon, "time": now,
                    "severity": 1, "url": f"https://globe.adsb.lol/?icao={a['hex']}" if a.get("hex") else None, "source": "adsb.lol",
                    "detail": f"{int(alt):,} ft" + (f", {int(speed)} kt" if isinstance(speed, (int, float)) else ""), "expires": now + 3600})
    return out


async def fetch_military(client: httpx.AsyncClient) -> list[dict]:
    r = await client.get(ADSB_MIL_URL)
    r.raise_for_status()
    return parse_military(r.json())
