"""Country risk: which countries are under strain right now, and why.

A score from 0 to 100 for every country the headlines or the event feeds mention, built only from
what the dashboard already holds:

- headlines from the last day that name the country, weighted by what they are about (a headline on
  fighting counts for more than one on a trade deal), and by how far above its usual volume the
  country is running;
- natural events on the map that name the country or sit close to it, weighted by severity;
- prediction markets that name the country.

The score is a way to rank, not a forecast. Every row lists what drove it.
"""
from __future__ import annotations

import math
import time

from . import geo, newsintel
from .sources.world import ROUTINE

KIND_WEIGHT = {"Conflict": 3.0, "Disaster": 2.0, "Policy": 1.5, "Legal": 1.0, "Energy": 1.0}
DEFAULT_WEIGHT = 0.5
EVENT_WEIGHT = {1: 1.0, 2: 3.0, 3: 6.0}
NEAR_KM = 450
LEVELS = [(75, "High"), (50, "Elevated"), (25, "Watch"), (0, "Calm")]
_NAME = {cid: name for cid, name, _, _ in geo.COUNTRIES}
_AT = {cid: at for cid, _, at, _ in geo.COUNTRIES}


def _km(a: tuple[float, float], b: tuple[float, float]) -> float:
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(h))


def _where(event: dict) -> list[str]:
    """Countries an event belongs to: the ones its title names, else the one whose centre is close by."""
    named = geo.countries_in(event.get("title") or "")
    if named:
        return named
    if event.get("lat") is None or event.get("lon") is None:
        return []
    cid, far = min(((c, _km((event["lat"], event["lon"]), at)) for c, at in _AT.items()), key=lambda x: x[1])
    return [cid] if far <= NEAR_KM else []


def level(score: int) -> str:
    return next(label for floor, label in LEVELS if score >= floor)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def build(news: list[dict], events: list[dict], predictions: list[dict], now: float | None = None, hours: int = 24, top: int = 20,
          surges: bool = True) -> list[dict]:
    now = now or time.time()
    cut = now - hours * 3600
    rows: dict[str, dict] = {}

    def row(cid: str) -> dict:
        return rows.setdefault(cid, {"raw": 0.0, "kinds": {}, "headlines": [], "events": [], "markets": 0, "count": 0})

    heat = {c["id"]: c for c in geo.news_heat(news, now, hours, top=500)}
    for item in sorted(news, key=lambda i: -i["published"]):
        if not cut <= item["published"] <= now + 3600:
            continue
        title = item.get("title") or ""
        kind = newsintel.classify(title)
        for cid in geo.countries_in(title):
            r = row(cid)
            r["count"] += 1
            r["raw"] += KIND_WEIGHT.get(kind, DEFAULT_WEIGHT)
            if kind in KIND_WEIGHT:
                r["kinds"][kind] = r["kinds"].get(kind, 0) + 1
                if len(r["headlines"]) < 3:
                    r["headlines"].append({"title": title, "link": item.get("link"), "source": item.get("source"), "published": item["published"], "kind": kind})
    for cid, r in rows.items():
        ratio = (heat.get(cid) or {}).get("ratio")
        if surges and ratio and ratio >= 2 and r["count"] >= 4:   # surges off while new feeds settle in
            r["raw"] *= min(1.5, 1 + (ratio - 2) / 8)     # running well above its usual volume
            r["surge"] = ratio
    for e in events:
        if e.get("layer") in ROUTINE or (e.get("expires") or now + 1) <= now or now - e.get("time", now) > 7 * 86400:
            continue
        for cid in _where(e):
            r = row(cid)
            r["raw"] += EVENT_WEIGHT.get(e.get("severity"), 1.0)
            if e.get("severity", 1) >= 2 and len(r["events"]) < 3:
                r["events"].append(e["title"])
    for p in predictions:
        for cid in geo.countries_in(p.get("title") or ""):
            r = row(cid)
            r["markets"] += 1
            r["raw"] += 1.0
    out = []
    for cid, r in rows.items():
        score = round(100 * (1 - math.exp(-r["raw"] / 14)))
        if score < 5:
            continue
        drivers = [_plural(n, f"{kind.lower()} headline") for kind, n in sorted(r["kinds"].items(), key=lambda kv: -kv[1])]
        if r.get("surge"):
            drivers.append(f"{r['surge']:g} times its usual news volume")
        drivers += r["events"]
        if r["markets"]:
            drivers.append(_plural(r["markets"], "prediction market"))
        if not drivers and r["count"]:
            drivers.append(_plural(r["count"], "headline"))
        out.append({"id": cid, "name": _NAME[cid], "lat": _AT[cid][0], "lon": _AT[cid][1], "score": score, "level": level(score),
                    "drivers": drivers[:5], "headlines": r["headlines"], "count": r["count"]})
    out.sort(key=lambda r: (-r["score"], r["name"]))
    return out[:top]
