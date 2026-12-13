"""python -m lab.selfcheck lab/strategies/H-0003_x.py

Checks a strategy file without market data, so the Quant can run it anywhere:
the module rules, a full engine run on synthetic prices, and the look-ahead
test. Passing says the file is well-formed and causal, nothing about returns.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

from . import engine


def synthetic_events(symbols: list[str], idx: pd.DatetimeIndex, seed: int = 0) -> dict[str, pd.DataFrame]:
    rng = np.random.default_rng(seed)
    n = 300
    filed = rng.choice(idx[30:], n)
    return {"insider_buys": pd.DataFrame({
        "accession": [f"a{i}" for i in range(n)], "filed": pd.DatetimeIndex(filed).strftime("%Y-%m-%d"),
        "trade_date": pd.DatetimeIndex(filed).strftime("%Y-%m-%d"), "symbol": rng.choice(symbols, n),
        "value": rng.choice([100_000, 300_000, 2_000_000], n), "owner": "x", "role": "Director",
        "top_role": rng.random(n) < 0.3})}


def check(path: Path) -> list[str]:
    try:
        mod = engine.load_strategy(path)
    except Exception as e:
        return [f"does not load: {e}"]
    idx = pd.bdate_range("2016-01-04", periods=1500)
    base = [f"S{i:02d}" for i in range(20)]
    events = synthetic_events(base, idx)
    wanted = getattr(mod, "universe", lambda ev: None)(events) or base
    symbols = list(dict.fromkeys(list(wanted)[:60]))
    events = synthetic_events(symbols, idx)
    rng = np.random.default_rng(1)
    close = pd.DataFrame(100 * np.cumprod(1 + rng.normal(0.0003, 0.012, (len(idx), len(symbols))), axis=0),
                         index=idx, columns=symbols)
    ctx = engine.Context(close, close, {k: v for k, v in events.items() if k in getattr(mod, "EVENTS", [])})
    problems = []
    try:
        res = engine.run(mod, ctx, folds=3, lookahead_checks=5)
    except Exception as e:
        return [f"engine run failed: {type(e).__name__}: {e}"]
    if not res["lookahead"]["ok"]:
        problems.append(f"look-ahead: weights changed when future data was removed at {res['lookahead']['mismatched_dates']}")
    if res["oos"]["trades"] == 0:
        problems.append("no positions were ever taken on synthetic data")
    return problems


def main(argv: list[str]) -> int:
    bad = 0
    for p in argv:
        problems = check(Path(p))
        print(f"{p}: {'OK' if not problems else 'PROBLEMS'}")
        for x in problems:
            print("  -", x)
        bad += bool(problems)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
