"""Monitors and alerts: things the person asked to be told about, checked against what is stored.

A monitor is one rule. Four kinds:

- price:   a stock or index crosses above or below a level. Fires when the condition becomes true,
           then waits until it has been false before it can fire again.
- move:    a stock moves at least N percent in a day. Fires once a day.
- keyword: a story appears whose headlines contain a word or phrase. Fires once per story.
- signal:  a signal of at least a given strength appears (optionally of one kind). Fires once per
           signal per day.

Nothing here fetches anything. `evaluate` reads quotes, stories and signals that other parts of the
dashboard already stored, and appends alerts to the store. The page shows them and can raise a browser
notification while it is open.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import re
import time

KINDS = ("price", "move", "keyword", "signal")
SIGNAL_KINDS = ("converge", "topic", "gauge", "odds", "world", "lead", "supply")
MAX_MONITORS = 40
MAX_ALERTS = 200
PER_RUN = 5                    # one monitor cannot flood the list in a single pass
LOOKBACK = 6 * 3600            # a new keyword monitor also reports stories from the last few hours
SYMBOL = re.compile(r"^[A-Z^][A-Z0-9.=^-]{0,9}$")


def _number(value, name: str, low: float, high: float) -> float:
    try:
        n = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number") from None
    if not low <= n <= high:
        raise ValueError(f"{name} must be between {low:g} and {high:g}")
    return n


def _symbol(value) -> str:
    sym = str(value or "").strip().upper()
    if not SYMBOL.match(sym):
        raise ValueError("that does not look like a ticker")
    return sym


def validate(raw: dict, now: float | None = None) -> dict:
    """Turn what the page sent into a monitor, or raise ValueError with a sentence the page can show."""
    kind = raw.get("kind")
    if kind not in KINDS:
        raise ValueError("unknown kind of monitor")
    m: dict = {"kind": kind, "created": now or time.time()}
    if kind == "price":
        m["symbol"] = _symbol(raw.get("symbol"))
        if raw.get("op") not in ("above", "below"):
            raise ValueError("choose above or below")
        m["op"] = raw["op"]
        m["value"] = _number(raw.get("value"), "The level", 0.0001, 10_000_000)
        m["label"] = f"{m['symbol']} {m['op']} {m['value']:g}"
    elif kind == "move":
        m["symbol"] = _symbol(raw.get("symbol"))
        m["value"] = _number(raw.get("value"), "The move", 0.1, 100)
        m["label"] = f"{m['symbol']} moves {m['value']:g}% in a day"
    elif kind == "keyword":
        words = [w.strip().lower() for w in re.split(r"[,\n]", str(raw.get("words") or "")) if w.strip()]
        words = list(dict.fromkeys(w for w in words if 2 <= len(w) <= 60))[:8]
        if not words:
            raise ValueError("give at least one word or phrase, two characters or longer")
        m["words"] = words
        m["label"] = "News about " + ", ".join(words)
    else:
        m["value"] = _number(raw.get("value", 70), "The strength", 1, 100)
        only = raw.get("only") or None
        if only is not None and only not in SIGNAL_KINDS:
            raise ValueError("unknown kind of signal")
        m["only"] = only
        m["label"] = f"Signals of strength {m['value']:g} or more" + (f" ({only})" if only else "")
    m["id"] = hashlib.sha1(repr(sorted((k, str(v)) for k, v in m.items() if k != "created")).encode()).hexdigest()[:12]
    return m


def add(store, raw: dict, now: float | None = None) -> dict:
    m = validate(raw, now)
    rows = store.get("monitors", [])
    if any(r["id"] == m["id"] for r in rows):
        raise ValueError("that monitor already exists")
    if len(rows) >= MAX_MONITORS:
        raise ValueError(f"there is room for {MAX_MONITORS} monitors; remove one first")
    store.put("monitors", rows + [m])
    return m


def remove(store, monitor_id: str) -> bool:
    rows = store.get("monitors", [])
    kept = [r for r in rows if r["id"] != monitor_id]
    if len(kept) == len(rows):
        return False
    store.put("monitors", kept)
    state = store.get("monitor_state", {})
    if state.pop(monitor_id, None) is not None:
        store.put("monitor_state", state)
    return True


def symbols(store) -> list[str]:
    """Stocks the monitors need quoted, so the quote refresh can include them."""
    return list(dict.fromkeys(m["symbol"] for m in store.get("monitors", []) if m.get("symbol")))


def _matches(words: list[str], text: str) -> str | None:
    low = text.lower()
    for w in words:
        if re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", low):
            return w
    return None


def _check(m: dict, st: dict, quotes: dict, stories: list[dict], signals: list[dict], now: float, day: str) -> list[dict]:
    """Alerts this monitor raises now. `st` is the monitor's own memory and is updated in place."""
    out: list[dict] = []
    kind = m["kind"]
    if kind in ("price", "move"):
        q = quotes.get(m["symbol"]) or {}
        if q.get("price") is None or q.get("stale"):
            return out
        if kind == "price":
            on = q["price"] > m["value"] if m["op"] == "above" else q["price"] < m["value"]
            if on and not st.get("on"):
                out.append({"key": f"{now:.0f}", "title": f"{m['symbol']} is {m['op']} {m['value']:g}",
                            "detail": f"Last price {q['price']:,.2f}.", "symbol": m["symbol"]})
            st["on"] = on
        else:
            chg = q.get("change_pct")
            if chg is not None and abs(chg) >= m["value"] and st.get("day") != day:
                st["day"] = day
                out.append({"key": day, "title": f"{m['symbol']} is {chg:+.1f}% today",
                            "detail": f"Past your {m['value']:g}% mark. Last price {q['price']:,.2f}.", "symbol": m["symbol"]})
    elif kind == "keyword":
        seen = st.setdefault("seen", [])
        for card in stories:
            if card["id"] in seen or card.get("last", 0) < m["created"] - LOOKBACK:
                continue
            text = " ".join([card.get("title") or "", card.get("summary") or ""] + [a.get("title") or "" for a in card.get("articles", [])])
            word = _matches(m["words"], text)
            if not word:
                continue
            seen.append(card["id"])
            n = len(card.get("outlets", []))
            out.append({"key": card["id"], "title": card["title"],
                        "detail": f"Matches \"{word}\". {n} {'source' if n == 1 else 'sources'}.", "story_id": card["id"]})
        del seen[:-300]
    else:
        seen = st.setdefault("seen", [])
        for s in signals:
            key = f"{s['id']}@{day}"
            if key in seen or s["score"] < m["value"] or (m.get("only") and s["kind"] != m["only"]):
                continue
            seen.append(key)
            out.append({"key": key, "title": s["title"], "detail": s.get("detail") or "", "symbol": s.get("symbol"),
                        "story_id": s.get("story_id"), "url": s.get("url")})
        del seen[:-300]
    return out[:PER_RUN]


def evaluate(store, signals: list[dict], now: float | None = None) -> list[dict]:
    """Check every monitor once. Returns the alerts raised by this pass, which are also stored."""
    now = now or time.time()
    rows = store.get("monitors", [])
    if not rows:
        return []
    day = dt.datetime.fromtimestamp(now, dt.timezone.utc).date().isoformat()
    state: dict = store.get("monitor_state", {})
    before = repr(state)
    quotes, stories = store.get("quotes", {}), store.get("stories", [])
    fresh = []
    for m in rows:
        st = state.setdefault(m["id"], {})
        first = not st.get("armed")
        st["armed"] = True
        found = _check(m, st, quotes, stories, signals, now, day)
        if first and m["kind"] == "signal":
            continue        # a new signal monitor learns what is already on the board, then reports what is new
        for a in found:
            fresh.append({"id": hashlib.sha1(f"{m['id']}:{a.pop('key')}".encode()).hexdigest()[:14], "monitor_id": m["id"],
                          "monitor": m["label"], "kind": m["kind"], "at": now, "seen": False, **{k: v for k, v in a.items() if v is not None}})
    if repr(state) != before:
        store.put("monitor_state", state)
    if fresh:
        have = store.get("alerts", [])
        ids = {a["id"] for a in have}
        fresh = [a for a in fresh if a["id"] not in ids]
        store.put("alerts", (fresh[::-1] + have)[:MAX_ALERTS])
    return fresh


def mark_seen(store) -> int:
    rows = store.get("alerts", [])
    n = sum(1 for a in rows if not a.get("seen"))
    if n:
        store.put("alerts", [{**a, "seen": True} for a in rows])
    return n
