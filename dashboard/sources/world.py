"""World events for the map: earthquakes, natural events, disaster alerts and severe US weather.

Every parser returns the same small row, so the map and its list treat all sources alike:
    {id, layer, title, lat, lon, time (unix seconds), severity 1-3, url, detail, source}
All four sources are public and need no key.
"""
from __future__ import annotations

import calendar
import datetime as dt
import email.utils
import xml.etree.ElementTree as ET

import httpx

PLAIN_UA = {"User-Agent": f"python-httpx/{httpx.__version__}"}
LAYERS = {"quake": "Earthquakes", "fire": "Wildfires", "storm": "Storms", "volcano": "Volcanoes",
          "flood": "Floods", "alert": "Disaster alerts", "weather": "Severe US weather", "military": "Military aircraft"}
ROUTINE = {"military"}   # always there, so never news by itself: left out of signals, risk scores and the event list


def _f(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _iso(v: str | None) -> float | None:
    """ISO 8601 -> unix seconds; None when it cannot be read."""
    if not v:
        return None
    try:
        t = dt.datetime.fromisoformat(v.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)).timestamp()


def _on_earth(lat, lon) -> bool:
    return lat is not None and lon is not None and -90 <= lat <= 90 and -180 <= lon <= 180


# --- USGS earthquakes -----------------------------------------------------------------------
USGS_URL = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/4.5_week.geojson"


def parse_quakes(payload: dict) -> list[dict]:
    out = []
    for f in payload.get("features") or []:
        p, coords = f.get("properties") or {}, (f.get("geometry") or {}).get("coordinates") or []
        mag = _f(p.get("mag"))
        lon, lat = (_f(coords[0]), _f(coords[1])) if len(coords) >= 2 else (None, None)
        if mag is None or not _on_earth(lat, lon) or not p.get("time"):
            continue
        depth = _f(coords[2]) if len(coords) > 2 else None
        out.append({"id": f"quake:{f.get('id')}", "layer": "quake", "title": f"M{mag:.1f} {p.get('place') or 'earthquake'}",
                    "lat": lat, "lon": lon, "time": p["time"] / 1000, "severity": 3 if mag >= 6.5 else 2 if mag >= 5.5 else 1,
                    "url": p.get("url"), "source": "USGS", "mag": mag,
                    "detail": ", ".join(x for x in [f"{depth:.0f} km deep" if depth is not None else "",
                                                    "tsunami message issued" if p.get("tsunami") else ""] if x)})
    return out


async def fetch_quakes(client: httpx.AsyncClient) -> list[dict]:
    r = await client.get(USGS_URL, headers=PLAIN_UA)
    r.raise_for_status()
    return parse_quakes(r.json())


# --- NASA EONET natural events --------------------------------------------------------------
EONET_URL = "https://eonet.gsfc.nasa.gov/api/v3/events"
EONET_LAYER = {"wildfires": "fire", "severeStorms": "storm", "volcanoes": "volcano", "floods": "flood"}


def parse_eonet(payload: dict) -> list[dict]:
    """Open events; each keeps its most recent position (a storm's track ends where the storm is now)."""
    out = []
    for e in payload.get("events") or []:
        layer = next((EONET_LAYER[c.get("id")] for c in e.get("categories") or [] if c.get("id") in EONET_LAYER), None)
        points = [g for g in e.get("geometry") or [] if g.get("type") == "Point" and len(g.get("coordinates") or []) >= 2]
        if not layer or not points or not e.get("title"):
            continue
        last = max(points, key=lambda g: g.get("date") or "")
        lon, lat = _f(last["coordinates"][0]), _f(last["coordinates"][1])
        when = _iso(last.get("date"))
        if not _on_earth(lat, lon) or when is None:
            continue
        size, unit = _f(last.get("magnitudeValue")), last.get("magnitudeUnit") or ""
        severity = 1
        if layer == "storm" and size is not None and unit == "kts":
            severity = 3 if size >= 96 else 2 if size >= 64 else 1  # major hurricane, hurricane, weaker
        elif layer == "fire" and size is not None and unit == "acres":
            severity = 3 if size >= 100_000 else 2 if size >= 10_000 else 1
        elif layer == "volcano":
            severity = 2
        out.append({"id": f"eonet:{e.get('id')}", "layer": layer, "title": e["title"], "lat": lat, "lon": lon, "time": when,
                    "severity": severity, "url": e.get("link") or (e.get("sources") or [{}])[0].get("url"), "source": "NASA EONET",
                    "detail": f"{size:,.0f} {unit}" if size is not None and unit else ""})
    return out


async def fetch_eonet(client: httpx.AsyncClient, days: int = 14) -> list[dict]:
    r = await client.get(EONET_URL, params={"status": "open", "days": days, "limit": 400}, headers=PLAIN_UA)
    r.raise_for_status()
    return parse_eonet(r.json())


# --- GDACS disaster alerts (UN and EU; RSS with coordinates) -----------------------------------
GDACS_URL = "https://www.gdacs.org/xml/rss.xml"
GDACS_KIND = {"EQ": "Earthquake", "TC": "Tropical cyclone", "FL": "Flood", "VO": "Volcano", "DR": "Drought", "WF": "Wildfire"}


def parse_gdacs(text: str) -> list[dict]:
    """Orange and red alerts only; green ones are routine. Tags are matched by local name, so a
    namespace prefix change does not break the reader."""
    out = []
    for item in ET.fromstring(text).iter("item"):
        tags: dict[str, str] = {}
        for node in item.iter():  # coordinates sit one level down, inside <geo:Point>
            if (node.text or "").strip():
                tags.setdefault(node.tag.rsplit("}", 1)[-1].lower(), node.text.strip())
        level = tags.get("alertlevel", "").lower()
        if level not in ("orange", "red") or not tags.get("title"):
            continue
        lat, lon = _f(tags.get("lat")), _f(tags.get("long"))
        if lat is None and tags.get("point"):
            parts = tags["point"].split()
            lat, lon = (_f(parts[0]), _f(parts[1])) if len(parts) == 2 else (None, None)
        if not _on_earth(lat, lon):
            continue
        stamp = email.utils.parsedate_tz(tags.get("fromdate") or tags.get("pubdate") or "")
        when = calendar.timegm(stamp[:9]) - (stamp[9] or 0) if stamp else None
        if when is None:
            continue
        kind = GDACS_KIND.get(tags.get("eventtype", "").upper(), "Disaster")
        out.append({"id": f"gdacs:{tags.get('eventtype', '')}{tags.get('eventid') or tags.get('guid') or tags['title']}",
                    "layer": "alert", "title": tags["title"], "lat": lat, "lon": lon, "time": float(when),
                    "severity": 3 if level == "red" else 2, "url": tags.get("link"), "source": "GDACS",
                    "detail": ", ".join(x for x in [f"{level.capitalize()} alert", kind, tags.get("country", "")] if x)})
    return out


async def fetch_gdacs(client: httpx.AsyncClient) -> list[dict]:
    r = await client.get(GDACS_URL, headers=PLAIN_UA)
    r.raise_for_status()
    return parse_gdacs(r.text)


# --- US National Weather Service alerts -----------------------------------------------------
NWS_URL = "https://api.weather.gov/alerts/active"


def _center(geometry: dict | None) -> tuple[float, float] | None:
    """Middle of a polygon's bounding box as (lat, lon); enough to place a marker."""
    if not geometry:
        return None
    rings = geometry.get("coordinates") or []
    if geometry.get("type") == "MultiPolygon":
        rings = [ring for poly in rings for ring in poly]
    pts = [p for ring in rings for p in ring if isinstance(p, list) and len(p) >= 2] if geometry.get("type") != "Point" else [rings]
    if not pts:
        return None
    lons, lats = [p[0] for p in pts], [p[1] for p in pts]
    return (min(lats) + max(lats)) / 2, (min(lons) + max(lons)) / 2


def parse_nws(payload: dict) -> list[dict]:
    """Alerts that carry their own outline. Many are issued by county code with no outline; those
    cannot be placed without a county map and are left out."""
    out = []
    for f in payload.get("features") or []:
        p, at = f.get("properties") or {}, _center(f.get("geometry"))
        when = _iso(p.get("sent") or p.get("effective"))
        if not at or not _on_earth(*at) or when is None or not p.get("event"):
            continue
        out.append({"id": f"nws:{p.get('id') or f.get('id')}", "layer": "weather", "title": p["event"], "lat": at[0], "lon": at[1],
                    "time": when, "severity": 3 if p.get("severity") == "Extreme" else 2,
                    "url": (f"https://alerts.weather.gov/search?id={p['id']}" if p.get("id") else None), "source": "NWS",
                    "detail": (p.get("areaDesc") or "")[:140], "expires": _iso(p.get("expires"))})
    return out


async def fetch_nws(client: httpx.AsyncClient) -> list[dict]:
    r = await client.get(NWS_URL, params={"status": "actual", "severity": "Extreme,Severe", "urgency": "Immediate"},
                         headers={"User-Agent": "blackumber dashboard", "Accept": "application/geo+json"})
    r.raise_for_status()
    return parse_nws(r.json())


def _sources():
    from . import supply   # here, not at the top: supply is optional reading for the other sources
    return [("USGS", fetch_quakes, 150), ("NASA EONET", fetch_eonet, 200), ("GDACS", fetch_gdacs, 60), ("NWS", fetch_nws, 80),
            ("adsb.lol", supply.fetch_military, 250)]


SOURCES = _sources()


def trim(rows: list[dict], cap: int) -> list[dict]:
    """The most severe, then the newest, up to `cap`: the server is small and so is the map."""
    return sorted(rows, key=lambda r: (-r["severity"], -r["time"]))[:cap]
