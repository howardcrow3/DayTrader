"""Downloads history into the store and loads it back as price panels.

Layout in the store (and in S3):
  universe/assets.parquet               Alpaca assets, active and inactive
  bars/alpaca/<year>/p<nnnn>.parquet    adjusted daily bars, 1,000 symbols a part
  bars/alpaca/<year>/u<yyyymmdd>.parquet recent days added by `update`
  bars/alpaca/<year>/_done.json         the year's parts are complete
  bars/dolthub/fill.parquet             unadjusted bars for symbols Alpaca lacks
  events/insider_buys/<y>q<q>.parquet   SEC Form 4 open-market purchases

Parts keep memory flat on a small server: a part is fetched, written and freed
before the next one starts. Later files win when a (symbol, date) repeats.
"""
from __future__ import annotations

import datetime as dt
import logging
import time

import pandas as pd

from .sources import alpaca_bars, dolthub, sec_form345, tiingo_daily
from .store import Store

log = logging.getLogger("lab.data")
CHUNK = 100           # symbols per Alpaca request
PART_SYMBOLS = 1000   # symbols per stored part
# Listed US exchanges; most of Alpaca's 33k assets are OTC names we don't test.
EXCHANGES = {"NYSE", "NASDAQ", "ARCA", "NYSEARCA", "AMEX", "BATS"}


def compact(df: pd.DataFrame) -> pd.DataFrame:
    """float32 prices and categorical symbols: about a third of the memory."""
    out = df.copy()
    for c in ("open", "high", "low", "close", "volume"):
        if c in out.columns:
            out[c] = out[c].astype("float32")
    out["symbol"] = out["symbol"].astype("category")
    return out


def listed(assets: pd.DataFrame) -> list[str]:
    return sorted(assets.loc[assets["exchange"].isin(EXCHANGES), "symbol"])


def refresh_assets(store: Store, client: alpaca_bars.Client) -> pd.DataFrame:
    assets = pd.concat([client.assets("active"), client.assets("inactive")], ignore_index=True)
    assets = assets.drop_duplicates("symbol", keep="first")
    store.put_frame("universe/assets.parquet", assets)
    return assets


def bar_keys(store: Store, year: int) -> list[str]:
    return [k for k in store.keys(f"bars/alpaca/{year}/") if k.endswith(".parquet")]


def write_part(store: Store, year: int, name: str, df: pd.DataFrame) -> None:
    store.put_frame(f"bars/alpaca/{year}/{name}.parquet", compact(df.sort_values(["symbol", "date"])))


def backfill(store: Store, client: alpaca_bars.Client, start: str, today: dt.date | None = None) -> list[int]:
    """Parts of 1,000 symbols per year; finished parts and years are skipped, so a cut-off run resumes."""
    today = today or dt.date.today()
    assets = store.get_frame("universe/assets.parquet")
    if assets is None:
        assets = refresh_assets(store, client)
    symbols = listed(assets)
    done = []
    for year in range(int(start[:4]), today.year + 1):
        if store.exists(f"bars/alpaca/{year}/_done.json"):
            continue
        y_start = max(start, f"{year}-01-01")
        y_end = min(f"{year}-12-31", (today - dt.timedelta(days=1)).isoformat())
        if y_start > y_end:
            continue
        have = set(bar_keys(store, year))
        for n, i in enumerate(range(0, len(symbols), PART_SYMBOLS)):
            key = f"bars/alpaca/{year}/p{n:04d}.parquet"
            if key in have:
                continue
            group = symbols[i:i + PART_SYMBOLS]
            frames = [client.bars(group[j:j + CHUNK], y_start, y_end) for j in range(0, len(group), CHUNK)]
            df = pd.concat(frames, ignore_index=True)
            del frames
            write_part(store, year, f"p{n:04d}", df)
            log.info("alpaca %s: part %d, %d/%d symbols, %d rows", year, n, i + len(group), len(symbols), len(df))
            del df
        store.put_json(f"bars/alpaca/{year}/_done.json", {"symbols": len(symbols), "through": y_end})
        done.append(year)
    return done


def update_recent(store: Store, client: alpaca_bars.Client, days: int = 10, today: dt.date | None = None) -> int:
    """Fetch the last few days for active listed symbols as a new small part."""
    today = today or dt.date.today()
    assets = refresh_assets(store, client)
    symbols = listed(assets[assets["status"] == "active"])
    start = (today - dt.timedelta(days=days)).isoformat()
    end = (today - dt.timedelta(days=1)).isoformat()
    fresh = pd.concat([client.bars(symbols[i:i + CHUNK], start, end) for i in range(0, len(symbols), CHUNK)],
                      ignore_index=True)
    for year, part in fresh.groupby(fresh["date"].str[:4]):
        write_part(store, int(year), f"u{today:%Y%m%d}", part)
    return len(fresh)


def read_bars(store: Store, years: range, symbols: list[str] | None,
              columns: list[str] | None = None) -> pd.DataFrame:
    """One part at a time, filtered as it is read; later parts win on repeats."""
    parts = []
    wanted = set(symbols) if symbols is not None else None
    for year in years:
        for key in sorted(bar_keys(store, year)):
            df = store.get_frame(key, columns)
            if df is None:
                continue
            df["symbol"] = df["symbol"].astype(str)
            parts.append(df if wanted is None else df[df["symbol"].isin(wanted)])
    if not parts:
        return pd.DataFrame(columns=columns or alpaca_bars.COLUMNS)
    out = pd.concat(parts, ignore_index=True)
    if "date" in out.columns:
        out = out.drop_duplicates(["symbol", "date"], keep="last")
    return out


def stored_years(store: Store) -> range:
    years = sorted({int(k.split("/")[2]) for k in store.keys("bars/alpaca/") if k.count("/") >= 3
                    and k.split("/")[2].isdigit()})
    return range(years[0], years[-1] + 1) if years else range(0)


def alpaca_symbols(store: Store) -> set[str]:
    return set(read_bars(store, stored_years(store), None, ["symbol"])["symbol"].unique())


def fill_delisted(store: Store, symbols: list[str], db: str, start: str = "2016-01-01",
                  max_symbols: int = 25, tiingo_token: str | None = None, tiingo_budget: int = 200,
                  tiingo_per_hour: int = 20, tiingo_per_day: int = 300,
                  today: dt.date | None = None, now: float | None = None) -> pd.DataFrame:
    """Adds bars for symbols Alpaca has none for (mostly delisted names).

    Tiingo first (adjusted prices, keeps delisted tickers) while this month's
    budget of distinct tickers lasts, DoltHub after that. At most max_symbols
    a run, and Tiingo calls stay under tiingo_per_hour and tiingo_per_day
    (the dashboard shares the key's 50/hour and 1,000/day): when either cap
    is reached the run stops and the rest waits for the next one. Progress is saved after every symbol; a symbol both sources fail
    on is skipped this run and tried again the next. All fills share
    bars/dolthub/fill.parquet (the key predates Tiingo), which load_panel reads.
    """
    have = alpaca_symbols(store)
    fill = store.get_frame("bars/dolthub/fill.parquet")
    if fill is None:
        fill = pd.DataFrame(columns=alpaca_bars.COLUMNS)
    tried = store.get_json("bars/dolthub/empty.json") or []  # no source has rows for these
    month = (today or dt.date.today()).strftime("%Y-%m")
    usage = store.get_json("bars/tiingo/usage.json") or {}
    used = usage.get(month, [])
    now = time.time() if now is None else now
    calls = [t for t in usage.get("calls", []) if t > now - 86400]  # epoch seconds of Tiingo calls, last 24h
    todo = [s for s in symbols if s not in have and s not in set(fill["symbol"]) and s not in tried]
    dolt_failures = 0
    for sym in todo[:max_symbols]:
        df = None
        if tiingo_token and (sym in used or len(used) < tiingo_budget):
            if len(calls) >= tiingo_per_day or sum(t > now - 3600 for t in calls) >= tiingo_per_hour:
                log.info("tiingo: rate cap reached (%d/hour, %d/day); the rest waits for the next run",
                         tiingo_per_hour, tiingo_per_day)
                break
            df = tiingo_daily.bars(sym, tiingo_token, start)
            calls.append(now)
            if sym not in used:
                used.append(sym)
            usage[month], usage["calls"] = used, calls
            store.put_json("bars/tiingo/usage.json", usage)
            if df is not None and not len(df):
                log.info("tiingo %s: no rows", sym)
            if df is not None and len(df):
                log.info("tiingo %s: %d rows", sym, len(df))
        if df is None or not len(df):
            dolt = dolthub.bars(sym, db, start) if dolt_failures < 2 else None
            if dolt is None:
                if dolt_failures < 2:
                    dolt_failures += 1
                    if dolt_failures == 2:
                        log.warning("dolthub: not asking again this run after 2 failed symbols")
                continue  # only mark a symbol empty once both sources have answered
            log.info("dolthub %s: %d rows", sym, len(dolt))
            df = dolt
        if len(df):
            fill = pd.concat([fill, df], ignore_index=True)
            store.put_frame("bars/dolthub/fill.parquet", fill)
        else:
            tried.append(sym)
            store.put_json("bars/dolthub/empty.json", tried)
    if len(todo) > max_symbols:
        log.info("fill: %d symbols left for later runs", len(todo) - max_symbols)
    return fill


fill_from_dolthub = fill_delisted  # old name


def coverage(store: Store, symbols: list[str]) -> pd.DataFrame:
    """For each symbol: rows, first and last date, per source."""
    rows = []
    fill = store.get_frame("bars/dolthub/fill.parquet")
    frames = {"alpaca": read_bars(store, stored_years(store), symbols, ["date", "symbol"]),
              "fill": fill[fill["symbol"].isin(symbols)] if fill is not None
              else pd.DataFrame(columns=["symbol", "date"])}
    for source, df in frames.items():
        for sym in symbols:
            d = df[df["symbol"] == sym]["date"]
            rows.append({"symbol": sym, "source": source, "rows": len(d),
                         "first": d.min() if len(d) else None, "last": d.max() if len(d) else None})
    return pd.DataFrame(rows)


def load_insider_events(store: Store) -> pd.DataFrame:
    parts = [store.get_frame(k) for k in store.keys("events/insider_buys/")]
    parts = [p for p in parts if p is not None]
    if not parts:
        return pd.DataFrame(columns=["accession", "filed", "trade_date", "symbol", "value", "owner", "role", "top_role"])
    return pd.concat(parts, ignore_index=True).drop_duplicates("accession")


def update_insider_events(store: Store, user_agent: str, start_year: int, min_value: float = 0.0,
                          today: dt.date | None = None) -> list[str]:
    if not user_agent:
        raise SystemExit("Set SEC_USER_AGENT to your name and email.")
    today = pd.Timestamp(today or dt.date.today())
    added = []
    for y, q in sec_form345.quarters(start_year, today):
        key = f"events/insider_buys/{y}q{q}.parquet"
        if store.exists(key):
            continue
        data = sec_form345.download(y, q, user_agent)
        if data is None:
            log.info("SEC %sq%s not published yet", y, q)
            continue
        store.put_frame(key, sec_form345.parse_zip(data, min_value))
        added.append(key)
    return added


def load_panel(store: Store, symbols: list[str] | None, start: str, end: str | None = None) -> dict[str, pd.DataFrame]:
    """Close and open panels (date x symbol), float32, built a year at a time to keep memory low.

    Alpaca first; DoltHub only for symbols Alpaca lacks.
    """
    end = end or dt.date.today().isoformat()
    fill = store.get_frame("bars/dolthub/fill.parquet")
    cols = ["date", "symbol", "open", "close"]
    years = range(int(start[:4]), int(end[:4]) + 1)
    have: set[str] = set()
    pieces: dict[str, list[pd.DataFrame]] = {"close": [], "open": []}

    def add(bars: pd.DataFrame) -> None:
        bars = bars[(bars["date"] >= start) & (bars["date"] <= end)]
        if bars.empty:
            return
        bars = bars.assign(date=pd.to_datetime(bars["date"]))
        for f in pieces:
            pieces[f].append(bars.pivot_table(index="date", columns="symbol", values=f, aggfunc="last",
                                              observed=True).astype("float32"))

    for year in years:
        bars = read_bars(store, range(year, year + 1), symbols, cols)
        have.update(bars["symbol"].unique())
        add(bars)
        del bars
    if fill is not None and len(fill):
        missing = set(fill["symbol"]) - have
        if symbols is not None:
            missing &= set(symbols)
        if missing:
            add(fill.loc[fill["symbol"].isin(missing), cols])
    out = {}
    for f, parts in pieces.items():
        if not parts:
            out[f] = pd.DataFrame(dtype="float32")
            continue
        panel = pd.concat(parts, axis=0)
        out[f] = panel.groupby(level=0).last().sort_index()  # a date can appear in an Alpaca and a DoltHub piece
    return out
