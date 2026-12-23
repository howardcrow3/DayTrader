"""Background jobs that pull data from the sources into the cache."""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import os
import re
import time
from collections import Counter
from pathlib import Path
from zoneinfo import ZoneInfo

from . import heal, monitors, newsintel, net
from .db import Store
from . import insiders, intel, stories
from .sources import alpaca, calendar, tiingo, congress, fred, live, news, polymarket, sec, trending, yahoo

log = logging.getLogger("dashboard.refresh")
ET = ZoneInfo("America/New_York")
ROOT = Path(__file__).resolve().parent.parent

MACRO_START = "2000-01-01"
TICKER_NEWS = stories.TICKER_NEWS  # per-stock headlines; not counted as mentions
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


def congress_over(trades: list[dict], minimum: float) -> list[dict]:
    """Trades whose reported range starts above `minimum` ($50,001 - $100,000 counts as over $50K)."""
    return [t for t in trades if (t.get("amount_low") or 0) > minimum]


class Refresher:
    def __init__(self, cfg: dict, store: Store):
        self.cfg = cfg
        self.store = store
        self.status: dict[str, dict] = {}
        self._quotes_ran = False
        self._partial = 0
        self._live_cache: dict[str, tuple[float, dict]] = {}
        self.sec_pacer = sec.Pacer(cfg.get("insiders", {}).get("sec_requests_per_second", 5))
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
        msg = re.sub(r"(?i)(apikey|api_key|token)=[^&\s'\"]+", r"\1=REDACTED", msg)  # errors reach the page and logs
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
        # QUOTES_PROVIDER in .env overrides config.toml (e.g. "tiingo" on a cloud server, where Yahoo refuses requests).
        provider = os.environ.get("QUOTES_PROVIDER") or self.cfg["quotes"].get("watchlist_provider", "yahoo")
        trend = self.trending_symbols()

        yahoo_syms = [m["symbol"] for m in markets] + [s["symbol"] for s in sectors]
        watched = [s for s in monitors.symbols(self.store) if not s.startswith("^") and "=" not in s]   # monitors need quotes too
        shown = [s["symbol"] for s in self.cfg.get("economy", {}).get("stocks", [])]      # stocks on the Economy panel
        stock_syms = list(dict.fromkeys(watch + shown + trend + watched))
        key, secret = os.environ.get("ALPACA_KEY_ID"), os.environ.get("ALPACA_SECRET_KEY")
        tiingo_key = os.environ.get("TIINGO_API_KEY")
        use_alpaca = provider == "alpaca" and key and secret
        use_tiingo = provider == "tiingo" and bool(tiingo_key)
        if use_tiingo:
            # Sector ETFs are stocks to Tiingo; only indices/futures/crypto stay on Yahoo (FRED covers indices).
            extra = intel.extra_symbols(self.cfg)  # commodity and Bitcoin ETFs for the gauge panels
            stock_syms = list(dict.fromkeys([s["symbol"] for s in sectors] + extra + stock_syms))
            yahoo_syms = [m["symbol"] for m in markets]
            cap = int(self.cfg["quotes"].get("tiingo_monthly_symbols", 450))
            stock_syms, budget = tiingo.within_symbol_budget(
                self.store.get("tiingo_symbols", {}), stock_syms, watch + shown + [s["symbol"] for s in sectors] + extra, cap)
            self.store.put("tiingo_symbols", budget)
        elif not use_alpaca:
            yahoo_syms += stock_syms

        # A restart must not spend a quote call when the stored quotes are only minutes old: the free
        # Tiingo plan allows 50 calls an hour and a night of deploys used them all up.
        age = time.time() - (self.store.updated_at("quotes") or 0)
        if not self._quotes_ran and age < float(os.environ.get("QUOTES_REUSE_SECONDS", 300)) and self.store.get("quotes"):
            self._quotes_ran = True
            log.info("quotes: reusing stored quotes from %.0f s ago", age)
            return
        self._quotes_ran = True

        errors: dict = {}
        quotes: dict = {}
        async with net.client() as c:
            q, e = await yahoo.fetch_quotes(c, list(dict.fromkeys(yahoo_syms)))
            quotes.update(q)
            errors.update(e)
            if use_tiingo and stock_syms:
                try:
                    q, e = await tiingo.fetch_quotes(c, stock_syms, tiingo_key)
                    quotes.update(q)
                    errors.update(e)
                except Exception as ex:  # noqa: BLE001
                    errors["tiingo"] = str(ex)[:200]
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
        # A provider that refuses the whole request (rate limit, outage) reports one error, not one per
        # symbol: keep every quote it would have refreshed, marked stale, so the page does not empty.
        if any(k in errors for k in ("tiingo", "alpaca")):
            for sym in stock_syms:
                if sym in old and sym not in quotes:
                    quotes[sym] = {**old[sym], "stale": True}
        self.store.put("quotes", quotes)
        try:
            newsintel.record_trail(self.store, quotes, time.time())
        except Exception:  # noqa: BLE001 - price samples are a nicety; quotes must still land
            log.exception("could not record price samples")
        # A strip symbol Yahoo refused is not a fault when FRED already fills its tile: report it as covered.
        fallback = self.store.get("market_fallback", {})
        proxy = {m["symbol"]: m["proxy"] for m in markets if m.get("proxy")}
        covered = sorted(s for s in errors if s in fallback or (quotes.get(proxy.get(s)) and not quotes[proxy[s]].get("stale")))
        if errors and len(errors) >= len(set(yahoo_syms + stock_syms)):
            self._fail("quotes", f"all quote requests failed, e.g. {next(iter(errors.values()))}")
        else:
            self._ok("quotes", count=len(quotes), errors={s: e for s, e in errors.items() if s not in covered}, covered=covered)

    # market fallback from FRED (end of day) ----------------------------------
    async def refresh_market_fallback(self) -> None:
        start = (dt.date.today() - dt.timedelta(days=MARKET_FRED_START_DAYS)).isoformat()
        out = {}
        async with net.client(timeout=90) as c:  # FRED can take 10-20s from cloud servers
            for m in self.cfg["markets"]:
                source = "fred" if m.get("fred") else None
                if not source:
                    continue
                try:
                    obs = await fred.fetch_series(c, m["fred"], start)
                    if len(obs) >= 2:
                        (d0, prev), (d1, last) = obs[-2], obs[-1]
                        out[m["symbol"]] = {
                            "symbol": m["symbol"], "price": last, "prev_close": prev,
                            "change": last - prev, "change_pct": (last - prev) / prev * 100 if prev else None,
                            "time": dt.datetime.fromisoformat(d1).replace(hour=16, tzinfo=ET).timestamp(),
                            "points": [], "source": source, "delayed": True, "as_of": d1,
                        }
                except Exception as e:  # noqa: BLE001
                    log.info("%s fallback %s: %s: %s", source, m.get(source), type(e).__name__, e)
        if out:
            self.store.put("market_fallback", out)

    # macro -----------------------------------------------------------------
    async def refresh_macro(self) -> None:
        cards, errors = [], {}
        async with net.client(timeout=90) as c:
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
    async def ticker_headlines(self, client, top: list[str], tcfg: dict, topics: dict, errors: dict) -> int:
        """Per-stock headlines for the top names in the news plus a few watchlist names in turn, from Google
        News search and Finnhub company news. Yahoo's own per-stock feed refuses cloud servers."""
        every = float(tcfg.get("headlines_every_minutes", 15)) * 60
        if time.time() - (self.store.get("headline_at") or 0) < every:      # a search per stock is a lot to ask every few minutes
            return 0
        self.store.put("headline_at", time.time())
        watch = self.cfg["quotes"].get("watchlist", [])
        n = int(tcfg.get("watchlist_per_run", 2))
        turn = self.store.get("headline_turn", 0)
        mine = [watch[(turn + i) % len(watch)] for i in range(min(n, len(watch)))] if watch else []
        if mine:
            self.store.put("headline_turn", (turn + n) % len(watch))
        symbols = [s for s in dict.fromkeys(top + mine) if not trending.NOT_A_STOCK.search(s)]
        names = {v: k for k, v in {**stories.COMPANIES, **self.cfg.get("stories", {}).get("companies", {})}.items()}   # ticker -> a name for it
        token, now, added = os.environ.get("FINNHUB_API_KEY"), time.time(), 0
        failed: dict[str, str] = {}
        for sym in symbols:
            if tcfg.get("google_news", True) and "google" not in failed:
                try:
                    raw = news.parse_feed(await trending.fetch_google_news(client, sym, names.get(sym)), stories.GOOGLE_NEWS, topics, now)
                    added += self.store.add_news(trending.tidy_google(raw, sym, now))
                except Exception as e:  # noqa: BLE001
                    failed["google"] = f"{type(e).__name__}: {e}"[:160]      # refused once: leave it alone until the next run
            if tcfg.get("finnhub_news", True) and token and "finnhub" not in failed:
                try:
                    rows = await trending.fetch_finnhub_news(client, sym, token, dt.date.today())
                    added += self.store.add_news(trending.parse_finnhub_news(rows, sym, stories.FINNHUB_NEWS, topics, now))
                except Exception as e:  # noqa: BLE001
                    failed["finnhub"] = re.sub(r"token=[^&\s'\"]+", "token=REDACTED", f"{type(e).__name__}: {e}")[:160]
        for k, v in failed.items():
            errors[f"headlines:{k}"] = v
        return added

    async def refresh_news(self) -> None:
        ncfg = self.cfg["news"]
        topics = ncfg.get("topics", {})
        added, errors = 0, {}
        sig = newsintel.feeds_signature(self.cfg)
        marker = self.store.get("news_feeds") or {}
        if marker.get("sig") != sig or "new_install" not in marker:
            # A longer feed list means more headlines an hour; remember when, so that is not read as a surge.
            # Seen live: the first version took "no marker yet" to mean a new install, so the day eight feeds
            # were added "World: 25 headlines, 10 times usual" topped the signals. A new install is one with no news.
            self.store.put("news_feeds", {"sig": sig, "at": time.time(), "new_install": not self.store.list_news(limit=1)})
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
            tcfg = self.cfg.get("trending", {})
            use_yahoo = os.environ.get("TRENDING_YAHOO", "").lower() in ("1", "true", "yes") or (
                tcfg.get("yahoo", False) and os.environ.get("TRENDING_YAHOO", "").lower() not in ("0", "false", "no"))
            yahoo_list = []
            if use_yahoo:
                try:
                    yahoo_list = await trending.fetch_trending(c)
                except Exception as e:  # noqa: BLE001
                    errors["trending"] = str(e)[:200]
            mentions: Counter = Counter()
            for sym, flag in self.store.get("insider_flags", {}).items():
                if flag["score"] >= self.cfg.get("insiders", {}).get("trending_score", 75):
                    mentions[sym] += 3  # strong insider or congress activity lifts a stock into the list
            for card in cards:
                if time.time() - card["last"] > 86400:
                    continue
                outlets = len([o for o in card["outlets"] if o not in stories.TICKER_FEEDS])
                for t in card["tickers"]:
                    mentions[t] += outlets
            exclude = set(self.cfg["quotes"].get("watchlist", []))
            ranked = trending.rank(yahoo_list, mentions, exclude, tcfg.get("count", 10))

            for t in ranked[: tcfg.get("headlines_for_top", 6) if use_yahoo else 0]:
                try:
                    content = await trending.fetch_headlines(c, t["symbol"])
                    items = news.parse_feed(content, TICKER_NEWS, topics)
                    for i in items:
                        i["tickers"] = sorted(set(i["tickers"]) | {t["symbol"]})
                    added += self.store.add_news(items)
                except Exception as e:  # noqa: BLE001
                    errors[f"headlines:{t['symbol']}"] = str(e)[:200]
            added += await self.ticker_headlines(c, [t["symbol"] for t in ranked[: tcfg.get("headlines_for_top", 6)]], tcfg, topics, errors)
            for t in ranked:
                top = next((card for card in cards if t["symbol"] in card["tickers"]), None)
                t["headline"] = top["title"] if top else None
                t["story_id"] = top["id"] if top else None
                t["outlets"] = len(top["outlets"]) if top else 0
            if ranked or not self.store.get("trending"):
                self.store.put("trending", ranked)

        self.store.prune_news(ncfg.get("keep_days", 7), ncfg.get("max_items", 300))
        self.rebuild_insiders()
        # Only the news feeds themselves decide this. Errors from the trending list and the per-stock
        # headline feeds (Yahoo, which refuses cloud servers) used to be counted too, so seven of those
        # marked news as failing while every real feed had answered.
        feed_names = [f["name"] for f in ncfg.get("feeds", [])]
        down = [n for n in feed_names if n in errors]
        if feed_names and len(down) == len(feed_names):
            self._fail("news", f"all feeds failed: {errors}")
        else:
            self._ok("news", added=added, errors=errors)

    # insider purchases (SEC Form 4) and congressional trades ------------------
    def news_tickers(self) -> set[str]:
        cutoff = time.time() - 86400
        tickers = {t for c in self.store.get("stories", []) if c["last"] > cutoff for t in c["tickers"]}
        return tickers | set(self.trending_symbols())

    def rebuild_insiders(self) -> None:
        icfg = self.cfg.get("insiders", {})
        news_t = self.news_tickers()
        buys = insiders.score_insiders(self.store.get("form4_buys", []), news_t, icfg.get("cluster_days", 14))
        strong_buys = {b["symbol"] for b in buys if b["score"] >= icfg.get("min_score", 50)}
        trades = insiders.score_congress(
            congress_over(self.store.get("congress_trades", []), icfg.get("congress_min_amount", 50_000)), self.store.get("committees", {}), self.store.get("sectors", {}),
            icfg.get("committee_sectors", {}), strong_buys, news_t, icfg.get("congress_cluster_days", 30))
        items = insiders.feed(buys, trades + self.store.get("whale_alerts", []), icfg.get("min_score", 50), icfg.get("max_items", 80),
                               icfg.get("min_items", 8))
        self.store.put("insiders", items)
        self.store.put("insider_flags", insiders.ticker_flags(items))

    async def _fill_sectors(self, client, ua: str | None, symbols: set[str], ciks: dict[str, int]) -> None:
        """SIC-based sector per ticker (for committee matching); a few new lookups per run."""
        sectors: dict = self.store.get("sectors", {})
        todo = [s for s in symbols if s not in sectors][:40]
        if not ua or not todo:
            return
        if not ciks:
            try:
                data = (await sec.get(client, self.sec_pacer, sec.TICKERS_URL, ua)).json()
                ciks.update(sec.parse_company_tickers(data))
                self.store.put("ticker_ciks", ciks)
            except Exception as e:  # noqa: BLE001
                log.info("company tickers: %s", e)
                return
        for sym in todo:
            cik = ciks.get(sym)
            if not cik:
                sectors[sym] = None
                continue
            try:
                sectors[sym] = sec.sic_sector(await sec.fetch_sic(client, self.sec_pacer, ua, cik))
            except Exception as e:  # noqa: BLE001
                log.info("SIC %s: %s", sym, e)
        self.store.put("sectors", sectors)

    async def refresh_form4(self) -> None:
        icfg = self.cfg.get("insiders", {})
        ua = os.environ.get("SEC_USER_AGENT")
        if not ua:
            self._fail("insiders", "Set SEC_USER_AGENT in .env (your name and email; the SEC requires it)")
            return
        seen = set(self.store.get("form4_seen", []))
        buys = self.store.get("form4_buys", [])
        known = {b["id"] for b in buys}
        min_value = icfg.get("min_value", 250_000)
        checked, errors = 0, 0
        async with net.client() as c:
            try:
                entries = await sec.fetch_new_filings(c, self.sec_pacer, ua, seen, icfg.get("feed_pages", 5))
            except Exception as ex:  # noqa: BLE001
                # EDGAR's latest-filings feed refuses or times out now and then. Keep the buys we
                # have, and only call the panel failing once it has gone a few runs without the feed.
                feed_errors = self.store.get("form4_feed_errors", 0) + 1
                self.store.put("form4_feed_errors", feed_errors)
                log.info("form 4 feed (%d in a row): %s", feed_errors, ex)
                if feed_errors >= icfg.get("feed_errors_before_failing", 3):
                    self._fail("insiders", f"SEC Form 4 feed: {type(ex).__name__}: {ex}")
                return
            self.store.put("form4_feed_errors", 0)
            for e in entries[: icfg.get("max_filings_per_run", 300)]:
                try:
                    buy = await sec.fetch_buy(c, self.sec_pacer, ua, e, min_value)
                    if buy and buy["id"] not in known:
                        buys.append(buy)
                        known.add(buy["id"])
                    seen.add(e["accession"])
                    checked += 1
                except Exception as ex:  # noqa: BLE001
                    errors += 1
                    log.info("form 4 %s: %s", e["accession"], ex)
            cutoff = (dt.date.today() - dt.timedelta(days=icfg.get("keep_days", 30))).isoformat()
            buys = [b for b in buys if b["filed"] >= cutoff]
            self.store.put("form4_buys", buys)
            self.store.put("form4_seen", list(seen)[-8000:])
            await self._fill_sectors(c, ua, {b["symbol"] for b in buys}, self.store.get("ticker_ciks", {}))
        self.rebuild_insiders()
        if errors and not checked:
            self._fail("insiders", f"{errors} Form 4 filings failed to load")
        else:
            self._ok("insiders", checked=checked, buys=len(buys))

    async def refresh_congress(self) -> None:
        icfg = self.cfg.get("insiders", {})
        key = os.environ.get("FMP_API_KEY")
        eq_key = os.environ.get("EQUIBLES_API_KEY")
        if not key and not eq_key:
            self._fail("congress", "Set EQUIBLES_API_KEY (free) or FMP_API_KEY (paid plan) in .env to load House and Senate trades")
            return
        trades = {t["id"]: t for t in self.store.get("congress_trades", [])}
        errors = {}
        async with net.client(timeout=60) as c:
            if eq_key:  # Equibles' free plan covers congress trades; FMP's free plan does not
                # 100 calls a day and ~22 a run: a restart within 6 hours reuses the last fetch.
                if time.time() - (self.store.updated_at("equibles_fetched") or 0) > 6 * 3600:
                    try:
                        rows = await congress.fetch_equibles(c, eq_key, self.cfg["quotes"].get("watchlist", []),
                                                             max_tickers=icfg.get("equibles_tickers", 20))
                        self.store.put("equibles_fetched", time.time())
                        for t in congress.parse_equibles(rows):
                            trades.setdefault(t["id"], t)
                    except Exception as e:  # noqa: BLE001
                        errors["House"] = errors["Senate"] = f"Equibles: {str(e)[:180]}"
                if time.time() - (self.store.updated_at("legislators") or 0) > 86400 or not self.store.get("legislators"):
                    try:
                        self.store.put("legislators", await congress.fetch_legislators(c))
                    except Exception as e:  # noqa: BLE001
                        errors["legislators"] = str(e)[:200]
                index = self.store.get("legislators", {})
                for t in trades.values():  # Equibles gives names; committees are keyed by bioguide id
                    if not t.get("bioguide"):
                        t["bioguide"] = congress.match_bioguide(t["who"], index)
            else:
                for endpoint, chamber in (("house-latest", "House"), ("senate-latest", "Senate")):
                    try:
                        rows = await congress.fetch_fmp(c, key, endpoint, icfg.get("congress_pages", 1))
                        for t in congress.parse_fmp(rows, chamber):
                            trades.setdefault(t["id"], t)
                    except Exception as e:  # noqa: BLE001
                        errors[chamber] = str(e)[:200]
            if time.time() - (self.store.updated_at("committees") or 0) > 86400 or not self.store.get("committees"):
                try:
                    self.store.put("committees", await congress.fetch_committees(c))
                except Exception as e:  # noqa: BLE001
                    errors["committees"] = str(e)[:200]
            cutoff = (dt.date.today() - dt.timedelta(days=icfg.get("congress_keep_days", 90))).isoformat()
            kept = [t for t in trades.values() if t["filed"] >= cutoff]
            self.store.put("congress_trades", kept)
            await self._fill_sectors(c, os.environ.get("SEC_USER_AGENT"), {t["symbol"] for t in kept},
                                     self.store.get("ticker_ciks", {}))
        self.rebuild_insiders()
        if len([k for k in errors if k not in ("committees", "legislators")]) == 2:
            self._fail("congress", str(errors))
        else:
            self._ok("congress", count=len(kept), errors=errors)

    async def refresh_whales(self) -> None:
        """Polymarket: top wallets by profit, and markets several of them buy together."""
        wcfg = self.cfg.get("whales", {})
        if not wcfg.get("enabled", True):
            return
        now = int(time.time())
        errors: dict = {}
        async with net.client() as c:
            wallets = self.store.get("whale_wallets", [])
            if not wallets or now - (self.store.updated_at("whale_wallets") or 0) > wcfg.get("leaderboard_hours", 6) * 3600:
                try:
                    wallets = await polymarket.fetch_leaderboard(c, wcfg.get("period", "month"), wcfg.get("wallets", 50))
                    self.store.put("whale_wallets", wallets)
                except Exception as e:  # noqa: BLE001
                    errors["leaderboard"] = str(e)[:200]
            if not wallets:
                self._fail("whales", f"no leaderboard: {errors}")
                return
            last = self.store.get("whale_polled", 0)
            since = max(last - 600, now - 86400)
            new, errs = await polymarket.fetch_all_buys(c, [w["wallet"] for w in wallets], since)
            errors.update(errs)
        keep = now - wcfg.get("keep_hours", 48) * 3600
        trades = {(t["tx"], t["wallet"], t["market"], t["outcome"], t["ts"]): t for t in self.store.get("whale_trades", [])}
        for t in new:
            trades[(t["tx"], t["wallet"], t["market"], t["outcome"], t["ts"])] = t
        # Sports, esports and entertainment bets are dropped here, old stored ones included: not what this page is for.
        kept = [t for t in trades.values() if t["ts"] >= keep and not polymarket.off_topic(t)]
        # Newest first, capped: 35,000 trades in one stored value was a lot for a small server to load every two minutes.
        kept = sorted(kept, key=lambda t: -t["ts"])[: int(wcfg.get("max_trades", 6000))]
        self.store.put("whale_trades", kept)
        self.store.put("whale_polled", now)
        alerts = polymarket.convergence(kept, {w["wallet"]: w for w in wallets}, wcfg.get("window_minutes", 15),
                                        wcfg.get("min_wallets", 3), wcfg.get("min_cash", 1000))
        self.store.put("whale_alerts", alerts)
        self.rebuild_insiders()
        if len(errs) >= len(wallets):
            self._fail("whales", f"all wallet requests failed, e.g. {next(iter(errs.values()))}")
        else:
            self._ok("whales", wallets=len(wallets), trades=len(kept), alerts=len(alerts), errors=len(errors))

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
                    # Some agencies refuse cloud servers (BLS answers 403): fall back to a saved copy of the schedule.
                    saved = ROOT / feed["fallback"] if feed.get("fallback") else None
                    if saved and saved.exists():
                        events += calendar.parse_ics(saved.read_text(), feed["name"], ccfg.get("keywords", []))
                        log.info("calendar %s: using saved schedule %s (%s)", feed["name"], feed["fallback"], e)
                    else:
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
        elif ch.get("video_id"):
            # Lookup failed (YouTube shows cloud servers a bot check): use the stream ID pinned in config.toml.
            res = {"name": name, "kind": "youtube", "video_id": ch["video_id"], "live": None, "embeddable": True,
                   "url": page, "pinned": True}
        elif info.get("channel_id") or ch.get("channel_id"):
            res = {"name": name, "kind": "youtube_channel", "channel_id": info.get("channel_id") or ch["channel_id"], "url": page}
        else:
            res = {"name": name, "kind": "link", "url": page, "error": info.get("error")}
        self._live_cache[name] = (time.time(), res)
        return res

    # scheduler ---------------------------------------------------------------
    # The status key each job reports under. A crash is filed under the same key, so the job's
    # next good run clears it. (Filed under the function name, "refresh_form4 failing" stayed in
    # the header until a restart, because good runs only ever wrote "insiders".)
    JOB_STATUS = {"refresh_news": "news", "refresh_form4": "insiders", "refresh_congress": "congress",
                  "refresh_whales": "whales", "refresh_quotes": "quotes", "refresh_macro": "macro",
                  "refresh_calendar": "calendar"}

    JOB_TIMEOUT = 1800  # a request that never returns must not stop a feed until the next restart
    PARTIAL_TRIES = 3   # quick retries for a run that got only some of its series

    def next_wait(self, fn, interval: float) -> float:
        """Seconds until a job's next run: its interval after a good run, sooner after a failed one."""
        name = fn.__name__
        st = self.status.get(self.JOB_STATUS.get(name, name)) or {}
        if name == "refresh_macro" and st.get("ok") and st.get("errors"):
            # Some series are missing. Try again soon, but not forever: one may have been discontinued.
            self._partial += 1
            if self._partial <= self.PARTIAL_TRIES:
                return heal.wait(self._partial, interval)
            return interval
        if name == "refresh_macro" and st.get("ok"):
            self._partial = 0
        if st.get("ok") is not False or name == "refresh_quotes":   # quotes already run often, on a counted plan
            return interval
        floor = 0
        if name == "refresh_congress":      # both sources count calls: Equibles 100 a day at about 22 a run
            floor = 6 * 3600 if os.environ.get("EQUIBLES_API_KEY") else 3600
        fails = (st.get("fails") or 0) + 1
        delay = heal.wait(fails, interval, st.get("error"), floor)
        st.update(fails=fails, failing_since=st.get("failing_since") or time.time(), retry_at=time.time() + delay)
        self.store.put("status", self.status)
        return delay

    async def run_job(self, fn) -> None:
        name = fn.__name__
        try:
            with net.recording() as answers:
                await asyncio.wait_for(fn(), timeout=self.JOB_TIMEOUT)
        except asyncio.TimeoutError as e:
            self._fail(self.JOB_STATUS.get(name, name), str(e) or f"still running after {self.JOB_TIMEOUT // 60} minutes, so it was stopped")
        except Exception as e:  # noqa: BLE001
            self._fail(self.JOB_STATUS.get(name, name), e)
        else:
            self.status.pop(name, None)  # an old crash recorded under the function name
        key = self.JOB_STATUS.get(name, name)
        if (self.status.get(key) or {}).get("ok") is False:
            self.store.put(f"sample:{key}", net.describe(answers))

    async def run_forever(self) -> None:
        r = self.cfg["refresh"]

        async def loop(fn, interval_fn, first_delay: float = 0):
            await asyncio.sleep(first_delay)
            # Each feed is kept alive on its own: restarting them as a group would leave the old ones running too.
            await heal.keep_running(fn.__name__, lambda: forever(fn, interval_fn))

        async def forever(fn, interval_fn):
            while True:
                delay = interval_fn()
                try:
                    await self.run_job(fn)
                    delay = self.next_wait(fn, delay)
                except Exception:  # noqa: BLE001 - e.g. the database was locked; this feed must still run again
                    log.exception("%s could not be recorded", fn.__name__)
                await asyncio.sleep(delay)

        def quote_interval():
            if os.environ.get("QUOTES_INTERVAL"):  # .env override, seconds
                return max(30, int(os.environ["QUOTES_INTERVAL"]))
            return r.get("quotes_market_hours", 60) if market_session() != "closed" else r.get("quotes_off_hours", 900)

        def form4_interval():
            now = dt.datetime.now(ET)
            busy = now.weekday() < 5 and 6 <= now.hour < 22  # EDGAR accepts filings 6:00-22:00 ET
            return r.get("form4", 300) if busy else 3600

        await asyncio.gather(
            loop(self.refresh_news, lambda: r.get("news", 300)),
            loop(self.refresh_form4, form4_interval, first_delay=10),
            loop(self.refresh_congress,  # Equibles free plan: 100 calls a day, about 22 a run
                 lambda: 43200 if os.environ.get("EQUIBLES_API_KEY") else r.get("congress", 7200), first_delay=20),
            loop(self.refresh_whales, lambda: r.get("whales", 120), first_delay=15),
            loop(self.refresh_quotes, quote_interval, first_delay=3),  # after trending is known
            loop(self.refresh_macro, lambda: r.get("macro", 21600)),
            loop(self.refresh_calendar, lambda: r.get("calendar", 43200)),
        )

    async def run_once(self) -> None:
        await self.refresh_news()
        await asyncio.gather(self.refresh_quotes(), self.refresh_macro(), self.refresh_calendar(),
                             self.refresh_form4(), self.refresh_congress(), self.refresh_whales())
