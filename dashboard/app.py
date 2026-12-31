"""FastAPI server: JSON API plus the static dashboard page."""
from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import logging
import os
import re
import time
from pathlib import Path

from fastapi import Request, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from . import brief, brief_ai, company_news, geo, heal, monitors, net, public_api, risk, signals, watchdog
from .config import database_path, load_config, load_env
from .db import Store
from .intel import Intel, extra_symbols
from .refresh import Refresher, market_session
from .sources import fred, tiingo, world, yahoo
from .sources.gauges import NOISE_ITEMS as NOISE

STATIC = Path(__file__).parent / "static"
WELCOME = Path(__file__).parent / "welcome.html"


def render_welcome(proxy_prefix: str = "/oauth2", redirect: str = "/") -> str:
    return WELCOME.read_text().replace("{{.ProxyPrefix}}", proxy_prefix).replace("{{.Redirect}}", redirect)
log = logging.getLogger("dashboard")

# httpx logs every request URL at INFO; several APIs take the key as a query parameter.
SECRET_PARAMS = re.compile(r"([?&](?:api_key|apikey|token)=)[^&\s\"']+", re.IGNORECASE)


class RedactSecrets(logging.Filter):
    """Replace key-bearing query parameters in a log line with ***, keeping the rest (status codes)."""

    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        clean = SECRET_PARAMS.sub(r"\1***", msg)
        if clean != msg:
            record.msg, record.args = clean, None
        return True


def install_log_redaction() -> None:
    for handler in logging.getLogger().handlers:
        if not any(isinstance(f, RedactSecrets) for f in handler.filters):
            handler.addFilter(RedactSecrets())


def ticker_stats(closes: list[float], live: float | None = None) -> dict | None:
    """Plain facts from daily closes, oldest first. `live` is today's price when there is one."""
    if len(closes) < 30:
        return None
    last = live or closes[-1]

    def back(days: int) -> float | None:
        return round((last / closes[-days - 1] - 1) * 100, 2) if len(closes) > days and closes[-days - 1] else None

    def avg(n: int) -> float | None:
        return round(sum(closes[-n:]) / n, 2) if len(closes) >= n else None

    year = closes[-252:] + [last]
    hi, lo = max(year), min(year)
    rets = [closes[i] / closes[i - 1] - 1 for i in range(len(closes) - 30, len(closes)) if closes[i - 1]]
    mean = sum(rets) / len(rets)
    vol = (sum((r - mean) ** 2 for r in rets) / (len(rets) - 1)) ** 0.5 * (252 ** 0.5) * 100
    return {"last": round(last, 2), "week": back(5), "month": back(21), "quarter": back(63), "year": back(252),
            "high": round(hi, 2), "low": round(lo, 2), "range_pos": round((last - lo) / (hi - lo) * 100) if hi > lo else None,
            "from_high": round((last / hi - 1) * 100, 1), "avg50": avg(50), "avg200": avg(200), "vol30": round(vol, 1), "days": len(closes)}


def create_app(cfg: dict | None = None, store: Store | None = None, background: bool = True) -> FastAPI:
    load_env()
    cfg = cfg or load_config()
    store = store or Store(database_path(cfg))
    refresher = Refresher(cfg, store)
    intel = Intel(cfg, store)
    chart_cache: dict[tuple[str, str], tuple[float, dict]] = {}

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI):
        loops = {"feeds": refresher.run_forever, "gauges": intel.run_forever, "monitors": watch_monitors,
                 "brief": write_brief, "watchdog": watch_system}
        tasks = [asyncio.create_task(heal.keep_running(n, fn)) for n, fn in loops.items()] if background else []
        yield
        for task in tasks:
            task.cancel()

    if background and not store.get("monitors_seeded") and not store.get("monitors", []):
        # A new Alerts panel with no monitors shows nothing, ever. Start with one that speaks when something big happens.
        try:
            monitors.add(store, {"kind": "signal", "value": 70})
        except ValueError:
            log.exception("could not add the starting monitor")
    if background:
        store.put("monitors_seeded", True)

    app = FastAPI(title="Blackumber", lifespan=lifespan)
    app.state.store = store
    app.state.refresher = refresher
    app.state.intel = intel

    def with_fallback(quotes: dict, symbol: str) -> dict | None:
        q = quotes.get(symbol)
        # A cached quote for a symbol the last refresh could not fetch is old, whether or not it was flagged.
        last = store.get("status", {}).get("quotes", {})
        missed = symbol in last.get("errors", {}) or symbol in last.get("covered", [])
        if q and missed and not q.get("stale"):
            q = {**q, "stale": True}
        if q and not q.get("stale"):
            return q
        fb = store.get("market_fallback", {}).get(symbol)
        if fb:
            return fb
        # Nothing free quotes this index or future from a server: show the fund that tracks it, and say so.
        # A fresh fund quote beats a stale copy of the real thing left over from before Yahoo refused.
        market = next((m for m in cfg["markets"] if m["symbol"] == symbol), None)
        via = quotes.get(market["proxy"]) if market and market.get("proxy") else None
        if via and not via.get("stale"):
            return {**via, "symbol": symbol, "proxy": market["proxy"]}
        # Last resort: the old value of the real thing, else the fund's old value. Either way it is marked stale.
        return q or ({**via, "symbol": symbol, "proxy": market["proxy"]} if via else None)

    @app.get("/api/overview")
    def overview():
        """Everything the main page needs in one call."""
        quotes = store.get("quotes", {})
        trail = store.get("trail", {})

        def drawn(q: dict | None) -> dict | None:
            """A quote with no intraday points of its own borrows the price samples the server has been keeping,
            so its tile still gets a small chart."""
            if not q or q.get("points") or q.get("stale"):
                return q
            day = [p for p in trail.get(q.get("proxy") or q.get("symbol"), []) if time.time() - p[0] <= 86400][-120:]
            return {**q, "points": day} if len(day) >= 4 else q

        markets = [{**m, "quote": drawn(with_fallback(quotes, m["symbol"]))} for m in cfg["markets"]]
        sectors = [{**s, "quote": quotes.get(s["symbol"])} for s in cfg.get("sectors", {}).get("items", [])]
        flags = store.get("insider_flags", {})
        watch = [{"symbol": s, "quote": drawn(quotes.get(s)), "insider": flags.get(s)} for s in cfg["quotes"].get("watchlist", [])]
        trend = [{**t, "quote": drawn(quotes.get(t["symbol"])), "insider": flags.get(t["symbol"])} for t in store.get("trending", [])]
        good = {m["fred"]: m.get("good") for m in cfg["macro"]}
        groups = {m["fred"]: m.get("group") for m in cfg["macro"]}
        macro = [{**m, "good": good.get(m["fred"]), "group": groups.get(m["fred"]), "series": m["series"][-60:] if m.get("series") else []} for m in store.get("macro", [])]
        # Daily series would show only ~2 months in 60 points: send the last 3 years of daily data instead.
        for m, full in zip(macro, store.get("macro", [])):
            if full.get("series") and len(full["series"]) > 400:
                m["series"] = full["series"][-756:]
        return {
            "now": time.time(),
            "session": market_session(),
            "markets": markets,
            "sectors": sectors,
            "watchlist": watch,
            "trending": trend,
            "problems": [p for p in watchdog.current(store)["problems"] if p.get("alerting")],
            "macro": macro,
            "economy_stocks": [{**s, "quote": drawn(quotes.get(s["symbol"]))} for s in cfg.get("economy", {}).get("stocks", [])],
            "calendar": store.get("calendar", []),
            "status": store.get("status", {}),
            "live_channels": [c["name"] for c in cfg.get("live", [])],
            "live_default": next((c["name"] for c in cfg.get("live", []) if c.get("default")),
                                 (cfg.get("live") or [{}])[0].get("name")),
            "stories": store.get("stories", [])[:40],
            "insiders": store.get("insiders", [])[:50],
            "topics": list(dict.fromkeys(list(cfg["news"].get("topics", {}).keys())
                                        + [t for f in cfg["news"].get("feeds", []) for t in f.get("tags", [])])),
            "sources": [f["name"] for f in cfg["news"].get("feeds", [])],
        }

    @app.get("/api/news")
    def get_news(topic: str | None = None, source: str | None = None, symbol: str | None = None, limit: int = 100):
        items = store.list_news(limit=1000 if symbol else limit, topic=topic, source=source)
        if symbol:
            items = [i for i in items if symbol in i["tickers"]][:limit]
        return items

    async def fetch_any_chart(symbol: str, rng: str) -> dict:
        """Yahoo first, unless the quotes come from Tiingo (cloud servers, where Yahoo refuses requests).
        Indices use FRED end-of-day data, or the ETF named as `proxy` in config.toml; stocks and ETFs use Tiingo."""
        token = os.environ.get("TIINGO_API_KEY")
        market = next((m for m in cfg["markets"] if m["symbol"] == symbol), None)

        async def alternative(c):
            if market and market.get("fred"):
                return await fred.fetch_chart(c, market["fred"], symbol, rng)
            if market and market.get("proxy") and token:
                d = await tiingo.fetch_chart(c, market["proxy"], rng, token)
                return {**d, "symbol": symbol, "name": f"Shown via {market['proxy']} (ETF that tracks it)", "proxy": market["proxy"]}
            if token and not market:
                return await tiingo.fetch_chart(c, symbol, rng, token)
            raise ValueError("no source other than Yahoo for this symbol")

        tiingo_first = os.environ.get("QUOTES_PROVIDER") == "tiingo"
        async with net.client(timeout=60) as c:
            first, second = (alternative, None) if tiingo_first else (None, alternative)
            try:
                if first:
                    return await first(c)
                return await yahoo.fetch_chart(c, symbol, rng)
            except Exception as e1:  # noqa: BLE001
                try:
                    if second:
                        return await second(c)
                    return await yahoo.fetch_chart(c, symbol, rng)
                except Exception as e2:  # noqa: BLE001
                    raise RuntimeError(f"{e1}; then {e2}") from e2

    @app.get("/api/chart/{symbol}")
    async def chart(symbol: str, range: str = Query("1d", pattern="^(1d|5d|1mo|6mo|1y|5y|max)$")):
        key = (symbol, range)
        hit = chart_cache.get(key)
        ttl = 60 if range in ("1d", "5d") else 3600
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
        try:
            data = await fetch_any_chart(symbol, range)
        except Exception as e:  # noqa: BLE001
            if hit:
                return {**hit[1], "stale": True}
            raise HTTPException(502, f"chart unavailable: {e}") from e
        chart_cache[key] = (time.time(), data)
        return data

    @app.get("/api/story/{story_id}")
    def story(story_id: str):
        cards = store.get("stories", [])
        # An id from before the last refresh: the story may have taken another id when it merged, or left the list.
        moved = store.get("story_alias", {}).get(story_id) or store.get("story_members", {}).get(story_id)
        card = (next((s for s in cards if s["id"] == story_id), None)
                or next((s for s in cards if moved and s["id"] == moved), None)
                or next((s for s in store.get("story_archive", []) if s["id"] in (story_id, moved)), None))
        if not card:
            raise HTTPException(404, "unknown story")
        return card

    @app.get("/api/insiders")
    def insider_list(symbol: str | None = None, kind: str | None = None):
        items = store.get("insiders", [])
        return [i for i in items if (not symbol or i["symbol"] == symbol) and (not kind or i["kind"] == kind)]

    @app.get("/api/insider/{item_id}")
    def insider_item(item_id: str):
        items = store.get("insiders", [])
        item = next((i for i in items if i["id"] == item_id), None)
        if not item:
            raise HTTPException(404, "unknown filing")
        related = [i for i in items if i["symbol"] == item["symbol"] and i["id"] != item_id]
        return {**item, "related": related}

    @app.get("/api/macro/{series_id}")
    def macro_detail(series_id: str):
        card = next((m for m in store.get("macro", []) if m["fred"] == series_id), None)
        if not card:
            raise HTTPException(404, "unknown series")
        return card

    @app.get("/api/live/{name:path}")  # names may contain "/" (CBS News 24/7)
    async def live_stream(name: str):
        try:
            return await refresher.live_stream(name)
        except KeyError as e:
            raise HTTPException(404, "unknown channel") from e

    @app.get("/api/intel")
    def intel_all():
        """Every market-intelligence gauge in one call, each with the age of its data."""
        quotes = store.get("quotes", {})
        names = ["curve", "stress", "debt", "fx", "rates", "commodities", "crypto", "crypto_fng", "cot",
                 "regime", "fear_greed", "filings", "earnings", "predictions", "breadth", "energy", "shipping"]
        out = {n: intel.data(n) for n in names}
        if out["commodities"]:
            for row in out["commodities"]["rows"]:
                row["quote"] = quotes.get(row["etf"]) if row.get("etf") else None
        out["btc_etfs"] = [{"symbol": s, "quote": quotes.get(s)} for s in (cfg.get("intel", {}).get("btc_etfs") or [])
                           or [s for s in extra_symbols(cfg) if s in ("IBIT", "FBTC", "GBTC", "ARKB", "BITB")]]
        watch = set(cfg["quotes"].get("watchlist", [])) | {t["symbol"] for t in store.get("trending", [])}
        if out["filings"]:
            keep = [f for f in out["filings"] if f.get("high") or f.get("symbol") in watch or set(f["items"]) - NOISE]
            out["filings"] = [{**f, "watched": f.get("symbol") in watch} for f in keep[:80]]
        if out["earnings"]:
            for e in out["earnings"]:
                e["watched"] = e["symbol"] in watch
        now = time.time()
        out["ages"] = {n: (now - m["at"]) if m.get("at") else None for n, m in intel.meta.items()}
        out["states"] = {j["name"]: j["state"] for j in intel.health()["jobs"]}
        return out

    heat_cache: dict = {}

    @app.get("/api/world")
    def world_events(hours: int = 168):
        """Events for the map from the last `hours`, newest first, with what each layer is called."""
        data = intel.data("world") or {"events": [], "counts": {}, "errors": {}}
        now = time.time()
        cutoff = now - max(1, min(hours, 24 * 30)) * 3600
        events = [e for e in data["events"] if e["time"] >= cutoff and (e.get("expires") or now + 1) > now]
        m = intel.meta.get("world", {})
        heat = world_heat(now)
        return {"events": events, "layers": world.LAYERS, "counts": data["counts"], "errors": data["errors"],
                "age": (now - m["at"]) if m.get("at") else None, "now": now, "countries": heat["rows"], "risk": heat["risk"]}

    def world_heat(now: float) -> dict:
        if now - heat_cache.get("at", 0) > 300:  # the headlines change slowly; do not rescan them on every poll
            news = store.list_news(limit=5000)
            heat_cache.update(at=now, rows=geo.news_heat(news, now),
                              risk=risk.build(news, (intel.data("world") or {}).get("events", []), intel.data("predictions") or [], now,
                                              surges=not signals.feeds_settling(store, now)))
        return heat_cache

    signal_cache: dict = {}

    def current_signals() -> list[dict]:
        now = time.time()
        if now - signal_cache.get("at", 0) > 120:  # scans the stored headlines; no need on every poll
            signal_cache.update(at=now, rows=signals.build(store, intel.data, now))
        return signal_cache["rows"]

    @app.get("/api/signals")
    def signal_list():
        """What is unusual right now across every panel, strongest first."""
        return {"signals": current_signals(), "at": signal_cache["at"]}

    @app.get("/api/brief")
    def daily_brief():
        """A few plain sentences on where things stand, assembled from the stored numbers."""
        quotes = store.get("quotes", {})
        tiles = [{**m, "quote": with_fallback(quotes, m["symbol"])} for m in cfg["markets"]]
        sectors = [{**s, "quote": quotes.get(s["symbol"])} for s in cfg.get("sectors", {}).get("items", [])]
        watch = set(cfg["quotes"].get("watchlist", [])) | {t["symbol"] for t in store.get("trending", [])}
        now = time.time()
        b = brief.build(tiles, sectors, intel.data, store.get("calendar", []), store.get("stories", []),
                        current_signals(), watch, now)
        b["written"] = brief_ai.current(store.get("brief_ai"), b, now)
        return b

    def need_token(request: Request) -> None:
        """For the paths the login proxy lets through to Claude's scheduled runs: refuses everyone when no token is set."""
        want = os.environ.get("LAB_API_TOKEN", "")
        got = request.headers.get("x-lab-token", "")
        if not want or not hmac.compare_digest(want.encode(), got.encode()):
            raise HTTPException(403, "lab token required")

    @app.get("/api/feeds")
    def feeds(request: Request):
        """Which feeds are down, since when, and what each one last sent. Read by the daily repair check
        (docs/feed-repair.md). Read-only, no keys, nothing personal; same token as /api/lab."""
        need_token(request)
        now = time.time()
        jobs = [{k: j[k] for k in ("name", "label", "state", "age", "every", "error", "fails", "failing_since", "retry_at")}
                for j in intel.health()["jobs"]]
        core = [{"name": n, "label": n, "state": "fresh" if s.get("ok") else "failing", "age": now - s["at"] if s.get("at") else None,
                 **{k: s.get(k) for k in ("error", "fails", "failing_since", "retry_at", "errors")}}
                for n, s in store.get("status", {}).items()]
        rows = jobs + core
        for r in rows:
            if r["state"] in ("failing", "stale"):
                r["sample"] = store.get(f"sample:{r['name']}")
        return {"now": now, "feeds": rows, "problems": watchdog.current(store)["problems"]}

    @app.get("/api/lab")
    def lab_ledger(request: Request):
        """The research lab's ledger as the server last wrote it: every strategy tested and its verdict.

        Read-only; the lab writes the file after each run (no orders, no keys in it). The login
        proxy lets this one path through so Claude's weekly run can read it, so the app itself
        asks for the X-Lab-Token header to match LAB_API_TOKEN, and refuses everyone when no
        token is set."""
        need_token(request)
        path = Path(os.environ.get("LAB_LEDGER_FILE", "/opt/lab/data/lab/ledger/public.json"))
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            raise HTTPException(404, "the lab has not written its ledger yet")
        return {**data, "written": path.stat().st_mtime}

    @app.get("/api/ticker/{symbol}")
    async def ticker_card(symbol: str):
        """What a year of daily closes says about one stock: returns, range, averages, how jumpy it is."""
        sym = symbol.upper()
        if not monitors.SYMBOL.match(sym) or sym.startswith("^") or "=" in sym:
            return {"symbol": sym, "stats": None, "why": "Daily history is only kept for stocks and funds."}
        try:
            async with net.client(timeout=30) as c:
                closes = await intel.daily(c, sym, days=400)
        except Exception as e:  # noqa: BLE001
            return {"symbol": sym, "stats": None, "why": f"Daily history is unavailable right now ({type(e).__name__})."}
        live = (store.get("quotes", {}).get(sym) or {}).get("price")
        return {"symbol": sym, "stats": ticker_stats(closes, live), "why": None if closes else "Daily history needs a Tiingo key on the server.",
                "monitors": [m for m in store.get("monitors", []) if m.get("symbol") == sym]}

    async def write_brief():
        """Keep the written paragraph current. Does nothing without an Anthropic credential."""
        bcfg = cfg.get("brief", {})
        if not bcfg.get("written", True):
            return
        writer = brief_ai.Writer(bcfg.get("model", "claude-haiku-5-5"))
        await asyncio.sleep(150)            # after the first refreshes
        while True:
            try:
                if not writer.available():
                    return
                now = time.time()
                facts = brief_ai.facts(daily_brief(), current_signals(), store.get("stories", []), world_heat(now)["risk"])
                await brief_ai.refresh(store, writer, facts, now, bcfg.get("every_hours", 4))
            except Exception:  # noqa: BLE001 - the rule-built brief is always there
                log.exception("written brief failed")
            await asyncio.sleep(900)

    def brief_now() -> dict:
        return daily_brief()

    def tiles_now() -> list[dict]:
        quotes = store.get("quotes", {})
        return [{**m, "quote": with_fallback(quotes, m["symbol"])} for m in cfg["markets"]]

    # Before the market data API: that one asks for API_TOKEN on every path of its own, this one for the app's own token.
    app.state.company_news = company_news.Service(store, cfg.get("company_news", {}))
    app.include_router(company_news.build_router(app.state.company_news))
    app.include_router(public_api.build_router(store, cfg, tiles_now, current_signals, brief_now))

    # --- monitors and alerts ---------------------------------------------------------------------
    async def watch_monitors():
        await asyncio.sleep(45)             # let the first refreshes land
        while True:
            try:
                if store.get("monitors", []):
                    monitors.evaluate(store, current_signals())
            except Exception:  # noqa: BLE001 - a bad monitor must not stop the checks
                log.exception("monitor check failed")
            await asyncio.sleep(60)

    async def watch_system():
        """Is every panel showing something? A job can report ok and still leave its panel empty."""
        await asyncio.sleep(180)            # a restart starts with empty hands; give the first refreshes time
        while True:
            try:
                outbox: list[str] = []
                watchdog.run(store, cfg, intel.data, store.get("status", {}), send=outbox.append,
                             feeds=intel.health()["jobs"])
                for text in outbox:         # mail and webhooks block, so they go on a thread
                    try:
                        await asyncio.to_thread(watchdog.deliver, text)
                    except Exception:  # noqa: BLE001
                        log.exception("could not send the watchdog alert")
            except Exception:  # noqa: BLE001 - the watchdog must outlive whatever it is watching
                log.exception("system check failed")
            await asyncio.sleep(60)

    @app.get("/api/monitors")
    def monitor_list():
        alerts = store.get("alerts", [])
        return {"monitors": store.get("monitors", []), "alerts": alerts[:100], "unseen": sum(1 for a in alerts if not a.get("seen")),
                "now": time.time(), "signal_kinds": list(monitors.SIGNAL_KINDS)}

    @app.post("/api/monitors")
    async def monitor_add(request: Request):
        try:
            body = await request.json()
            if not isinstance(body, dict):
                raise ValueError("send one monitor as an object")
            made = monitors.add(store, body)
        except ValueError as e:
            raise HTTPException(400, str(e)) from None
        monitors.evaluate(store, current_signals())   # a new monitor reports straight away where it can
        return made

    @app.delete("/api/monitors/{monitor_id}")
    def monitor_remove(monitor_id: str):
        if not monitors.remove(store, monitor_id):
            raise HTTPException(404, "no such monitor")
        return {"removed": monitor_id}

    @app.post("/api/alerts/seen")
    def alerts_seen():
        return {"marked": monitors.mark_seen(store)}

    @app.post("/api/alerts/clear")
    def alerts_clear():
        store.put("alerts", [])
        return {"cleared": True}

    @app.get("/api/health")
    def health():
        """Freshness of every dataset, which hosts answer from this server, and memory and disk."""
        h = intel.health(str(database_path(cfg)))
        h["core"] = store.get("status", {})
        w = watchdog.current(store)
        h["checks"], h["problems"], h["checked_at"] = w["checks"], w["problems"], w["at"]
        h["alert_channels"] = watchdog.channels()
        return h

    @app.post("/api/intel/refresh/{name}")
    async def intel_refresh(name: str):
        job = next((j for j in intel.jobs if j.name == name), None)
        if not job:
            raise HTTPException(404, "unknown job")
        await intel.run(job)
        return intel.meta.get(name, {})

    @app.get("/api/me")
    def me(request: Request):
        """Who is signed in. oauth2-proxy (the Google login in front of the hosted site) adds this header;
        run locally there is no login, so email is null."""
        email = request.headers.get("x-forwarded-email") or None
        return {"email": email, "sign_out": "/oauth2/sign_out?rd=%2F" if email else None}

    @app.post("/api/refresh")
    async def refresh_now():
        await refresher.run_once()
        return store.get("status", {})

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    # Browsers ask for these at the site root; the build copies them from web/public into static/.
    for icon in ("favicon.ico", "favicon.svg", "apple-touch-icon.png"):
        app.add_api_route(f"/{icon}", (lambda name: lambda: FileResponse(STATIC / name, headers={"Cache-Control": "public, max-age=86400"}))(icon),
                          methods=["GET"], include_in_schema=False)

    @app.get("/welcome", response_class=HTMLResponse)
    def welcome():
        """The pre-sign-in page. On the hosted site oauth2-proxy shows it to anyone not signed in; this route
        is a local preview, with the template's two fields filled in the way oauth2-proxy fills them."""
        return render_welcome()

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


def main():
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    install_log_redaction()
    load_env()
    cfg = load_config()
    port = int(os.environ.get("PORT", cfg["server"].get("port", 8050)))
    host = os.environ.get("HOST", "127.0.0.1")
    uvicorn.run(create_app(cfg), host=host, port=port)


if __name__ == "__main__":
    main()
