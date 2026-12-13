"""Backtest engine: one strategy file in, out-of-sample evidence out.

A strategy module defines:
  NAME, CARD            names and the hypothesis card id it tests
  PARAMS                {"name": [values...]}, at most 3 names, fixed before any test
  COSTS                 {"fee_bps": .., "slippage_bps": ..}
  EVENTS                event tables it reads, e.g. ["insider_buys"] (optional)
  universe(events)      symbols to load (None = every symbol)
  weights(ctx, **p)     DataFrame of target weights, one row per date d, decided
                        with data up to and including the close of d

The engine, not the strategy, controls timing and costs:
  - weights decided at the close of d are traded at the close of d + lag and
    earn returns from the next day on (lag = 1 by default);
  - gross exposure is capped at 100%;
  - every unit of turnover pays fee + slippage;
  - a look-ahead test reruns the strategy on data cut at several dates and
    requires the same weights it produced with the full history;
  - walk-forward: each fold picks its parameters on the first 70% and is judged
    on the unseen 30%; only those 30% slices are reported.
"""
from __future__ import annotations

import hashlib
import importlib.util
import itertools
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType

import numpy as np
import pandas as pd

from . import stats

MAX_PARAMS = 3
MAX_COMBOS = 27


@dataclass
class Context:
    close: pd.DataFrame
    open: pd.DataFrame
    events: dict[str, pd.DataFrame] = field(default_factory=dict)
    asof: pd.Timestamp | None = None

    def until(self, date) -> "Context":
        date = pd.Timestamp(date)
        ev = {k: v[pd.to_datetime(v["filed"]) <= date] if "filed" in v.columns else v for k, v in self.events.items()}
        return Context(self.close.loc[:date], self.open.loc[:date], ev, date)


def load_strategy(path: Path) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"lab_strategy_{Path(path).stem}", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    problems = check_module(mod)
    if problems:
        raise ValueError(f"{path}: " + "; ".join(problems))
    return mod


def check_module(mod: ModuleType) -> list[str]:
    out = []
    for name in ("NAME", "CARD", "PARAMS", "COSTS", "weights"):
        if not hasattr(mod, name):
            out.append(f"missing {name}")
    params = getattr(mod, "PARAMS", {})
    if len(params) > MAX_PARAMS:
        out.append(f"{len(params)} parameters; the limit is {MAX_PARAMS}")
    if params and np.prod([len(v) for v in params.values()]) > MAX_COMBOS:
        out.append(f"more than {MAX_COMBOS} parameter combinations")
    costs = getattr(mod, "COSTS", {})
    if costs.get("fee_bps", 0) + costs.get("slippage_bps", 0) < 2:
        out.append("costs below 2 bps a trade are not believable")
    return out


def file_hash(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:16]


def combos(params: dict) -> list[dict]:
    if not params:
        return [{}]
    keys = list(params)
    return [dict(zip(keys, vals)) for vals in itertools.product(*(params[k] for k in keys))]


def _align(w: pd.DataFrame, close: pd.DataFrame) -> pd.DataFrame:
    w = w.reindex(columns=close.columns).reindex(close.index, method="ffill").fillna(0.0)
    w = w.where(close.notna(), 0.0)  # nothing held where there is no price
    gross = w.abs().sum(axis=1)
    return w.div(gross.where(gross > 1, 1.0), axis=0)


def simulate(w: pd.DataFrame, close: pd.DataFrame, costs: dict, lag: int = 1) -> tuple[pd.Series, pd.DataFrame]:
    """Daily net returns and the positions actually held."""
    w = _align(w, close)
    held = w.shift(1 + lag).fillna(0.0)
    rets = close.pct_change(fill_method=None).fillna(0.0)
    gross = (held * rets).sum(axis=1)
    turnover = held.diff().abs().sum(axis=1).fillna(held.abs().sum(axis=1))
    cost = turnover * (costs.get("fee_bps", 0) + costs.get("slippage_bps", 0)) / 1e4
    return gross - cost, held


def count_trades(held: pd.DataFrame) -> int:
    """Positions opened or reversed (long to short or back)."""
    side = np.sign(held.where(held.abs() > 1e-12, 0.0))
    prev = side.shift(1).fillna(0.0)
    return int(((side != prev) & (side != 0)).sum().sum())


def lookahead_ok(mod: ModuleType, ctx: Context, params: dict, checks: int) -> tuple[bool, list[str]]:
    full = _align(mod.weights(ctx, **params), ctx.close)
    idx = ctx.close.index
    if len(idx) < 50:
        return True, []
    picks = np.linspace(int(len(idx) * 0.2), len(idx) - 2, checks).astype(int)
    bad = []
    for i in picks:
        d = idx[i]
        cut = ctx.until(d)
        part = _align(mod.weights(cut, **params), cut.close)
        a = full.loc[d]
        b = part.loc[d].reindex(a.index).fillna(0.0)
        if not np.allclose(a.values, b.values, atol=1e-9):
            bad.append(str(d.date()))
    return not bad, bad


def walk_forward(pnl_by_combo: list[pd.Series], folds: int, train_fraction: float) -> tuple[pd.Series, list[dict]]:
    idx = pnl_by_combo[0].index
    edges = np.linspace(0, len(idx), folds + 1).astype(int)
    oos, chosen = [], []
    for f in range(folds):
        lo, hi = edges[f], edges[f + 1]
        cut = lo + int((hi - lo) * train_fraction)
        train, test = idx[lo:cut], idx[cut:hi]
        scores = [stats.sharpe(p.loc[train]) for p in pnl_by_combo]
        best = int(np.argmax(scores))
        chosen.append({"fold": f + 1, "train": [str(train[0].date()), str(train[-1].date())],
                       "test": [str(test[0].date()), str(test[-1].date())], "combo": best,
                       "train_sharpe": round(scores[best], 3)})
        oos.append(pnl_by_combo[best].loc[test])
    return pd.concat(oos), chosen


def run(mod: ModuleType, ctx: Context, *, lag: int = 1, folds: int = 4, train_fraction: float = 0.7,
        lookahead_checks: int = 6) -> dict:
    grid = combos(mod.PARAMS)
    pnls, helds = [], []
    for p in grid:
        pnl, held = simulate(mod.weights(ctx, **p), ctx.close, mod.COSTS, lag)
        pnls.append(pnl)
        helds.append(held)
    oos, chosen = walk_forward(pnls, folds, train_fraction)
    oos_trades = 0
    for c in chosen:
        h = helds[c["combo"]].loc[c["test"][0]:c["test"][1]]
        oos_trades += count_trades(h)
        c["params"] = grid[c["combo"]]
    best_full = int(np.argmax([stats.sharpe(p) for p in pnls]))
    ok, bad = lookahead_ok(mod, ctx, grid[best_full], lookahead_checks)
    return {
        "trials": len(grid),
        "data": {"start": str(ctx.close.index[0].date()), "end": str(ctx.close.index[-1].date()),
                 "symbols": int(ctx.close.shape[1])},
        "folds": chosen,
        "oos": {**stats.summary(oos), "trades": oos_trades, "per_day_sharpe": stats.per_day_sharpe(oos)},
        "full_sample_best": {"params": grid[best_full], **stats.summary(pnls[best_full])},
        "lookahead": {"ok": ok, "mismatched_dates": bad},
        "oos_returns": oos,
    }
