"""Runs strategy files through the engine, judges them and records the ledger."""
from __future__ import annotations

import json
import logging
from pathlib import Path

from . import data, engine, gates, ledger, stats
from .store import Store

log = logging.getLogger("lab.runner")
STRATEGY_DIR = Path(__file__).resolve().parent / "strategies"
EVENT_LOADERS = {"insider_buys": data.load_insider_events}


class DataMissing(RuntimeError):
    """The lab's data is not ready: not the strategy's fault, so nothing is recorded."""


def strategy_files(folder: Path = STRATEGY_DIR) -> list[Path]:
    return sorted(p for p in folder.glob("H-*.py"))


def build_context(mod, store: Store, start: str) -> engine.Context:
    events = {name: EVENT_LOADERS[name](store) for name in getattr(mod, "EVENTS", [])}
    for name, ev in events.items():
        if ev is None or ev.empty:
            raise DataMissing(f"no {name} events stored yet; run `python -m lab insiders` and check its log")
    symbols = mod.universe(events) if hasattr(mod, "universe") else None
    if symbols is not None and len(symbols) == 0:
        raise DataMissing(f"the strategy's universe is empty ({', '.join(events) or 'no events'} gave no symbols)")
    panel = data.load_panel(store, symbols, start)
    if panel["close"].empty:
        raise DataMissing(f"no price data loaded for {len(symbols) if symbols is not None else 'all'} symbols "
                          f"(stored years: {list(data.stored_years(store))}); run `python -m lab status`")
    return engine.Context(panel["close"], panel["open"], events)


def test_file(path: Path, store: Store, settings, entries: list[dict] | None = None) -> dict:
    """Full evaluation of one file against the ledger so far (nothing recorded)."""
    entries = ledger.load(store) if entries is None else entries
    mod = engine.load_strategy(path)
    bt = settings.raw["backtest"]
    ctx = build_context(mod, store, settings.history_start)
    res = engine.run(mod, ctx, lag=bt["execution_lag_days"], folds=bt["folds"],
                     train_fraction=bt["train_fraction"], lookahead_checks=bt["lookahead_checks"])
    n_trials = ledger.total_trials(entries) + res["trials"]
    dsr = stats.deflated_sharpe(res["oos_returns"], n_trials,
                                ledger.trial_sharpes(entries) + [res["oos"]["per_day_sharpe"]])
    verdict = gates.judge(res, dsr)
    res.pop("oos_returns")
    return {"file": path.name, "hash": engine.file_hash(path), "name": mod.NAME, "card": mod.CARD,
            "hypothesis": getattr(mod, "HYPOTHESIS", ""), "params": mod.PARAMS, "costs": mod.COSTS,
            "trials": res["trials"], "trials_total": n_trials, "deflated_sharpe": round(dsr, 4),
            "per_day_sharpe": res["oos"]["per_day_sharpe"], **verdict, "result": res}


def pending(store: Store, folder: Path = STRATEGY_DIR) -> list[Path]:
    entries = ledger.load(store)
    return [p for p in strategy_files(folder) if not ledger.seen(entries, engine.file_hash(p))]


def run_new(store: Store, settings, folder: Path = STRATEGY_DIR, only: str | None = None) -> list[dict]:
    """Tests every strategy file whose exact contents are not in the ledger yet (or just `only`)."""
    entries = ledger.load(store)
    done = []
    for path in strategy_files(folder):
        if only is not None and path.name != only:
            continue
        h = engine.file_hash(path)
        if ledger.seen(entries, h):
            continue
        try:
            entry = test_file(path, store, settings, entries)
        except DataMissing as e:
            log.error("strategy %s not tested, data missing: %s", path.name, e)
            continue
        except Exception as e:  # a broken file is a failed trial, not a crash of the night
            log.exception("strategy %s failed", path.name)
            entry = {"file": path.name, "hash": h, "name": path.stem, "card": path.stem.split("_")[0],
                     "trials": 1, "verdict": "KILL", "failed": [{"gate": "runs", "why": str(e)[:300]}],
                     "per_day_sharpe": None}
        entries = ledger.append(store, entries, entry)
        done.append(entry)
        log.info("%s: %s", path.name, entry["verdict"])
    return done


def summary_markdown(entries: list[dict]) -> str:
    lines = ["# Lab ledger", "",
             f"{len(entries)} strategies tested, {ledger.total_trials(entries)} trials counted, "
             f"{sum(e['verdict'] == 'PASS' for e in entries)} passed.", "",
             "| Tested | Card | Strategy | Verdict | OOS Sharpe | OOS t | Deflated Sharpe | Max DD | Trades | Failed gates |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    for e in reversed(entries):
        o = (e.get("result") or {}).get("oos", {})
        failed = "; ".join(f"{f['gate']}: {f['why']}" for f in e.get("failed", [])) or "none"
        lines.append(f"| {e.get('tested_at', '')[:10]} | {e['card']} | {e['name']} | {e['verdict']} | "
                     f"{o.get('sharpe', '')} | {o.get('t_stat', '')} | {e.get('deflated_sharpe', '')} | "
                     f"{o.get('max_drawdown', '')} | {o.get('trades', '')} | {failed} |")
    return "\n".join(lines) + "\n"


PUBLIC_KEY = "ledger/public.json"


def write_summary(store: Store, data_dir: Path | None = None) -> str:
    """The ledger summary, to the store and (with data_dir) a local copy the dashboard serves
    read-only at /api/lab, which is how Claude's weekly run sees the record."""
    entries = ledger.load(store)
    md = summary_markdown(entries)
    store.put_bytes("ledger/summary.md", md.encode())
    if data_dir is not None:
        out = Path(data_dir) / PUBLIC_KEY
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_suffix(".tmp")
        tmp.write_text(json.dumps({"summary": md, "entries": entries}, default=str))
        tmp.replace(out)
    return md
