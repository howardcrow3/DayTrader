"""TEMPLATE: copy to lab/strategies/<card id>_<short_name>.py and fill in.

Rules the engine enforces (a file that breaks them is rejected):
  - at most 3 parameters, each with its candidate values listed here, chosen
    BEFORE any test is run; at most 27 combinations in total;
  - costs of at least 2 bps a trade;
  - weights(ctx, ...) row d may use only data up to the close of d. The engine
    reruns the strategy on history cut at several dates and KILLs it if any
    weight changes (look-ahead test).

Editing a file after it has been tested makes it a new trial in the ledger.
"""
import pandas as pd

NAME = "template"
CARD = "H-0000"
HYPOTHESIS = "One sentence: the effect, and why it should exist."
PARAMS = {"lookback": [63, 126]}
COSTS = {"fee_bps": 1, "slippage_bps": 5}
EVENTS: list[str] = []  # e.g. ["insider_buys"]


def universe(events: dict) -> list[str] | None:
    return ["SPY"]


def weights(ctx, lookback: int) -> pd.DataFrame:
    close = ctx.close
    signal = close.pct_change(lookback, fill_method=None) > 0
    return signal.astype(float)
