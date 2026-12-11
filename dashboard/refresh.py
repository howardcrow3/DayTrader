"""Background jobs that pull data from the sources into the cache."""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import os
import time
from collections import Counter
from zoneinfo import ZoneInfo

from . import net
from .db import Store
from . import stories
from .sources import alpaca, calendar, fred, live, news, trending, yahoo

log = logging.getLogger("dashboard.refresh")
ET = ZoneInfo("America/New_York")

MACRO_START = "2000-01-01"
TICKER_NEWS = "Yahoo Finance (by ticker)"  # per-stock headlines; not counted as mentions
MARKET_FRED_START_DAYS = 400


def market_session(now: dt.datetime | None = None) -> str:
    """'regular', 'extended' or 'closed' for US equities (holidays not modelled)."""
    now = (now or dt.datetime.now(ET)).astimezone(ET)
    if now.weekday() >= 5:
        return "closed"
    minutes = now.hour * 60 + now.minute
    if 9 * 60 + 30 <= minutes < 16 * 60:
        return "regular"
    if 4 * 60 <= minutes < 20 * 60:
        return "extended"
    return "closed"


class Refresher:
    def __init__(self, cfg: dict, store: Store):
        self.cfg = cfg
        self.store = store
        self.status: dict[str, dict] = {}
        self._live_cache: dict[str, tuple[float, dict]] = {}
        scfg = cfg.get("stories", {})
        self.summarizer = (
            stories.Summarizer(scfg.get("model", "claude-opus-5-5"), scfg.get("effort", "low"))
            if scfg.get("summaries", True) else None
        )

    # helpers ---------------------------------------------------------------
    def _ok(self, job: str, **extra):
        self.status[job] = {"ok": True, "at": time.time(), **extra}
        self.store.put("status", self.status)

    def _fail(self, job: str, err: Exception | str):
        msg = err if isinstance(err, str) else f"{type(err).__name__}: {err}"
        log.warning("%s failed: %s", job, msg)
        prev = self.status.get(job, {})
        self.status[job] = {**prev, "ok": False, "error": msg[:300], "error_at": time.time()}
        self.store.put("status", self.status)

    def trending_symbols(self) -> list[str]:
        return [t["symbol"] for t in self.store.get("trending", [])]

    # quotes ----------------------------------------------------------------
    async def refresh_quotes(self) -> None:
        markets = self.cfg["markets"]
        sectors = self.cfg.get("sectors", {}).get("items", [])
        watch = self.cfg["quotes"].get("watchlist", [])
        provider = self.cfg["quotes"].get("watchlist_provider", "yahoo")
        trend = self.trending_symbols()

        yahoo_syms = [m["symbol"] for m in markets] + [s["symbol"] for s in sectors]
        stock_syms = list(dict.fromkeys(watch + trend))
        key, secret = os.environ.get("ALPACA_KEY_ID"), os.environ.get("ALPACA_SECRET_KEY")
        use_alpaca = provider == "alpaca" and key and secret
        if not use_alpaca:
            yahoo_syms += stock_syms

        errors: dict = {}
        quotes: dict = {}
        async with net.client() as c:
            q, e = await yahoo.fetch_quotes(c, list(dict.fromkeys(yahoo_syms)))
            quotes.update(q)
            errors.update(e)
            if use_alpaca and stock_syms:
                try:
                    q, e = await alpaca.fetch_quotes(c, stock_syms, key, secret)
                    quotes.update(q)
                    errors.update(e)
                except Exception as ex:  # noqa: BLE001
                    errors["alpaca"] = str(ex)[:200]
                    q, e = await yahoo.fetch_quotes(c, stock_syms)  # fall back to Yahoo
                    quotes.update(q)
                    errors.update(e)

        old = self.store.get("quotes", {})
        for sym in errors:
            if sym in old and sym not in quotes:
                quotes[sym] = {**old[sym], "stale": True}
        self.store.put("quotes", quotes)
        if errors and len(errors) >= len(set(yahoo_syms + stock_syms)):
            self._fail("quotes", f"all quote requests failed, e.g. {next(iter(errors.values()))}")
        else:
            self._ok("quotes", count=len(quotes), errors=errors)

    # market fallback from FRED (end of day) ----------------------------------
    async def refresh_market_fallback(self) -> None:
        start = (dt.date.today() - dt.timedelta(days=MARKET_FRED_START_DAYS)).isoformat()
        out = {}
        async with net.client() as c:
            for m in self.cfg["markets"]:
                if not m.get("fred"):
                    continue
                try:
                    obs = await fred.fetch_series(c, m["fred"], start)
                    if len(obs) >= 2:
                        (d0, prev), (d1, last) = obs[-2], obs[-1]
                        out[m["symbol"]] = {
                            "symbol": m["symbol"], "price": last, "prev_close": prev,
                            "change": last - prev, "change_pct": (last - prev) / prev * 100 if prev else None,
                            "time": dt.datetime.fromisoformat(d1).replace(hour=16, tzinfo=ET).timestamp(),
                            "points": [], "source": "fred", "delayed": True, "as_of": d1,
                        }
                except Exception as e:  # noqa: BLE001
                    log.info("FRED fallback %s: %s", m["fred"], e)
        if out:
            self.store.put("market_fallback", out)

    # macro -----------------------------------------------------------------
    async def refresh_macro(self) -> None:
        cards, errors = [], {}
        async with net.client() as c:
            for item in self.cfg["macro"]:
                try:
                    obs = await fred.fetch_series(c, item["fred"], MACRO_START)
                    cards.append(fred.summarize(item, obs))
                except Exception as e:  # noqa: BLE001
                    errors[item["fred"]] = str(e)[:200]
                    prev = next((x for x in self.store.get("macro", []) if x["fred"] == item["fred"]), None)
                    if prev:
                        cards.append({**prev, "stale": True})
        if cards:
            self.store.put("macro", cards)
            self._ok("macro", count=len(cards), errors=errors)
        else:
            self._fail("macro", f"no FRED series loaded: {errors}")
        await self.refresh_market_fallback()

    # news + trending ---------------------------------------------------------
    async def refresh_news(self) -> None:
        ncfg = self.cfg["news"]
        topics = ncfg.get("topics", {})
        added, errors = 0, {}
        async with net.client() as c:
            results = await asyncio.gather(
                *(news.fetch_feed(c, f, topics) for f in ncfg.get("feeds", [])), return_exceptions=True
            )
            for feed, res in zip(ncfg.get("feeds", []), results):
                if isinstance(res, Exception):
                    errors[feed["name"]] = f"{type(res).__name__}: {res}"[:200]
                else:
                    added += self.store.add_news(res)

            # Stories: group everything into one card per story
            cards = await stories.build(self.store, self.cfg, self.summarizer)
            self.store.put("stories", cards)

            # Trending: Yahoo's list plus how many outlets cover each ticker
            try:
                yahoo_list = await trending.fetch_trending(c)
            except Exception as e:  # noqa: BLE001
                yahoo_list = []
                errors["trending"] = str(e)[:200]
            mentions: Counter = Counter()
            for card in cards:
                if time.time() - card["last"] > 86400:
                    continue
                outlets = len([o for o in card["outlets"] if o != TICKER_NEWS])
                for t in card["tickers"]:
                    mentions[t] += outlets
            exclude = set(self.cfg["quotes"].get("watchlist", []))
            tcfg = self.cfg.get("trending", {})
            ranked = trending.rank(yahoo_list, mentions, exclude, tcfg.get("count", 10))

            for t in ranked[: tcfg.get("headlines_for_top", 6)]:
                try:
                    content = await trending.fetch_headlines(c, t["symbol"])
                    items = news.parse_feed(content, TICKER_NEWS, topics)
                    for i in items:
                        i["tickers"] = sorted(set(i["tickers"]) | {t["symbol"]})
                    added += self.store.add_news(items)
                except Exception as e:  # noqa: BLE001
                    errors[f"headlines:{t['symbol']}"] = str(e)[:200]
            for t in ranked:
                top = next((card for card in cards if t["symbol"] in card["tickers"]), None)
                t["headline"] = top["title"] if top else None
                t["story_id"] = top["id"] if top else None
                t["outlets"] = len(top["outlets"]) if top else 0
            if ranked or not self.store.get("trending"):
                self.store.put("trending", ranked)

        self.store.prune_news(ncfg.get("keep_days", 7), ncfg.get("max_items", 300))
        if errors and len(errors) >= len(ncfg.get("feeds", [])):
            self._fail("news", f"all feeds failed: {errors}")
        else:
            self._ok("news", added=added, errors=errors)

    # calendar ----------------------------------------------------------------
    async def refresh_calendar(self) -> None:
        ccfg = self.cfg["calendar"]
        events = calendar.fomc_events(ccfg.get("fomc", []))
        errors = {}
        async with net.client() as c:
            for feed in ccfg.get("ics_feeds", []):
                try:
                    events += await calendar.fetch_ics(c, feed, ccfg.get("keywords", []))
                except Exception as e:  # noqa: BLE001
                    errors[feed["name"]] = str(e)[:200]
        self.store.put("calendar", calendar.upcoming(events, dt.datetime.now(ET).date()))
        self._ok("calendar", errors=errors) if not errors else self._fail("calendar", str(errors))

    # live video (on demand, cached 5 minutes) --------------------------------
    async def live_stream(self, name: str) -> dict:
        ch = next((x for x in self.cfg.get("live", []) if x["name"] == name), None)
        if not ch:
            raise KeyError(name)
        if ch.get("url"):
            return {"name": name, "kind": "link", "url": ch["url"]}
        hit = self._live_cache.get(name)
        if hit and time.time() - hit[0] < 300:
            return hit[1]
        handle = ch["youtube"]
        page = f"https://www.youtube.com/{handle}/live"
        try:
            async with net.client() as c:
                info = await live.resolve(c, handle)
        except Exception as e:  # noqa: BLE001
            info = {"video_id": None, "live": False, "channel_id": ch.get("channel_id"), "error": str(e)[:200]}
        if info.get("video_id"):
            res = {"name": name, "kind": "youtube", "video_id": info["video_id"], "live": info["live"],
                   "embeddable": info.get("embeddable"), "url": page}
            if info.get("embeddable") is False:
                res["kind"] = "link"  # the channel blocks playback on other sites
        elif info.get("channel_id") or ch.get("channel_id"):
            res = {"name": name, "kind": "youtube_channel", "channel_id": info.get("channel_id") or ch["channel_id"], "url": page}
        else:
            res = {"name": name, "kind": "link", "url": page, "error": info.get("error")}
        self._live_cache[name] = (time.time(), res)
        return res

    # scheduler ---------------------------------------------------------------
    async def run_forever(self) -> None:
        r = self.cfg["refresh"]

        async def loop(fn, interval_fn, first_delay: float = 0):
            await asyncio.sleep(first_delay)
            while True:
                try:
                    await fn()
                except Exception as e:  # noqa: BLE001
                    self._fail(fn.__name__, e)
                await asyncio.sleep(interval_fn())

        def quote_interval():
            return r.get("quotes_market_hours", 60) if market_session() != "closed" else r.get("quotes_off_hours", 900)

        await asyncio.gather(
            loop(self.refresh_news, lambda: r.get("news", 300)),
            loop(self.refresh_quotes, quote_interval, first_delay=3),  # after trending is known
            loop(self.refresh_macro, lambda: r.get("macro", 21600)),
            loop(self.refresh_calendar, lambda: r.get("calendar", 43200)),
        )

    async def run_once(self) -> None:
        await self.refresh_news()
        await asyncio.gather(self.refresh_quotes(), self.refresh_macro(), self.refresh_calendar())
