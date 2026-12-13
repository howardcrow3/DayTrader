"""Downloads history into the store and loads it back as price panels.

Layout in the store (and in S3):
  universe/assets.parquet            Alpaca assets, active and inactive
  bars/alpaca/<year>.parquet         adjusted daily bars, every symbol
  bars/dolthub/fill.parquet          unadjusted bars for symbols Alpaca lacks
  events/insider_buys/<y>q<q>.parquet SEC Form 4 open-market purchases
"""
from __future__ import annotations

import datetime as dt
import logging

import pandas as pd

from .sources import alpaca_bars, dolthub, sec_form345
from .store import Store

log = logging.getLogger("lab.data")
CHUNK = 100


def _year_key(year: int) -> str:
    return f"bars/alpaca/{year}.parquet"


def refresh_assets(store: Store, client: alpaca_bars.Client) -> pd.DataFrame:
    assets = pd.concat([client.assets("active"), client.assets("inactive")], ignore_index=True)
    assets = assets.drop_duplicates("symbol", keep="first")
    store.put_frame("universe/assets.parquet", assets)
    return assets


def backfill(store: Store, client: alpaca_bars.Client, start: str, today: dt.date | None = None,
             redo_current: bool = True) -> list[int]:
    """One file per year; finished years are skipped, so a cut-off run resumes."""
    today = today or dt.date.today()
    assets = store.get_frame("universe/assets.parquet")
    if assets is None:
        assets = refresh_assets(store, client)
    symbols = sorted(assets["symbol"])
    done = []
    for year in range(int(start[:4]), today.year + 1):
        current = year == today.year
        if store.exists(_year_key(year)) and not (current and redo_current):
            continue
        y_start = max(start, f"{year}-01-01")
        y_end = min(f"{year}-12-31", (today - dt.timedelta(days=1)).isoformat())
        if y_start > y_end:
            continue
        frames = []
        for i in range(0, len(symbols), CHUNK):
            frames.append(client.bars(symbols[i:i + CHUNK], y_start, y_end))
            log.info("alpaca %s: %d/%d symbols", year, min(i + CHUNK, len(symbols)), len(symbols))
        df = pd.concat(frames, ignore_index=True).sort_values(["symbol", "date"])
        store.put_frame(_year_key(year), df)
        done.append(year)
    return done


def update_recent(store: Store, client: alpaca_bars.Client, days: int = 10, today: dt.date | None = None) -> int:
    """Re-fetch the last few days for active symbols and merge into this year's file."""
    today = today or dt.date.today()
    assets = refresh_assets(store, client)
    symbols = sorted(assets.loc[assets["status"] == "active", "symbol"])
    start = (today - dt.timedelta(days=days)).isoformat()
    end = (today - dt.timedelta(days=1)).isoformat()
    fresh = pd.concat([client.bars(symbols[i:i + CHUNK], start, end) for i in range(0, len(symbols), CHUNK)],
                      ignore_index=True)
    for year, part in fresh.groupby(fresh["date"].str[:4]):
        old = store.get_frame(_year_key(int(year)))
        merged = pd.concat([old, part]) if old is not None else part
        merged = merged.drop_duplicates(["symbol", "date"], keep="last").sort_values(["symbol", "date"])
        store.put_frame(_year_key(int(year)), merged)
    return len(fresh)


def alpaca_symbols(store: Store) -> set[str]:
    seen: set[str] = set()
    for key in store.keys("bars/alpaca/"):
        df = store.get_frame(key)
        if df is not None:
            seen.update(df["symbol"].unique())
    return seen


def fill_from_dolthub(store: Store, symbols: list[str], db: str) -> pd.DataFrame:
    """Adds DoltHub bars for the given symbols when Alpaca has none."""
    have = alpaca_symbols(store)
    fill = store.get_frame("bars/dolthub/fill.parquet")
    filled = set(fill["symbol"].unique()) if fill is not None else set()
    frames = [fill] if fill is not None else []
    for sym in symbols:
        if sym in have or sym in filled:
            continue
        df = dolthub.bars(sym, db)
        log.info("dolthub %s: %d rows", sym, len(df))
        if len(df):
            frames.append(df)
    out = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=alpaca_bars.COLUMNS)
    store.put_frame("bars/dolthub/fill.parquet", out)
    return out


def coverage(store: Store, symbols: list[str]) -> pd.DataFrame:
    """For each symbol: rows, first and last date, per source."""
    rows = []
    frames = {"alpaca": [store.get_frame(k) for k in store.keys("bars/alpaca/")],
              "dolthub": [store.get_frame("bars/dolthub/fill.parquet")]}
    for source, parts in frames.items():
        parts = [p[p["symbol"].isin(symbols)] for p in parts if p is not None]
        df = pd.concat(parts) if parts else pd.DataFrame(columns=["symbol", "date"])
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
    """Close and open panels (date x symbol). Alpaca first; DoltHub only for symbols Alpaca lacks."""
    end = end or dt.date.today().isoformat()
    parts = []
    for year in range(int(start[:4]), int(end[:4]) + 1):
        df = store.get_frame(_year_key(year))
        if df is not None:
            parts.append(df if symbols is None else df[df["symbol"].isin(symbols)])
    bars = pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=alpaca_bars.COLUMNS)
    fill = store.get_frame("bars/dolthub/fill.parquet")
    if fill is not None and len(fill):
        missing = set(fill["symbol"]) - set(bars["symbol"])
        if symbols is not None:
            missing &= set(symbols)
        bars = pd.concat([bars, fill[fill["symbol"].isin(missing)]], ignore_index=True)
    bars = bars[(bars["date"] >= start) & (bars["date"] <= end)]
    bars = bars.assign(date=pd.to_datetime(bars["date"]))
    return {f: bars.pivot_table(index="date", columns="symbol", values=f, aggfunc="last").sort_index()
            for f in ("close", "open")}
