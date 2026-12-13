"""H-0001: buy after large insider open-market purchases.

Evidence: Lakonishok & Lee (2001); Cohen, Malloy & Pomorski (2012) found that
non-routine insider purchases predict returns. Same events as the dashboard's
Insiders panel: Form 4 code P, no 10b5-1 plan, dated by filing date.
"""
import numpy as np
import pandas as pd

NAME = "insider_buys"
CARD = "H-0001"
HYPOTHESIS = "Stocks bought on the open market by their own insiders for $250K+ outperform over the next 1-3 months."
PARAMS = {"min_value": [250_000, 1_000_000], "hold_days": [21, 63], "top_role_only": [False, True]}
COSTS = {"fee_bps": 1, "slippage_bps": 10}  # small caps: wider spreads
EVENTS = ["insider_buys"]


def universe(events: dict) -> list[str] | None:
    ev = events["insider_buys"]
    return sorted(ev.loc[ev["value"] >= 250_000, "symbol"].unique())


def weights(ctx, min_value: float, hold_days: int, top_role_only: bool) -> pd.DataFrame:
    close = ctx.close
    ev = ctx.events["insider_buys"]
    ev = ev[(ev["value"] >= min_value) & ev["symbol"].isin(close.columns)]
    if top_role_only:
        ev = ev[ev["top_role"].astype(bool)]
    idx = close.index
    cols = {s: i for i, s in enumerate(close.columns)}
    active = np.zeros(close.shape, dtype=bool)
    starts = idx.searchsorted(pd.to_datetime(ev["filed"]).values)
    for start, sym in zip(starts, ev["symbol"]):
        if start < len(idx):
            active[start:start + hold_days, cols[sym]] = True
    active &= close.notna().values
    w = pd.DataFrame(active.astype("float32"), index=idx, columns=close.columns)  # float32: half the memory
    n = w.sum(axis=1)
    return w.div(n.where(n > 0, 1.0), axis=0).astype("float32")
