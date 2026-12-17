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
import io
import logging
import time

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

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


ROOT = "bars/alpaca"   # the lake keeps unadjusted bars the same way under its own root (lake/bars.py)


def _kw(adjustment: str) -> dict:
    return {} if adjustment == "all" else {"adjustment": adjustment}


def bar_keys(store: Store, year: int, root: str = ROOT) -> list[str]:
    return [k for k in store.keys(f"{root}/{year}/") if k.endswith(".parquet")]


def write_part(store: Store, year: int, name: str, df: pd.DataFrame, root: str = ROOT) -> None:
    store.put_frame(f"{root}/{year}/{name}.parquet", compact(df.sort_values(["symbol", "date"])))


def backfill(store: Store, client: alpaca_bars.Client, start: str, today: dt.date | None = None,
             root: str = ROOT, adjustment: str = "all", assets: pd.DataFrame | None = None) -> list[int]:
    """Parts of 1,000 symbols per year; finished parts and years are skipped, so a cut-off run resumes."""
    today = today or dt.date.today()
    if assets is None:
        assets = store.get_frame("universe/assets.parquet")
    if assets is None:
        assets = refresh_assets(store, client)
    symbols = listed(assets)
    done = []
    for year in range(int(start[:4]), today.year + 1):
        if store.exists(f"{root}/{year}/_done.json"):
            continue
        y_start = max(start, f"{year}-01-01")
        y_end = min(f"{year}-12-31", (today - dt.timedelta(days=1)).isoformat())
        if y_start > y_end:
            continue
        have = set(bar_keys(store, year, root))
        for n, i in enumerate(range(0, len(symbols), PART_SYMBOLS)):
            key = f"{root}/{year}/p{n:04d}.parquet"
            if key in have:
                continue
            group = symbols[i:i + PART_SYMBOLS]
            frames = [client.bars(group[j:j + CHUNK], y_start, y_end, **_kw(adjustment))
                      for j in range(0, len(group), CHUNK)]
            df = pd.concat(frames, ignore_index=True)
            del frames
            write_part(store, year, f"p{n:04d}", df, root)
            log.info("alpaca %s: part %d, %d/%d symbols, %d rows", year, n, i + len(group), len(symbols), len(df))
            del df
        store.put_json(f"{root}/{year}/_done.json", {"symbols": len(symbols), "through": y_end})
        done.append(year)
    return done


def update_recent(store: Store, client: alpaca_bars.Client, days: int = 10, today: dt.date | None = None,
                  root: str = ROOT, adjustment: str = "all", assets: pd.DataFrame | None = None) -> int:
    """Fetch the last few days for active listed symbols as a new small part."""
    today = today or dt.date.today()
    if assets is None:
        assets = refresh_assets(store, client)
    symbols = listed(assets[assets["status"] == "active"])
    start = (today - dt.timedelta(days=days)).isoformat()
    end = (today - dt.timedelta(days=1)).isoformat()
    fresh = pd.concat([client.bars(symbols[i:i + CHUNK], start, end, **_kw(adjustment))
                       for i in range(0, len(symbols), CHUNK)], ignore_index=True)
    for year, part in fresh.groupby(fresh["date"].str[:4]):
        write_part(store, int(year), f"u{today:%Y%m%d}", part, root)
    return len(fresh)


def _read_part(store: Store, key: str, columns: list[str] | None, wanted: list[str] | None,
               dates: bool = False) -> pd.DataFrame | None:
    """One stored part, filtered by symbol inside pyarrow so unwanted rows never reach pandas.

    dates=True turns the date strings into datetime64 in arrow (8 bytes a row
    instead of a Python string each).
    """
    raw = store.get_bytes(key)
    if raw is None:
        return None
    filters = [("symbol", "in", wanted)] if wanted is not None else None
    table = pq.read_table(io.BytesIO(raw), columns=columns, filters=filters, use_threads=False)
    del raw
    if dates and "date" in table.column_names:
        i = table.column_names.index("date")
        table = table.set_column(i, "date", pc.strptime(table.column("date").cast(pa.string()),
                                                        format="%Y-%m-%d", unit="s"))
    df = table.replace_schema_metadata(None).to_pandas()  # no stored pandas dtypes: keep arrow's conversions
    del table
    if "symbol" in df.columns and df["symbol"].dtype != "category":
        df["symbol"] = df["symbol"].astype("category")
    return df


def read_bars(store: Store, years: range, symbols: list[str] | None,
              columns: list[str] | None = None, dates: bool = False) -> pd.DataFrame:
    """One part at a time, filtered as it is read; later parts win on repeats."""
    parts = []
    wanted = sorted(set(symbols)) if symbols is not None else None
    if wanted is not None and not wanted:
        return pd.DataFrame(columns=columns or alpaca_bars.COLUMNS)
    for year in years:
        for key in sorted(bar_keys(store, year)):
            df = _read_part(store, key, columns, wanted, dates)
            if df is not None and len(df):
                parts.append(df)
    if not parts:
        return pd.DataFrame(columns=columns or alpaca_bars.COLUMNS)
    if "symbol" in parts[0].columns:  # one shared category list, so concat keeps codes instead of strings
        cats = pd.api.types.union_categoricals([p["symbol"] for p in parts], ignore_order=True).categories
        for p in parts:
            p["symbol"] = p["symbol"].cat.set_categories(cats)
    out = pd.concat(parts, ignore_index=True)
    del parts
    if "date" in out.columns:
        out = out.drop_duplicates(["symbol", "date"], keep="last")
    return out


def stored_years(store: Store) -> range:
    years = sorted({int(k.split("/")[2]) for k in store.keys("bars/alpaca/") if k.count("/") >= 3
                    and k.split("/")[2].isdigit()})
    return range(years[0], years[-1] + 1) if years else range(0)


def alpaca_symbols(store: Store) -> set[str]:
    """Every symbol with stored bars, gathered part by part (never all rows at once)."""
    out: set[str] = set()
    for year in stored_years(store):
        for key in bar_keys(store, year):
            raw = store.get_bytes(key)
            if raw is not None:
                out.update(pq.read_table(io.BytesIO(raw), columns=["symbol"]).column("symbol")
                           .unique().cast(pa.string()).to_pylist())
    return out


TAIL_DAYS = 5          # trading days kept after a delisting: the first post-delisting prints show the crash
PENNY, PENNY_DAYS = 1.0, 30


def _delisted_on() -> dict[str, str]:
    import tomllib
    from .settings import LAB_DIR
    with open(LAB_DIR / "lab.toml", "rb") as f:
        return dict(tomllib.load(f).get("data", {}).get("delisted_on", {}))


def trim_fill(fill: pd.DataFrame, delisted_on: dict[str, str] | None = None) -> pd.DataFrame:
    """Cuts each filled symbol a few days after it left its exchange.

    Tiingo keeps quoting a failed company's shares on the OTC market for years
    (FRCB, SIVBQ), and those quotes aren't the listed stock a strategy could
    trade. A known delisting date wins; otherwise a stock that closed below $1
    for 30 trading days in a row and never recovered is taken as delisted at
    the end of that run (the exchanges' own rule). TAIL_DAYS rows past the cut
    are kept so the price a holder could actually get out at, the crash, is in
    the data: cutting at the last listed close would hide the loss.
    """
    if fill is None or fill.empty:
        return fill
    delisted_on = _delisted_on() if delisted_on is None else delisted_on
    out = []
    for sym, g in fill.groupby(fill["symbol"].astype(str), sort=False):
        g = g.sort_values("date")
        dates = g["date"].astype(str).to_numpy()
        cut = None
        if sym in delisted_on:
            cut = int(np.searchsorted(dates, str(delisted_on[sym])))
        else:
            low = (g["close"].to_numpy() < PENNY)
            if low.any() and low[-1]:
                start = len(low) - int(np.argmin(low[::-1])) if not low.all() else 0
                if len(low) - start >= PENNY_DAYS:
                    cut = start + PENNY_DAYS
        out.append(g if cut is None else g.iloc[:cut + TAIL_DAYS])
    return pd.concat(out, ignore_index=True)


def fill_delisted(store: Store, symbols: list[str], db: str, start: str = "2016-01-01",
                  max_symbols: int = 25, tiingo_token: str | None = None, tiingo_budget: int = 200,
                  tiingo_per_hour: int = 20, tiingo_per_day: int = 300,
                  aliases: dict[str, str] | None = None, today: dt.date | None = None, now: float | None = None) -> pd.DataFrame:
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
    # A failed company's ticker often changes before it delists (BBBY -> BBBYQ, FRC -> FRCB), and
    # Tiingo files its history under the last one. aliases maps our symbol to that ticker.
    aliases = aliases or {}
    todo = [s for s in symbols if s not in have and s not in set(fill["symbol"])
            and (s not in tried or (s in aliases and f"{s}>{aliases[s]}" not in tried))]
    dolt_failures = 0
    for sym in todo[:max_symbols]:
        df = None
        if tiingo_token and (sym in used or len(used) < tiingo_budget):
            if len(calls) >= tiingo_per_day or sum(t > now - 3600 for t in calls) >= tiingo_per_hour:
                log.info("tiingo: rate cap reached (%d/hour, %d/day); the rest waits for the next run",
                         tiingo_per_hour, tiingo_per_day)
                break
            df = tiingo_daily.bars(aliases.get(sym, sym), tiingo_token, start)
            if df is not None and len(df):
                df = df.assign(symbol=sym)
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
            fill = pd.concat([fill, trim_fill(df)], ignore_index=True)
            store.put_frame("bars/dolthub/fill.parquet", fill)
        else:
            tried.append(f"{sym}>{aliases[sym]}" if sym in aliases else sym)
            if sym not in tried:
                tried.append(sym)
            store.put_json("bars/dolthub/empty.json", tried)
    if len(todo) > max_symbols:
        log.info("fill: %d symbols left for later runs", len(todo) - max_symbols)
    return fill


fill_from_dolthub = fill_delisted  # old name


def coverage(store: Store, symbols: list[str]) -> pd.DataFrame:
    """For each symbol: rows, first and last date, per source."""
    rows = []
    fill = trim_fill(store.get_frame("bars/dolthub/fill.parquet"))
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


def load_panel(store: Store, symbols: list[str] | None, start: str, end: str | None = None,
               fields: tuple[str, ...] = ("close", "open")) -> dict[str, pd.DataFrame]:
    """Panels (date x symbol) of the given fields, float32, streamed a part at a time.

    The arrays are allocated once (every weekday x every symbol) and each
    stored part, filtered by symbol inside pyarrow, is written straight into
    them and dropped, so peak memory is the panels plus one part. Later parts
    win, as in read_bars. The delisted fill only covers symbols Alpaca lacks.
    """
    end = end or dt.date.today().isoformat()
    lo, hi = pd.Timestamp(start), pd.Timestamp(end)
    fields = list(fields)
    cols = ["date", "symbol", *fields]
    names = sorted(set(symbols if symbols is not None else alpaca_symbols(store)))
    col_pos = {c: i for i, c in enumerate(names)}
    days = pd.bdate_range(lo, hi)                     # every weekday; holidays stay empty and drop out
    arrays = {f: np.full((len(days), len(names)), np.nan, dtype=np.float32) for f in fields}

    def scatter(df: pd.DataFrame) -> None:
        if df is None or not len(df):
            return
        sym = df["symbol"].astype("category")
        pos = np.array([col_pos.get(str(c), -1) for c in sym.cat.categories], dtype=np.int64)
        pos = pos[sym.cat.codes.to_numpy()] if len(pos) else np.full(len(df), -1)
        when = pd.DatetimeIndex(pd.to_datetime(df["date"]))
        di = days.get_indexer(when)
        ok = (pos >= 0) & (di >= 0)
        for f in fields:
            arrays[f][di[ok], pos[ok]] = df[f].to_numpy(dtype=np.float32)[ok]

    if names:
        for year in range(lo.year, hi.year + 1):
            for key in sorted(bar_keys(store, year)):
                scatter(_read_part(store, key, cols, names, dates=True))
    have = ~np.isnan(arrays[fields[0]]).all(axis=0)
    fill = trim_fill(store.get_frame("bars/dolthub/fill.parquet"))  # config changes apply to stored rows too
    if fill is not None and len(fill):
        missing = [c for c in set(fill["symbol"].astype(str)) if c in col_pos and not have[col_pos[c]]]
        if missing:
            scatter(fill.loc[fill["symbol"].astype(str).isin(missing), cols])
    del fill
    rows = ~np.isnan(arrays[fields[0]]).all(axis=1)
    keep = ~np.isnan(arrays[fields[0]]).all(axis=0)  # symbols with no bars in the window drop out
    out = {}
    for f in fields:
        arr = arrays.pop(f)
        if not rows.all() or not keep.all():
            arr = arr[np.ix_(rows, keep)]
        out[f] = pd.DataFrame(arr, index=days[rows], columns=[n for n, k in zip(names, keep) if k], copy=False)
        del arr
    return out
