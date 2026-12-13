"""H-0002: time-series momentum on the sector ETFs the dashboard tracks.

Evidence: Moskowitz, Ooi & Pedersen (2012) found that an asset's own past
12-month return predicts its next month in 58 futures markets. Here: hold each
sector ETF whose trailing return is positive, equal weight, monthly.
"""
import numpy as np
import pandas as pd

NAME = "sector_momentum"
CARD = "H-0002"
HYPOTHESIS = "Sector ETFs with a positive trailing return keep outperforming cash over the next month."
PARAMS = {"lookback": [126, 252], "skip": [0, 21]}
COSTS = {"fee_bps": 1, "slippage_bps": 2}  # liquid ETFs
EVENTS: list[str] = []
SECTORS = ["XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY"]


def universe(events: dict) -> list[str] | None:
    return SECTORS


def weights(ctx, lookback: int, skip: int) -> pd.DataFrame:
    close = ctx.close[[s for s in SECTORS if s in ctx.close.columns]]
    past = close.shift(skip)
    mom = past / past.shift(lookback) - 1
    # rebalance on the first trading day of each month: knowable on that day,
    # unlike "the last day of the month", which needs tomorrow's calendar
    ym = close.index.year * 12 + close.index.month
    first_days = close.index[np.r_[True, ym[1:] != ym[:-1]]]
    on = (mom.loc[first_days] > 0).astype(float)
    n = on.sum(axis=1)
    return on.div(n.where(n > 0, 1.0), axis=0)
