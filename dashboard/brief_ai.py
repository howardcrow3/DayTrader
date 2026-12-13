"""The written brief: a short paragraph by Claude on top of the brief's own sentences.

The sentences in brief.py are assembled by rule and are always there. When an Anthropic credential
is present, this adds a few sentences that tie them together, plus up to three things to watch. The
model is given only what is already on the page and is told to use nothing else; if it is unavailable
or fails, the page simply shows the rule-built brief.

It is written at most once every few hours (`[brief] every_hours`), and not at all when nothing on the
page has changed since the last one.
"""
from __future__ import annotations

import hashlib
import json
import logging
import time

from .stories import Summarizer

log = logging.getLogger(__name__)

SCHEMA = {
    "type": "object",
    "properties": {
        "take": {"type": "string", "description": "3 or 4 plain sentences on where markets stand and what is driving them"},
        "watch": {"type": "array", "items": {"type": "string"}, "description": "Up to 3 short items to watch next, each one sentence"},
    },
    "required": ["take", "watch"],
    "additionalProperties": False,
}

SYSTEM = (
    "You write the opening paragraph of a trader's daily dashboard. You are given the facts already shown on the page: "
    "market moves, mood gauges, rates, today's calendar, the strongest signals and the top stories. "
    "Tie them together in 3 or 4 plain sentences: what is happening and what seems to be driving it. "
    "Use only the facts given; never add a number, a cause or an event that is not in them, and say so when the facts do not explain a move. "
    "Then list up to 3 things to watch next, drawn from the calendar, signals and stories given. "
    "No advice to buy or sell, no hype, no hedging filler."
)


def facts(brief: dict, signals: list[dict], stories: list[dict], risk: list[dict]) -> dict:
    """Everything the model may use, and nothing else."""
    return {
        "date": f"{brief.get('weekday')}, {brief.get('date')}",
        "lines": {l["label"]: l["text"] for l in brief.get("lines", [])},
        "signals": [{"title": s["title"], "detail": (s.get("detail") or "")[:200]} for s in signals[:8]],
        "stories": [{"title": s["title"], "kind": s.get("kind"), "sources": len(s.get("outlets", [])), "tickers": s.get("tickers", [])[:3],
                     "summary": (s.get("summary") or "")[:240]} for s in stories[:8]],
        "countries_under_strain": [{"name": r["name"], "level": r["level"], "why": r["drivers"][:3]} for r in risk[:4] if r["score"] >= 50],
    }


def fingerprint(f: dict) -> str:
    """Changes when the page's substance changes. Small moves in a number do not count: the text of the
    lines is left out, the date, the signals and the stories are in."""
    core = {"date": f["date"], "signals": sorted(s["title"].split(":")[0] for s in f["signals"][:5]), "stories": [s["title"] for s in f["stories"][:4]]}
    return hashlib.sha1(json.dumps(core, sort_keys=True).encode()).hexdigest()[:12]


def due(saved: dict | None, f: dict, now: float, every_hours: float = 4) -> bool:
    if not saved:
        return True
    if saved.get("date") != f["date"]:
        return True
    return now - saved.get("at", 0) >= every_hours * 3600 and saved.get("key") != fingerprint(f)


def current(saved: dict | None, brief: dict, now: float, max_age_hours: float = 18) -> dict | None:
    """What the page may show: today's paragraph, unless it has gone stale."""
    if not saved or not saved.get("take"):
        return None
    if saved.get("date") != f"{brief.get('weekday')}, {brief.get('date')}" or now - saved.get("at", 0) > max_age_hours * 3600:
        return None
    return {"take": saved["take"], "watch": saved.get("watch", []), "at": saved["at"], "model": saved.get("model")}


class Writer(Summarizer):
    async def write(self, f: dict) -> dict | None:
        if not self.available():
            return None
        import anthropic

        try:
            resp = await self._client.messages.create(
                model=self.model, max_tokens=1200, system=SYSTEM,
                output_config={"format": {"type": "json_schema", "schema": SCHEMA}},
                messages=[{"role": "user", "content": "Facts on the page right now:\n" + json.dumps(f, indent=1, ensure_ascii=False)}])
        except (TypeError, anthropic.AuthenticationError, anthropic.PermissionDeniedError) as e:
            log.info("Written brief off (no usable Anthropic credential): %s", str(e)[:120])
            self._client = False
            return None
        if resp.stop_reason != "end_turn":
            log.info("written brief stopped: %s", resp.stop_reason)
            return None
        data = json.loads(next((b.text for b in resp.content if b.type == "text"), ""))
        take = " ".join(str(data.get("take") or "").split())
        if not take:
            return None
        return {"take": take[:1200], "watch": [" ".join(str(w).split())[:240] for w in (data.get("watch") or []) if str(w).strip()][:3]}


async def refresh(store, writer: Writer, f: dict, now: float | None = None, every_hours: float = 4) -> dict | None:
    """Write a new paragraph when one is due. Returns what is stored afterwards."""
    now = now or time.time()
    saved = store.get("brief_ai")
    if not due(saved, f, now, every_hours):
        return saved
    if not f["lines"]:
        return saved                   # nothing on the page yet to write about
    made = await writer.write(f)
    if not made:
        return saved
    saved = {**made, "at": now, "date": f["date"], "key": fingerprint(f), "model": writer.model}
    store.put("brief_ai", saved)
    return saved
