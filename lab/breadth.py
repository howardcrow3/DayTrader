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


def compute(close: pd.DataFrame, min_price: float = 5.0, history: int = 120) -> dict | None:
    """close: dates x symbols. None when there is too little history to say anything."""
    close = close.sort_index().dropna(axis=1, how="all")
    if len(close) < 60 or close.shape[1] < 20:
        return None
    ok = close >= min_price                      # in the universe that day
    n = ok.sum(axis=1)

    def pct(mask: pd.DataFrame, base: pd.Series) -> pd.Series:
        return (100.0 * (mask & ok).sum(axis=1) / base.where(base > 0)).round(1)

    avg50 = close.rolling(50, min_periods=50).mean()
    avg200 = close.rolling(200, min_periods=200).mean()
    change = close.diff()
    hi = close.rolling(252, min_periods=200).max()
    lo = close.rolling(252, min_periods=200).min()
    frame = pd.DataFrame({
        "universe": n,
        "above50": pct(close > avg50, (avg50.notna() & ok).sum(axis=1)),
        "above200": pct(close > avg200, (avg200.notna() & ok).sum(axis=1)),
        "advancers": ((change > 0) & ok).sum(axis=1),
        "decliners": ((change < 0) & ok).sum(axis=1),
        "highs": ((close >= hi) & ok).sum(axis=1),
        "lows": ((close <= lo) & ok).sum(axis=1),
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


def write(store: Store, data_dir: Path, today: dt.date | None = None, min_price: float = 5.0) -> dict | None:
    """Work breadth out from the stored bars and save it. Returns what was saved."""
    today = today or dt.date.today()
    assets = store.get_frame("universe/assets.parquet")
    symbols = data.listed(assets) if assets is not None else None
    start = (today - dt.timedelta(days=640)).isoformat()   # 252 trading days of look-back plus the history shown
    close = data.load_panel(store, symbols, start, today.isoformat())["close"]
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
