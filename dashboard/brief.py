"""The brief: a few plain sentences on where things stand, put together from what the panels already hold.

No model writes this and nothing is fetched. Every sentence is filled in from stored numbers, so it
is the same on every load until the numbers change, and a line whose data is missing is left out.
"""
from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")
INDEXES = ("^GSPC", "^IXIC", "^DJI", "^RUT")


def _pct(v: float) -> str:
    return f"{v:+.1f}%".replace("-", "−")


def markets_line(tiles: list[dict], sectors: list[dict]) -> str | None:
    """tiles: [{label, symbol, quote}] as /api/overview serves them; sectors the same with sector labels."""
    by = {t["symbol"]: t for t in tiles}
    parts, eod = [], []
    for sym in INDEXES:
        q = (by.get(sym) or {}).get("quote")
        if q and q.get("change_pct") is not None and not q.get("stale"):
            via = f" (via {q['proxy']})" if q.get("proxy") else ""
            parts.append(f"{by[sym]['label']} {_pct(q['change_pct'])}{via}")
            eod.append(q.get("source") == "fred")
    moves = sorted(((s["quote"]["change_pct"], s["label"]) for s in sectors
                    if s.get("quote") and s["quote"].get("change_pct") is not None and not s["quote"].get("stale")), reverse=True)
    text = ""
    if parts:
        text = ", ".join(parts) + (" at the last close." if eod and all(eod) else ".")
    if len(moves) >= 3:
        up = sum(m[0] > 0 for m in moves)
        text += f" {up} of {len(moves)} sectors higher; {moves[0][1]} strongest ({_pct(moves[0][0])}), {moves[-1][1]} weakest ({_pct(moves[-1][0])})."
    return text.strip() or None


def mood_line(fg: dict | None, regime: dict | None, breadth: dict | None) -> str | None:
    parts = []
    if fg and fg.get("score") is not None:
        parts.append(f"Fear and greed is at {fg['score']} ({(fg.get('label') or '').lower()}).")
    if regime and regime.get("verdict"):
        parts.append(f"Regime reads {regime['verdict'].lower()}, with {regime['bullish']} of {regime['known']} checks positive.")
    m = (breadth or {}).get("market")
    if m and m["latest"].get("above50") is not None:
        parts.append(f"{m['latest']['above50']:.0f}% of stocks closed above their 50-day average.")
    return " ".join(parts) or None


def rates_line(curve: dict | None) -> str | None:
    if not curve:
        return None
    now = {p["tenor"]: p.get("now") for p in curve.get("points", [])}
    parts = [f"{name} Treasury {now[t]:.2f}%" for t, name in (("2Y", "2-year"), ("10Y", "10-year"), ("30Y", "30-year")) if now.get(t) is not None]
    sp = curve.get("spread_10y_2y") or {}
    text = ", ".join(parts) + "." if parts else ""
    if sp.get("latest") is not None:
        text += f" The 10-year sits {abs(sp['latest']):.2f} points {'below' if sp['latest'] < 0 else 'above'} the 2-year" + (", an inverted curve." if sp["latest"] < 0 else ".")
    return text.strip() or None


def _clock(t: str | None) -> str:
    if not t:
        return ""
    try:
        h, m = (int(x) for x in t.split(":")[:2])
    except ValueError:
        return ""
    return f"{h % 12 or 12}:{m:02d} {'AM' if h < 12 else 'PM'} "


def today_line(calendar: list[dict], earnings: list[dict], watch: set[str], today: dt.date) -> str | None:
    iso = today.isoformat()
    due = [e for e in calendar if e.get("date") == iso]
    names = [e["symbol"] for e in sorted(earnings, key=lambda e: (e["symbol"] not in watch, e["symbol"])) if e.get("date") == iso]
    parts = []
    if due:
        parts.append("On the calendar: " + "; ".join(f"{_clock(e.get('time'))}{e['title']}" for e in due[:4]) + (f"; and {len(due) - 4} more." if len(due) > 4 else "."))
    if names:
        parts.append(f"Reporting earnings: {', '.join(names[:8])}" + (f" and {len(names) - 8} more." if len(names) > 8 else "."))
    if not parts:
        nxt = next((e for e in sorted(calendar, key=lambda e: (e.get("date", ""), e.get("time") or "99:99")) if e.get("date", "") > iso), None)
        if not nxt:
            return None
        day = dt.date.fromisoformat(nxt["date"])
        parts.append(f"Nothing scheduled today. Next up: {nxt['title']} on {day.strftime('%A, %B')} {day.day}.")
    return " ".join(parts)


def stories_line(stories: list[dict], now: float) -> list[dict]:
    fresh = [s for s in stories if now - s.get("last", 0) <= 86400]
    fresh.sort(key=lambda s: (-len(s.get("outlets", [])), -s.get("score", 0)))
    return [{"id": s["id"], "title": s["title"], "outlets": len(s.get("outlets", []))} for s in fresh[:3]]


def build(tiles: list[dict], sectors: list[dict], intel_data, calendar: list[dict], stories: list[dict],
          signal_rows: list[dict], watch: set[str], now: float) -> dict:
    today = dt.datetime.fromtimestamp(now, ET).date()
    lines = [("Markets", markets_line(tiles, sectors)),
             ("Mood", mood_line(intel_data("fear_greed"), intel_data("regime"), intel_data("breadth"))),
             ("Rates", rates_line(intel_data("curve"))),
             ("Today", today_line(calendar, intel_data("earnings") or [], watch, today))]
    # A stock, a gauge or the news leads; a prediction market leads only when nothing else is going on.
    top = next((s for s in signal_rows if s["kind"] != "odds"), signal_rows[0] if signal_rows else None)
    return {"date": today.isoformat(), "weekday": today.strftime("%A"),
            "headline": top["title"] if top else None, "headline_kind": top["kind"] if top else None,
            "lines": [{"label": k, "text": v} for k, v in lines if v],
            "stories": stories_line(stories, now), "signals": len(signal_rows), "at": now}
