"""python -m lab diagnose H-0001: what drove a recorded result, and are the prices behind it right?

Replays a ledger entry on the dates it was judged on (same file, same picks per fold) and reports:
  - how much of the out-of-sample result comes from its few best and worst days;
  - the stocks behind those days, and every held stock that moved 40% or more in a day;
  - whether each move agrees with the unadjusted prices and corporate actions in the lake
    (a split applied to only part of a price history looks like a huge one-day gain);
  - what the score would have been with the wrong prices corrected.

Read-only as far as the lab's record goes: it writes diagnostics/<card>.json and never the ledger,
so a verdict stands as recorded. The re-scored numbers keep the original parameter picks and are
an explanation of the result, not a new test of the strategy.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd

from . import data, engine, ledger, runner, stats
from .store import Store

BIG_MOVE = 0.40        # one-day move of a held stock worth checking
MISMATCH = 1.2         # adjusted and traded returns differ by more than this factor: wrong price
REVERT_DAYS, REVERT_WITHIN = 3, 0.15
EXTREME_DAYS = 10      # best and worst days whose stocks are listed
SPLITS = {"forward_split", "reverse_split"}
UNPRICED = {"spin_off", "unit_split", "rights_distribution"}  # no price factor can be computed from the action


def find_entry(entries: list[dict], card: str) -> int:
    hits = [i for i, e in enumerate(entries) if e["card"] == card and e.get("result")]
    if not hits:
        raise SystemExit(f"no scored ledger entry for {card}")
    return hits[-1]


def replay(mod, ctx: engine.Context, bt: dict) -> dict:
    """The engine's own walk-forward, keeping the positions held in each unseen slice."""
    grid = engine.combos(mod.PARAMS)
    lag = bt["execution_lag_days"]
    pnls = [engine.simulate(mod.weights(ctx, **p), ctx.close, mod.COSTS, lag)[0] for p in grid]
    oos, chosen = engine.walk_forward(pnls, bt["folds"], bt["train_fraction"])
    rets = ctx.close.pct_change(fill_method=None)
    held, moves, trades = [], [], 0
    for c in chosen:  # one combination's positions in memory at a time
        h = engine.simulate(mod.weights(ctx, **grid[c["combo"]]), ctx.close, mod.COSTS, lag)[1]
        h = h.loc[c["test"][0]:c["test"][1]]
        trades += engine.count_trades(h)
        held.append(h)
        moves.append(rets.loc[h.index])
    return {"oos": oos, "folds": chosen, "held": pd.concat(held), "rets": pd.concat(moves), "trades": trades}


def score(r: pd.Series, n_trials: int, trial_sharpes: list[float]) -> dict:
    """trial_sharpes: the other trials' Sharpes, as they stood when the entry was recorded."""
    out = stats.summary(r)
    out["deflated_sharpe"] = round(stats.deflated_sharpe(r, n_trials, trial_sharpes + [stats.per_day_sharpe(r)]), 4)
    return out


def positions_to_check(held: pd.DataFrame, rets: pd.DataFrame, oos: pd.Series) -> pd.DataFrame:
    """Held stock-days with a big move, plus the main stocks behind the most extreme days."""
    contrib = (held * rets).fillna(0.0)
    r, h = rets.to_numpy(), held.to_numpy()
    pick = (np.abs(np.nan_to_num(r)) >= BIG_MOVE) & (h != 0)
    order = oos.sort_values().index
    for d in order[:EXTREME_DAYS].union(order[-EXTREME_DAYS:]):
        i = held.index.get_loc(d)
        top = np.argsort(-np.abs(contrib.to_numpy()[i]))[:3]
        pick[i, top] |= contrib.to_numpy()[i, top] != 0
    rows, cols = np.nonzero(pick)
    return pd.DataFrame({"date": held.index[rows], "symbol": held.columns[cols], "weight": h[rows, cols].astype(float),
                         "ret": r[rows, cols].astype(float), "contribution": contrib.to_numpy()[rows, cols].astype(float)})


def traded_bars(lake: Store, picks: pd.DataFrame) -> pd.DataFrame:
    """Unadjusted closes from the lake for the picked symbols, in the years that matter."""
    from lake import prices
    symbols = sorted(set(picks["symbol"]))
    years = sorted({y for d in picks["date"] for y in (d.year, (d - pd.Timedelta(days=10)).year)})
    parts = []
    for y in years:
        for key in sorted(data.bar_keys(lake, y, prices.RAW_ROOT)):
            df = data._read_part(lake, key, ["date", "symbol", "close"], symbols)
            if df is not None and len(df):
                parts.append(df.assign(symbol=df["symbol"].astype(str), date=pd.to_datetime(df["date"])))
    if not parts:
        return pd.DataFrame(columns=["date", "symbol", "close"])
    return pd.concat(parts, ignore_index=True).drop_duplicates(["symbol", "date"], keep="last")


def _action_factor(a, prev_close: float) -> float:
    """Price factor the action applies to earlier dates (as lake.prices.factors)."""
    if a.type in SPLITS and a.old_rate and a.new_rate:
        return float(a.old_rate) / float(a.new_rate)
    if a.type == "stock_dividend" and a.rate and a.rate > 0:
        return 1.0 / (1.0 + float(a.rate))
    if a.type == "cash_dividend" and a.rate and 0 < a.rate < prev_close:
        return 1.0 - float(a.rate) / prev_close
    return 1.0


def _close_to(a: float, b: float, factor: float = MISMATCH) -> bool:
    return a > 0 and b > 0 and abs(math.log(a / b)) <= math.log(factor)


def check_move(date: pd.Timestamp, prev: pd.Timestamp, ratio: float, raw: pd.Series, actions: pd.DataFrame,
               after: list[float]) -> dict:
    """One adjusted one-day price ratio against the prices actually traded.

    raw: the symbol's unadjusted closes by date. actions: the symbol's corporate actions.
    after: adjusted closes of the next days, relative to the close before the move.
    """
    big = abs(ratio - 1) >= BIG_MOVE
    reverted = big and any(abs(x - 1) <= REVERT_WITHIN for x in after[:REVERT_DAYS])
    if date not in raw.index or prev not in raw.index:
        return {"status": "unchecked", "why": "no unadjusted price in the lake for these dates",
                "true_ret": None, "reverted": reverted}
    p0, p1 = float(raw[prev]), float(raw[date])
    ex = pd.to_datetime(actions["ex_date"])
    today = actions[(ex > prev) & (ex <= date)]
    factor = math.prod(_action_factor(a, p0) for a in today.itertuples(index=False))
    true = p1 / p0 / factor
    out = {"traded": [round(p0, 4), round(p1, 4)], "true_ret": true - 1, "reverted": reverted}
    if _close_to(ratio, true):
        return {**out, "status": "agrees", "why": "real price, fell back within 3 days" if reverted else "matches traded price"}
    if today["type"].isin(UNPRICED).any():
        return {**out, "status": "unclear", "true_ret": None, "why": "spin-off, unit split or rights issue that day"}
    if today["type"].isin(SPLITS).any() and _close_to(ratio, p1 / p0):
        return {**out, "status": "wrong", "why": "split that day was not applied to earlier prices"}
    later = actions[(ex > date) & actions["type"].isin(SPLITS)].sort_values("ex_date")
    f = 1.0
    for a in later.itertuples(index=False):
        f *= _action_factor(a, math.inf)
        if _close_to(ratio / true, f):
            return {**out, "status": "wrong",
                    "why": f"split of {str(a.ex_date)[:10]} was applied only to prices from this day on"}
    return {**out, "status": "wrong", "why": "adjusted price disagrees with the traded price"}


def skipped_moves(held: pd.DataFrame, close: pd.DataFrame) -> dict:
    """Moves across missing prices: the engine books no return when either day's price is missing."""
    c, idx = close.to_numpy(), close.index
    rows = idx.get_indexer(held.index)
    h = np.zeros(c.shape, dtype=np.float32)
    h[rows] = held.reindex(columns=close.columns).to_numpy()
    out = []
    for j in np.nonzero((h != 0).any(axis=0))[0]:
        ok = np.nonzero(~np.isnan(c[:, j]))[0]
        for a, b in zip(ok[:-1], ok[1:]):
            if b - a > 1 and h[a + 1, j] != 0:
                ret = float(c[b, j] / c[a, j] - 1)
                out.append({"symbol": close.columns[j], "from": str(idx[a].date()), "to": str(idx[b].date()),
                            "ret": round(ret, 4), "contribution": round(ret * float(h[a + 1, j]), 6)})
    out.sort(key=lambda m: -abs(m["contribution"]))
    return {"count": len(out), "total_contribution": round(sum(m["contribution"] for m in out), 4), "largest": out[:10]}


def without_days(r: pd.Series, best: int = 0, worst: int = 0) -> pd.Series:
    order = r.sort_values().index
    out = r.copy()
    out[order[len(order) - best:]] = 0.0
    out[order[:worst]] = 0.0
    return out


def diagnose(store: Store, lake: Store | None, settings, card: str, folder: Path = runner.STRATEGY_DIR) -> dict:
    entries = ledger.load(store)
    at = find_entry(entries, card)
    entry = entries[at]
    path = folder / entry["file"]
    if engine.file_hash(path) != entry["hash"]:
        raise SystemExit(f"{path.name} has changed since it was tested; check out the tested version first")
    mod = engine.load_strategy(path)
    ctx = runner.build_context(mod, store, settings.history_start).until(entry["result"]["data"]["end"])
    rep = replay(mod, ctx, settings.raw["backtest"])
    oos, held, rets = rep["oos"], rep["held"], rep["rets"]
    others, n = ledger.trial_sharpes(entries[:at]), entry["trials_total"]

    picks = positions_to_check(held, rets, oos)
    close, cal = ctx.close, ctx.close.index
    raw = traded_bars(lake, picks) if lake is not None and len(picks) else pd.DataFrame(columns=["date", "symbol", "close"])
    raw_by = {s: g.set_index("date")["close"] for s, g in raw.groupby("symbol")}
    if lake is not None:
        from lake import prices
        acts = prices.load_actions(lake)
        acts = acts[acts["symbol"].isin(set(picks["symbol"])) & acts["ex_date"].notna()]
    else:
        acts = pd.DataFrame(columns=["type", "symbol", "ex_date", "old_rate", "new_rate", "rate"])

    fixed, no_unchecked = oos.copy(), oos.copy()
    rows = []
    for p in picks.itertuples(index=False):
        i = cal.get_loc(p.date)
        base = float(close[p.symbol].iloc[i - 1])
        after = [float(x) / base for x in close[p.symbol].iloc[i + 1:i + 1 + REVERT_DAYS] if not np.isnan(x)]
        c = check_move(p.date, cal[i - 1], 1 + p.ret, raw_by.get(p.symbol, pd.Series(dtype=float)),
                       acts[acts["symbol"] == p.symbol], after)
        if c["status"] == "wrong":
            fix = p.weight * (c["true_ret"] - p.ret)
            fixed[p.date] += fix
            no_unchecked[p.date] += fix
        elif c["status"] in ("unchecked", "unclear") and abs(p.ret) >= BIG_MOVE:
            no_unchecked[p.date] -= p.contribution
        rows.append({"date": str(p.date.date()), "symbol": p.symbol, "weight": round(p.weight, 4),
                     "ret": round(p.ret, 4), "contribution": round(p.contribution, 5), **c})
    rows.sort(key=lambda m: -abs(m["contribution"]))

    order = oos.sort_values().index
    names = (held != 0).sum(axis=1)
    days = [{"date": str(d.date()), "ret": round(float(oos[d]), 4), "stocks_held": int(names[d]),
             "top": [m["symbol"] for m in rows if m["date"] == str(d.date())][:3]}
            for d in [*order[::-1][:EXTREME_DAYS], *order[:EXTREME_DAYS]]]
    was = entry["result"]["oos"]
    now = score(oos, n, others)
    return {
        "card": card, "file": entry["file"], "tested_at": entry.get("tested_at"), "verdict": entry["verdict"],
        "recorded": {**{k: was[k] for k in ("sharpe", "t_stat", "max_drawdown", "annual_return", "days", "trades")},
                     "deflated_sharpe": entry["deflated_sharpe"]},
        "replayed": {**now, "trades": rep["trades"]},
        "reproduced": abs(now["sharpe"] - was["sharpe"]) <= 0.02 and now["days"] == was["days"],
        "shape": {"skew": round(float(oos.skew()), 2), "excess_kurtosis": round(float(oos.kurt()), 1)},
        "scores": {
            **{f"without best {k}": score(without_days(oos, best=k), n, others) for k in (1, 3, 5, 10)},
            **{f"without best {k} and worst {k}": score(without_days(oos, k, k), n, others) for k in (1, 3, 5, 10)},
            "wrong prices corrected": score(fixed, n, others),
            "corrected, and unchecked big moves set to zero": score(no_unchecked, n, others),
        },
        "extreme_days": days,
        "moves_checked": {s: sum(m["status"] == s for m in rows) for s in ("agrees", "wrong", "unclear", "unchecked")},
        "moves": rows,
        "missing_price_moves": skipped_moves(held, close),
    }


def text(d: dict, limit: int = 25) -> str:
    def line(name: str, s: dict) -> str:
        return (f"{name:<48} Sharpe {s['sharpe']:>6.2f}  t {s['t_stat']:>5.2f}  deflated {s['deflated_sharpe']:.3f}  "
                f"max DD {s['max_drawdown']:.1%}  annual {s['annual_return']:.1%}")
    out = [f"{d['card']} {d['file']}: {d['verdict']} as recorded {d['tested_at']} (this check changes nothing in the ledger)", "",
           line("recorded", d["recorded"]), line("replayed now", d["replayed"])]
    if not d["reproduced"]:
        out.append("WARNING: the replay does not match the record: stored prices or events changed since the test, "
                   "so what follows describes the replay.")
    out += [line(k, v) for k, v in d["scores"].items()]
    out += ["", f"daily returns: skew {d['shape']['skew']}, excess kurtosis {d['shape']['excess_kurtosis']}", "",
            "best and worst days"]
    out += [f"  {x['date']}  {x['ret']:+8.2%}  {x['stocks_held']:>4} held  {', '.join(x['top'])}" for x in d["extreme_days"]]
    out += ["", "moves checked: " + ", ".join(f"{v} {k}" for k, v in d["moves_checked"].items())]
    # wrong ones always first and in full: they are what the check is for
    shown = [m for m in d["moves"] if m["status"] == "wrong"]
    shown += [m for m in d["moves"] if m["status"] != "wrong"][:limit]
    for m in shown:
        true = f"{m['true_ret']:+.1%}" if m["true_ret"] is not None else "?"
        out.append(f"  {m['status']:<9} {m['date']} {m['symbol']:<6} used {m['ret']:+.1%}, traded {true}, "
                   f"weight {m['weight']:.1%}, added {m['contribution']:+.2%}: {m['why']}")
    g = d["missing_price_moves"]
    out += ["", f"moves the engine did not count because a price was missing: {g['count']}, "
                f"summing to {g['total_contribution']:+.2%} of the portfolio"]
    out += [f"  {m['symbol']:<6} {m['from']} -> {m['to']}  {m['ret']:+.1%}, would add {m['contribution']:+.2%}" for m in g["largest"]]
    return "\n".join(out)
