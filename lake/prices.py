"""Unadjusted daily bars per security, and split/dividend adjustment computed as of a date.

Vendors rewrite adjusted history after every split and dividend, so a stored adjusted price from
2019 changes in 2024: the past learns about the future. The lake stores bars as traded
(norm/bars_daily_raw, Alpaca adjustment=raw) and actions separately (norm/corporate_actions), and
adjusts at read time using only actions with ex_date <= the as-of date.

A daily bar for date d counts as known at that day's close.
"""
from __future__ import annotations

import pandas as pd

from lab import data as lab_data
from lab.store import Store

from . import master as master_mod

RAW_ROOT = "norm/bars_daily_raw"
ACTIONS = "norm/corporate_actions"
PRICE_COLS = ["open", "high", "low", "close"]
SPLITS = {"forward_split", "reverse_split"}


def years(store: Store) -> range:
    ys = sorted({int(k.split("/")[2]) for k in store.keys(RAW_ROOT + "/") if k.split("/")[2].isdigit()})
    return range(ys[0], ys[-1] + 1) if ys else range(0)


def read_raw(store: Store, symbols: list[str]) -> pd.DataFrame:
    yrs = years(store)
    out = []
    for y in yrs:
        for key in sorted(lab_data.bar_keys(store, y, RAW_ROOT)):
            df = store.get_frame(key)
            if df is not None and len(df):
                df = df[df["symbol"].astype(str).isin(symbols)]
                if len(df):
                    out.append(df.assign(symbol=df["symbol"].astype(str)))
    if not out:
        return pd.DataFrame(columns=["date", "symbol", *PRICE_COLS, "volume"])
    return pd.concat(out, ignore_index=True).drop_duplicates(["symbol", "date"], keep="last")


def load_actions(store: Store) -> pd.DataFrame:
    parts = [store.get_frame(k) for k in store.keys(ACTIONS + "/") if k.endswith(".parquet")]
    parts = [p for p in parts if p is not None and len(p)]
    if not parts:
        from .sources.alpaca_actions import COLUMNS
        return pd.DataFrame(columns=COLUMNS)
    df = pd.concat(parts, ignore_index=True)
    key = ["type", "symbol", "new_symbol", "ex_date", "effective_date", "old_rate", "new_rate", "rate"]
    return df.drop_duplicates(key, keep="last").reset_index(drop=True)


def history(store: Store, master: pd.DataFrame, security_id: str, fill: pd.DataFrame | None = None,
            raw: pd.DataFrame | None = None) -> pd.DataFrame:
    """Raw bars for one security across its ticker changes, one row per date.

    A bar (symbol, date) belongs here when the master gives that symbol to this security on that
    date. Where two of its symbols both have a bar for a date, the one whose observed span covers
    the date wins. `fill` adds the lab's bars for delisted names Alpaca lacks (source "fill").
    `raw` is bars already read with read_raw (several securities at once saves re-reading every part).
    """
    rows = master[master["security_id"] == security_id]
    syms = sorted(set(rows["symbol"]))
    raw = read_raw(store, syms) if raw is None else raw[raw["symbol"].isin(syms)]
    bars = raw.assign(source="alpaca")
    if fill is not None and len(fill):
        f = fill[fill["symbol"].astype(str).isin(syms)].assign(symbol=lambda d: d["symbol"].astype(str), source="fill")
        bars = pd.concat([bars, f[bars.columns]], ignore_index=True)
    if not len(bars):
        return bars
    bars["date"] = bars["date"].astype(str).str[:10]
    keep, prio = [], []
    for i, b in enumerate(bars.itertuples(index=False)):
        r = rows[(rows["symbol"] == b.symbol) & (rows["valid_from"] <= b.date) & (rows["valid_to"] >= b.date)]
        if not len(r):
            continue
        r = r.iloc[0]
        inside = (pd.notna(r["obs_first"]) and r["obs_first"] <= b.date) and \
                 (pd.isna(r["obs_last"]) or b.date <= r["obs_last"])
        keep.append(i)
        prio.append((0 if inside else 1, 0 if b.source == "alpaca" else 1))
    out = bars.iloc[keep].assign(_p=prio).sort_values(["date", "_p"])
    out = out.drop_duplicates("date", keep="first").drop(columns="_p")
    return out.sort_values("date").reset_index(drop=True).assign(security_id=security_id)


def factors(bars: pd.DataFrame, actions: pd.DataFrame, as_of: str) -> tuple[pd.DataFrame, int]:
    """Per-action price and volume factors applying to dates before each ex_date, known by as_of."""
    symbols = set(bars["symbol"]) if len(bars) else set()
    a = actions[actions["symbol"].isin(symbols) & actions["ex_date"].notna()].copy()
    a["ex_date"] = a["ex_date"].astype(str).str[:10]
    a = a[(a["ex_date"] <= as_of) & (a["known_at"].astype(str).str[:10] <= as_of)]
    out, skipped = [], 0
    closes = bars.set_index("date")["close"].astype(float) if len(bars) else pd.Series(dtype=float)
    for r in a.itertuples(index=False):
        if r.type in SPLITS and r.old_rate and r.new_rate:
            f = float(r.old_rate) / float(r.new_rate)
            out.append((r.ex_date, f, 1.0 / f))
        elif r.type == "stock_dividend" and r.rate and r.rate > 0:
            out.append((r.ex_date, 1.0 / (1.0 + float(r.rate)), 1.0 + float(r.rate)))
        elif r.type == "cash_dividend" and r.rate and r.rate > 0:
            before = closes[closes.index < r.ex_date]
            if not len(before) or before.iloc[-1] <= r.rate:
                skipped += 1
                continue
            out.append((r.ex_date, 1.0 - float(r.rate) / float(before.iloc[-1]), 1.0))
        elif r.type in {"spin_off", "unit_split", "rights_distribution"}:
            skipped += 1
    return pd.DataFrame(out, columns=["ex_date", "price_factor", "volume_factor"]), skipped


def adjusted_as_of(bars: pd.DataFrame, actions: pd.DataFrame, as_of: str) -> pd.DataFrame:
    """Bars up to as_of, adjusted for the splits and dividends that had gone ex by as_of."""
    b = bars[bars["date"].astype(str).str[:10] <= as_of].copy()
    if not len(b):
        return b
    f, _ = factors(b, actions, as_of)
    pf = pd.Series(1.0, index=b.index)
    vf = pd.Series(1.0, index=b.index)
    for r in f.itertuples(index=False):
        before = b["date"].astype(str).str[:10] < r.ex_date
        pf[before] *= r.price_factor
        vf[before] *= r.volume_factor
    for c in PRICE_COLS:
        b[c] = b[c].astype(float) * pf
    b["volume"] = b["volume"].astype(float) * vf
    return b.reset_index(drop=True)


def resolve(master: pd.DataFrame, symbol: str, on: str) -> str | None:
    return master_mod.resolve(master, symbol, on)
