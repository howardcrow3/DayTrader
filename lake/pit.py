"""Look-ahead check: rebuild from data cut at a date and require the same answer.

For each cutoff D, an as-of builder run on everything the lake holds must give exactly what it gives
when run on only the rows known by D. Any difference means it used something from after D.
This mirrors the lab's own test for strategies (lab/engine.py: lookahead_ok).
"""
from __future__ import annotations

import pandas as pd

from . import prices


def cut_actions(actions: pd.DataFrame, d: str) -> pd.DataFrame:
    return actions[actions["known_at"].astype(str).str[:10] <= d]


def cut_bars(bars: pd.DataFrame, d: str) -> pd.DataFrame:
    return bars[bars["date"].astype(str).str[:10] <= d]


def check_prices(bars: pd.DataFrame, actions: pd.DataFrame, cutoffs: list[str]) -> list[str]:
    """Cutoffs where the as-of adjusted history differs between full and cut data (empty = clean)."""
    bad = []
    for d in cutoffs:
        full = prices.adjusted_as_of(bars, actions, d)
        cut = prices.adjusted_as_of(cut_bars(bars, d), cut_actions(actions, d), d)
        cols = ["date", *prices.PRICE_COLS, "volume"]
        if len(full) != len(cut) or not full[cols].reset_index(drop=True).equals(cut[cols].reset_index(drop=True)):
            bad.append(d)
    return bad


def cutoffs(bars: pd.DataFrame, n: int = 6) -> list[str]:
    dates = sorted(bars["date"].astype(str).str[:10].unique())
    if len(dates) < n + 2:
        return dates[1:-1]
    step = len(dates) // (n + 1)
    return [dates[step * (i + 1)] for i in range(n)]
