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


COUNTS = ["universe", "above50_n", "above50_d", "above200_n", "above200_d", "advancers", "decliners", "highs", "lows"]


def _counts(close: pd.DataFrame, min_price: float) -> pd.DataFrame:
    """Per-day counts for one block of symbols; counts add up across blocks."""
    ok = close >= min_price                      # in the universe that day
    avg50 = close.rolling(50, min_periods=50).mean()
    avg200 = close.rolling(200, min_periods=200).mean()
    change = close.diff()
    hi = close.rolling(252, min_periods=200).max()
    lo = close.rolling(252, min_periods=200).min()
    return pd.DataFrame({
        "universe": ok.sum(axis=1),
        "above50_n": ((close > avg50) & ok).sum(axis=1),
        "above50_d": (avg50.notna() & ok).sum(axis=1),
        "above200_n": ((close > avg200) & ok).sum(axis=1),
        "above200_d": (avg200.notna() & ok).sum(axis=1),
        "advancers": ((change > 0) & ok).sum(axis=1),
        "decliners": ((change < 0) & ok).sum(axis=1),
        "highs": ((close >= hi) & ok).sum(axis=1),
        "lows": ((close <= lo) & ok).sum(axis=1),
    })


def compute(close: pd.DataFrame, min_price: float = 5.0, history: int = 120, block: int = 1000) -> dict | None:
    """close: dates x symbols. None when there is too little history to say anything.

    Worked out `block` symbols at a time, so the rolling windows never exist
    for the whole market at once (memory on the small server).
    """
    close = close.sort_index().dropna(axis=1, how="all")
    if len(close) < 60 or close.shape[1] < 20:
        return None
    total = None
    for b in range(0, close.shape[1], block):
        part = _counts(close.iloc[:, b:b + block], min_price)
        total = part if total is None else total + part
    pct = lambda n, d: (100.0 * total[n] / total[d].where(total[d] > 0)).round(1)
    frame = pd.DataFrame({
        "universe": total["universe"],
        "above50": pct("above50_n", "above50_d"),
        "above200": pct("above200_n", "above200_d"),
        "advancers": total["advancers"], "decliners": total["decliners"],
        "highs": total["highs"], "lows": total["lows"],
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
    """Closes as dates x symbols (float32), streamed a stored file at a time by data.load_panel."""
    return data.load_panel(store, symbols, start, end, fields=("close",))["close"]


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
