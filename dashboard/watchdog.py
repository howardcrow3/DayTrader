"""Watchdog: catches a panel that is empty or thin while its job still says "ok".

Data health used to flag only a job that failed or went stale. Seen live: the Insiders panel was completely
empty and every job behind it reported ok, so nothing said a word. Each check here looks at what a panel
would actually show and compares it with the least it should ever hold.

  check(store, cfg, intel_data, statuses, now)   every check once -> rows {id, label, ok, detail}
  run(store, cfg, ...)                           checks, remembers when each problem began, and after
                                                 `after` seconds raises an alert: on the Alerts panel,
                                                 and by webhook or email when the server is set up for one
  current(store)                                 what the page shows: open problems and when they began

Sending is optional and off until configured in the server's .env (never in the repository):
  ALERT_WEBHOOK_URL                     a POST of {"text": ...}; fits Slack, Discord-style and ntfy-style hooks
  ALERT_EMAIL_TO, SMTP_HOST [, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, ALERT_EMAIL_FROM]
"""
from __future__ import annotations

import hashlib
import logging
import os
import smtplib
import time
from email.message import EmailMessage

import httpx

log = logging.getLogger("dashboard.watchdog")

HOUR = 3600
AFTER = 15 * 60          # a problem must last this long before anyone is told
FEED_AFTER = 2 * HOUR    # a gauge keeps its last numbers while it retries, so it gets this long to recover by itself
REMIND = 12 * 3600       # and is repeated this often while it lasts
MAX_ALERTS = 200


def _row(cid: str, label: str, ok: bool, detail: str) -> dict:
    return {"id": cid, "label": label, "ok": bool(ok), "detail": detail}


def check(store, cfg: dict, intel_data, statuses: dict, now: float | None = None, feeds: list[dict] | None = None) -> list[dict]:
    """Every check once. `intel_data(name)` returns what an intel job stored; `statuses` is the core job status map;
    `feeds` is the job list of Intel.health(). Rows marked `quiet` are working feeds, which Data health lists elsewhere."""
    now = now or time.time()
    rows: list[dict] = []

    # News: 28 feeds publish around the clock, so three silent hours means the pipeline is stuck, not that nothing happened.
    news = store.list_news(limit=400)
    recent = sum(1 for n in news if now - n["published"] <= 3 * HOUR)
    rows.append(_row("news", "News", recent >= 3, f"{recent} articles in the last 3 hours" if news else "no articles stored"))
    stories = store.get("stories", [])
    rows.append(_row("stories", "Stories panel", len(stories) >= 5, f"{len(stories)} stories"))

    quotes = store.get("quotes", {})
    priced = sum(1 for q in quotes.values() if q and q.get("price") is not None)
    rows.append(_row("quotes", "Quotes", priced >= 10, f"{priced} symbols with a price"))
    want = len(cfg.get("macro", []))
    have = sum(1 for m in store.get("macro", []) if m.get("latest"))
    rows.append(_row("economy", "Economy panel", have >= max(1, want - 2), f"{have} of {want} measures have data"))
    rows.append(_row("calendar", "Calendar", len(store.get("calendar", [])) >= 1, f"{len(store.get('calendar', []))} events"))

    # Insiders: the panel, then each of the three things that feed it, so an empty panel names its cause.
    shown = store.get("insiders", [])
    kinds = {k: sum(1 for x in shown if x.get("kind") == k) for k in ("insider", "congress", "whale")}
    rows.append(_row("insiders_panel", "Insiders panel", len(shown) >= 1,
                     f"{len(shown)} items shown ({kinds['insider']} insider, {kinds['congress']} congress, {kinds['whale']} whale)"))
    if os.environ.get("SEC_USER_AGENT"):
        buys = store.get("form4_buys", [])
        rows.append(_row("form4", "Insider purchases (SEC Form 4)", len(buys) >= 1, f"{len(buys)} purchases kept from the last month"))
    if os.environ.get("FMP_API_KEY") or os.environ.get("EQUIBLES_API_KEY"):
        trades = store.get("congress_trades", [])
        rows.append(_row("congress", "Congress trades", len(trades) >= 1, f"{len(trades)} trades stored"))
    if cfg.get("whales", {}).get("enabled", True):
        trades = store.get("whale_trades", [])
        rows.append(_row("whales", "Whale trades (Polymarket)", len(trades) >= 1, f"{len(trades)} on-topic trades in the last two days"))

    world = intel_data("world") or {}
    if world:
        rows.append(_row("world", "World map", len(world.get("events", [])) >= 1, f"{len(world.get('events', []))} events"))
    preds = intel_data("predictions")
    if preds is not None:
        rows.append(_row("predictions", "Prediction markets", len(preds) >= 1, f"{len(preds)} markets"))

    # A job that says it failed is a problem too; this is what Data health already showed, now with a clock on it.
    for name, s in (statuses or {}).items():
        if s and s.get("ok") is False:
            rows.append(_row(f"job:{name}", f"{name} refresh", False, (s.get("error") or "failed")[:200]))
        elif s and s.get("ok"):
            rows.append({**_row(f"job:{name}", f"{name} refresh", True, "refreshing again"), "quiet": True})
    # The gauges behind Market mood, Economy and the map. Seen live: AAII failed for five days and FRED for hours, and nobody was told.
    for f in feeds or []:
        cid, down = f"feed:{f['name']}", now - (f.get("failing_since") or now)
        if f["state"] == "stale" or (f["state"] == "failing" and down >= FEED_AFTER):
            tries = f", {f['fails']} tries in a row failed" if f.get("fails") else ""
            rows.append(_row(cid, f["label"], False, f"{(f.get('error') or 'no new data')[:200]}{tries}"))
        elif f["state"] == "fresh":
            rows.append({**_row(cid, f["label"], True, "refreshing again"), "quiet": True})
    return rows


def current(store) -> dict:
    return store.get("watchdog", {"at": None, "checks": [], "problems": []})


def run(store, cfg: dict, intel_data, statuses: dict, now: float | None = None, after: float = AFTER, send=None,
        feeds: list[dict] | None = None) -> list[dict]:
    """One pass. Returns the problems that were announced by this pass (newly old enough, or due a reminder)."""
    now = now or time.time()
    rows = check(store, cfg, intel_data, statuses, now, feeds)
    state: dict = store.get("watchdog_state", {})
    announced, recovered, problems = [], [], []
    for r in rows:
        st = state.get(r["id"])
        if r["ok"]:
            if st and st.get("told"):
                recovered.append({**r, "since": st["since"]})
            state.pop(r["id"], None)
            continue
        st = state.setdefault(r["id"], {"since": now, "told": None})
        row = {**r, "since": st["since"], "alerting": now - st["since"] >= after}
        problems.append(row)
        if row["alerting"] and (st["told"] is None or now - st["told"] >= REMIND):
            st["told"] = now
            announced.append(row)
    for cid in [c for c in state if c not in {r["id"] for r in rows} and not c.startswith(("job:", "feed:"))]:
        state.pop(cid)           # a check that no longer exists cannot stay broken
    # A feed that is missing here has not finished a run since a restart: it has not recovered, so its clock is kept.
    store.put("watchdog_state", state)
    store.put("watchdog", {"at": now, "checks": [r for r in rows if not r.get("quiet")], "problems": problems})
    if announced or recovered:
        _to_alerts_panel(store, announced, recovered, now)
        text = message(announced, recovered, now)
        try:
            (send or deliver)(text)
        except Exception:  # noqa: BLE001 - a broken mail server must not stop the checks
            log.exception("could not send the watchdog alert")
    return announced


def _mins(seconds: float) -> str:
    m = int(seconds // 60)
    return f"{m} minutes" if m < 120 else f"{m // 60} hours"


def message(announced: list[dict], recovered: list[dict], now: float) -> str:
    lines = []
    if announced:
        lines.append("Blackumber: something on the dashboard is broken or empty.")
        lines += [f"- {p['label']}: {p['detail']} (for {_mins(now - p['since'])})" for p in announced]
    if recovered:
        lines.append("Blackumber: back to normal.")
        lines += [f"- {p['label']}: {p['detail']}" for p in recovered]
    lines.append("Open Data health on the site for the full list.")
    return "\n".join(lines)


def _to_alerts_panel(store, announced: list[dict], recovered: list[dict], now: float) -> None:
    fresh = []
    for p, word in [(p, "problem") for p in announced] + [(p, "recovered") for p in recovered]:
        fresh.append({"id": hashlib.sha1(f"wd:{p['id']}:{word}:{int(now)}".encode()).hexdigest()[:14], "monitor_id": "watchdog",
                      "monitor": "System check", "kind": "system", "at": now, "seen": False,
                      "title": f"{p['label']}: {p['detail']}" if word == "problem" else f"{p['label']} is back to normal",
                      "detail": f"Has lasted {_mins(now - p['since'])}." if word == "problem" else p["detail"]})
    store.put("alerts", (fresh + store.get("alerts", []))[:MAX_ALERTS])


def channels() -> list[str]:
    """Which ways of reaching a person are set up on this server."""
    out = []
    if os.environ.get("ALERT_WEBHOOK_URL"):
        out.append("webhook")
    if os.environ.get("ALERT_EMAIL_TO") and os.environ.get("SMTP_HOST"):
        out.append("email")
    return out


def deliver(text: str) -> list[str]:
    """Send by every configured channel. Returns the channels used; none configured sends nothing."""
    used = []
    hook = os.environ.get("ALERT_WEBHOOK_URL")
    if hook:
        httpx.post(hook, json={"text": text}, timeout=15).raise_for_status()
        used.append("webhook")
    to, host = os.environ.get("ALERT_EMAIL_TO"), os.environ.get("SMTP_HOST")
    if to and host:
        msg = EmailMessage()
        msg["Subject"] = text.splitlines()[0][:120]
        msg["From"] = os.environ.get("ALERT_EMAIL_FROM") or os.environ.get("SMTP_USER") or to
        msg["To"] = to
        msg.set_content(text)
        with smtplib.SMTP(host, int(os.environ.get("SMTP_PORT", "587")), timeout=20) as s:
            s.starttls()
            if os.environ.get("SMTP_USER"):
                s.login(os.environ["SMTP_USER"], os.environ.get("SMTP_PASSWORD", ""))
            s.send_message(msg)
        used.append("email")
    return used
