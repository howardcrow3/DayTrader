"""Upcoming economic events: FOMC meetings from config plus iCalendar release schedules."""
from __future__ import annotations

import datetime as dt
import re

import httpx


def unfold(text: str) -> list[str]:
    """RFC 5545 line unfolding."""
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        if raw.startswith((" ", "\t")) and lines:
            lines[-1] += raw[1:]
        else:
            lines.append(raw)
    return lines


def _unescape(v: str) -> str:
    return v.replace("\\,", ",").replace("\\;", ";").replace("\\n", " ").replace("\\\\", "\\").strip()


def parse_dt(value: str, params: str) -> tuple[str, str | None]:
    """Returns (YYYY-MM-DD, HH:MM or None). Times are reported as given (BLS uses US Eastern)."""
    m = re.match(r"(\d{4})(\d{2})(\d{2})(?:T(\d{2})(\d{2}))?", value)
    if not m:
        raise ValueError(value)
    y, mo, d, hh, mm = m.groups()
    date = f"{y}-{mo}-{d}"
    if hh is None:
        return date, None
    if value.endswith("Z"):
        # convert UTC to US Eastern (approximate DST rule: second Sun Mar to first Sun Nov)
        t = dt.datetime(int(y), int(mo), int(d), int(hh), int(mm), tzinfo=dt.timezone.utc)
        t = t.astimezone(_eastern(t))
        return t.strftime("%Y-%m-%d"), t.strftime("%H:%M")
    return date, f"{hh}:{mm}"


def _eastern(t: dt.datetime) -> dt.timezone:
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("America/New_York")  # type: ignore[return-value]
    except Exception:  # noqa: BLE001
        return dt.timezone(dt.timedelta(hours=-5))


def parse_ics(text: str, source: str, keywords: list[str] | None = None) -> list[dict]:
    events, cur = [], None
    for line in unfold(text):
        if line == "BEGIN:VEVENT":
            cur = {}
        elif line == "END:VEVENT":
            if cur and cur.get("date") and cur.get("title"):
                if not keywords or any(k.lower() in cur["title"].lower() for k in keywords):
                    events.append({"source": source, "kind": "release", **cur})
            cur = None
        elif cur is not None and ":" in line:
            name, value = line.split(":", 1)
            key, _, params = name.partition(";")
            if key == "SUMMARY":
                cur["title"] = _unescape(value)
            elif key == "DTSTART":
                try:
                    cur["date"], cur["time"] = parse_dt(value, params)
                except ValueError:
                    pass
            elif key == "URL":
                cur["link"] = value.strip()
    return events


def fomc_events(meetings: list[dict]) -> list[dict]:
    out = []
    for m in meetings:
        out.append({
            "source": "Federal Reserve",
            "kind": "fomc",
            "title": "FOMC rate decision" + (" + projections" if m.get("sep") else ""),
            "date": m["end"],
            "time": "14:00",
            "detail": f"Meeting {m['start']} to {m['end']}; press conference 14:30 ET",
            "link": "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm",
        })
    return out


def upcoming(events: list[dict], today: dt.date, days: int = 45, past_days: int = 3) -> list[dict]:
    lo, hi = today - dt.timedelta(days=past_days), today + dt.timedelta(days=days)
    keep = [e for e in events if lo <= dt.date.fromisoformat(e["date"]) <= hi]
    seen, out = set(), []
    for e in sorted(keep, key=lambda e: (e["date"], e.get("time") or "99:99", e["title"])):
        k = (e["date"], e["title"])
        if k not in seen:
            seen.add(k)
            out.append(e)
    return out


async def fetch_ics(client: httpx.AsyncClient, feed: dict, keywords: list[str]) -> list[dict]:
    resp = await client.get(feed["url"])
    resp.raise_for_status()
    return parse_ics(resp.text, feed["name"], keywords)
