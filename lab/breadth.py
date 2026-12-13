"""Market breadth from the stored daily bars, written as one small JSON file.

The dashboard runs on the same small server and must not load pandas, so the
lab works the numbers out once a night and the dashboard only reads the result:

  derived/breadth.json   {"as_of", "universe", "min_price", "latest": {...}, "history": [...]}

Measures, each over every listed symbol whose close is at least `min_price`
(funds included, since the free asset list does not tell them from shares):
  above50 / above200   percent closing above their own 50 and 200 day average
  advancers / decliners closed up or down on the day
  highs / lows         closed at a new 252 day closing high or low
"""
from __future__ import annotations

import datetime as dt
import json
import logging
from pathlib import Path

import pandas as pd

from . import data
from .store import Store

log = logging.getLogger("lab.breadth")
KEY = "derived/breadth.json"


def compute(close: pd.DataFrame, min_price: float = 5.0, history: int = 120, block: int = 1500) -> dict | None:
    """close: dates x symbols. None when there is too little history to say anything."""
    close = close.sort_index().dropna(axis=1, how="all")
    if len(close) < 60 or close.shape[1] < 20:
        return None
    # Counted a block of symbols at a time: the rolling averages of the whole market at once need
    # several hundred MB, more than the lab is allowed on the server.
    keys = ("universe", "n50", "up50", "n200", "up200", "advancers", "decliners", "highs", "lows")
    total = {k: pd.Series(0, index=close.index, dtype="int64") for k in keys}
    for i in range(0, close.shape[1], block):
        c = close.iloc[:, i:i + block]
        ok = c >= min_price                      # in the universe that day
        avg50 = c.rolling(50, min_periods=50).mean()
        avg200 = c.rolling(200, min_periods=200).mean()
        change = c.diff()
        hi = c.rolling(252, min_periods=200).max()
        lo = c.rolling(252, min_periods=200).min()
        for k, mask in (("universe", ok), ("n50", avg50.notna() & ok), ("up50", (c > avg50) & ok),
                        ("n200", avg200.notna() & ok), ("up200", (c > avg200) & ok),
                        ("advancers", (change > 0) & ok), ("decliners", (change < 0) & ok),
                        ("highs", (c >= hi) & ok), ("lows", (c <= lo) & ok)):
            total[k] += mask.sum(axis=1)
        del c, ok, avg50, avg200, change, hi, lo
    frame = pd.DataFrame({
        "universe": total["universe"],
        "above50": (100.0 * total["up50"] / total["n50"].where(total["n50"] > 0)).round(1),
        "above200": (100.0 * total["up200"] / total["n200"].where(total["n200"] > 0)).round(1),
        "advancers": total["advancers"], "decliners": total["decliners"], "highs": total["highs"], "lows": total["lows"],
    })
    frame["ad_line"] = (frame["advancers"] - frame["decliners"]).cumsum()
    frame = frame.iloc[1:].tail(history)         # the first day has no change to count
    rows = []
    for day, r in frame.iterrows():
        row = {"date": pd.Timestamp(day).date().isoformat()}
        for k, v in r.items():
            row[k] = None if pd.isna(v) else (round(float(v), 1) if k.startswith("above") else int(v))
        rows.append(row)
    if not rows:
        return None
    return {"as_of": rows[-1]["date"], "universe": rows[-1]["universe"], "min_price": min_price,
            "latest": rows[-1], "history": rows, "made": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}


def close_panel(store: Store, symbols: list[str] | None, start: str, end: str) -> pd.DataFrame:
    """Closes as dates x symbols (float32), built one stored file at a time.

    data.load_panel joins every bar of the period into one long table first. For two years of the whole
    listed market that passed the lab's 550 MB limit on the server, so here each file is turned into its
    small date-by-symbol table as soon as it is read, and only those are joined.
    """
    wanted = set(symbols) if symbols is not None else None
    years: list[pd.DataFrame] = []
    for year in range(int(start[:4]), int(end[:4]) + 1):
        parts, updates = [], []
        for key in sorted(data.bar_keys(store, year)):
            df = store.get_frame(key, ["date", "symbol", "close"])
            if df is None or df.empty:
                continue
            df["symbol"] = df["symbol"].astype(str)
            df["date"] = df["date"].astype(str)
            df = df[(df["date"] >= start) & (df["date"] <= end)]
            if wanted is not None:
                df = df[df["symbol"].isin(wanted)]
            if df.empty:
                continue
            table = df.pivot_table(index="date", columns="symbol", values="close", aggfunc="last").astype("float32")
            (updates if key.rsplit("/", 1)[-1].startswith("u") else parts).append(table)
            del df
        if parts:
            wide = pd.concat(parts, axis=1)
            wide = wide.loc[:, ~wide.columns.duplicated(keep="last")]
            for u in updates:                       # later days, and corrections to days already stored
                wide = u.combine_first(wide)
            years.append(wide)
        elif updates:
            wide = updates[0]
            for u in updates[1:]:
                wide = u.combine_first(wide)
            years.append(wide)
    if not years:
        return pd.DataFrame(dtype="float32")
    panel = pd.concat(years, axis=0).astype("float32")
    panel.index = pd.to_datetime(panel.index)
    return panel.groupby(level=0).last().sort_index()


def write(store: Store, data_dir: Path, today: dt.date | None = None, min_price: float = 5.0) -> dict | None:
    """Work breadth out from the stored bars and save it. Returns what was saved."""
    today = today or dt.date.today()
    assets = store.get_frame("universe/assets.parquet")
    symbols = data.listed(assets) if assets is not None else None
    start = (today - dt.timedelta(days=640)).isoformat()   # 252 trading days of look-back plus the history shown
    close = close_panel(store, symbols, start, today.isoformat())
    out = compute(close, min_price)
    if out is None:
        log.info("breadth: not enough bars stored yet")
        return None
    store.put_json(KEY, out)
    # The dashboard reads the local copy, so keep one even when the store itself is S3-only.
    local = Path(data_dir) / KEY
    local.parent.mkdir(parents=True, exist_ok=True)
    local.write_text(json.dumps(out))
    log.info("breadth: %s, %d symbols, %.1f%% above 50-day", out["as_of"], out["universe"], out["latest"]["above50"] or 0)
    return out
