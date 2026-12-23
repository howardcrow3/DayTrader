"""python -m lab <command>

  backfill         download daily bars since history_start (resumes)
  update           last 10 days of bars + new SEC insider quarters
  refresh-history  re-read all prices of stocks whose adjusted history changed (splits)
  insiders         SEC Form 4 purchase history since history_start
  fill-delisted    Tiingo (then DoltHub) bars for delisted symbols Alpaca lacks
  trim-fill        cut stored fills a few days after each delisting
  check-delisted   show which sources have the probe symbols (SIVB, BBBY, ...)
  test FILE        evaluate one strategy file, record nothing
  run              test every strategy file not yet in the ledger, record it (one process each)
  run-one NAME     test and record one strategy file, if not yet in the ledger
  diagnose CARD    what drove a recorded result, and are its prices right? (never changes the ledger)
  report           print and store the ledger summary
  nightly          backfill if missing, update, refresh-history, fill-delisted, run, report, breadth
  breadth          market breadth from the stored bars, for the dashboard
  status           what is stored: bars per year, insider quarters, ledger
  drop-data-errors remove ledger entries recorded only because price data was missing
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import subprocess
import sys
from pathlib import Path

from . import breadth, data, diagnose, ledger, runner, settings as settings_mod
from .store import from_settings


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m lab", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command")
    ap.add_argument("path", nargs="?")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    s = settings_mod.load()
    store = from_settings(s)
    cmd = args.command

    def alpaca():
        from .sources.alpaca_bars import Client
        return Client(s.alpaca_key, s.alpaca_secret)

    def fill():
        ev = data.load_insider_events(store)
        assets = store.get_frame("universe/assets.parquet")
        inactive = set(assets.loc[assets["status"] == "inactive", "symbol"]) if assets is not None else set()
        probes = list(s.raw["data"]["delisted_probe"])
        # probes first, then delisted insider names by total dollars bought (most relevant first)
        ranked = (ev[ev["symbol"].isin(inactive)].groupby("symbol")["value"].sum()
                  .sort_values(ascending=False).index.tolist()) if len(ev) else []
        wanted = probes + [x for x in ranked if x not in probes]
        d = s.raw["data"]
        data.fill_delisted(store, wanted, d["dolthub_db"], s.history_start,
                           max_symbols=int(d.get("fill_max_symbols", 25)),
                           tiingo_token=os.environ.get("TIINGO_API_KEY"),
                           tiingo_budget=int(d.get("tiingo_monthly_budget", 200)),
                           tiingo_per_hour=int(d.get("tiingo_per_hour", 20)),
                           tiingo_per_day=int(d.get("tiingo_per_day", 300)),
                           aliases=dict(d.get("tiingo_aliases", {})))

    if cmd == "backfill":
        print("years written:", data.backfill(store, alpaca(), s.history_start))
    elif cmd == "update":
        print("bars:", data.update_recent(store, alpaca()))
        print("insider quarters:", data.update_insider_events(store, s.sec_user_agent, int(s.history_start[:4])))
    elif cmd == "refresh-history":
        done = data.refresh_history(store, alpaca(), s.history_start)
        print(f"histories refreshed: {len(done)}", " ".join(done[:50]))
    elif cmd == "insiders":
        print("insider quarters:", data.update_insider_events(store, s.sec_user_agent, int(s.history_start[:4])))
    elif cmd == "fill-delisted":
        fill()
    elif cmd == "trim-fill":
        before = store.get_frame("bars/dolthub/fill.parquet")
        if before is not None and len(before):
            after = data.trim_fill(before)
            store.put_frame("bars/dolthub/fill.parquet", after)
            print(f"fill rows: {len(before):,} -> {len(after):,}")
    elif cmd == "check-delisted":
        print(data.coverage(store, s.raw["data"]["delisted_probe"]).to_string(index=False))
    elif cmd == "test":
        if not args.path:
            ap.error("test needs a strategy file")
        print(json.dumps(runner.test_file(Path(args.path), store, s), indent=1, default=str))
    elif cmd == "run":
        # One process per strategy: if one is killed for memory, the others still run, and
        # nothing is recorded for it (it is tried again next time, not counted as a KILL).
        for path in runner.pending(store):
            code = subprocess.run([sys.executable, "-m", "lab", "run-one", path.name]).returncode
            if code:
                why = "killed, most likely out of memory" if code < 0 or code == 137 else f"exit {code}"
                logging.getLogger("lab").error("strategy %s not recorded: %s", path.name, why)
    elif cmd == "run-one":
        if not args.path:
            ap.error("run-one needs a strategy file name")
        for e in runner.run_new(store, s, only=Path(args.path).name):
            print(e["file"], e["verdict"], [f["gate"] for f in e.get("failed", [])])
    elif cmd == "diagnose":
        if not args.path:
            ap.error("diagnose needs a card id, e.g. H-0001")
        from lake import settings as lake_settings
        out = diagnose.diagnose(store, lake_settings.store(lake_settings.load()), s, args.path)
        store.put_json(f"diagnostics/{out['card']}.json", out)
        print(diagnose.text(out))
    elif cmd == "report":
        print(runner.write_summary(store, s.data_dir))
    elif cmd == "breadth":
        out = breadth.write(store, s.data_dir)
        print(json.dumps(out["latest"]) if out else "not enough bars stored yet")
    elif cmd == "status":
        for year in data.stored_years(store) or []:
            keys = data.bar_keys(store, year)
            sym = data.read_bars(store, range(year, year + 1), None, ["symbol"])["symbol"]
            print(f"bars {year}: {len(keys)} files, {len(sym):,} rows, {sym.nunique():,} symbols, "
                  f"done={store.exists(f'bars/alpaca/{year}/_done.json')}")
        print("no bars stored" if not len(data.stored_years(store)) else "")
        probe = ["SPY", "AAPL", "XLK", "XLB"] + list(s.raw["data"]["delisted_probe"])
        print(data.coverage(store, probe).to_string(index=False))
        q = store.keys("events/insider_buys/")
        ev = data.load_insider_events(store)
        print(f"insider quarters: {len(q)} files, {len(ev):,} purchases, {ev['symbol'].nunique():,} symbols, "
              f"latest filed {ev['filed'].max() if len(ev) else None}")
        print(f"ledger: {len(ledger.load(store))} entries")
    elif cmd == "drop-data-errors":
        entries = ledger.load(store)
        keep = [e for e in entries if not any(f.get("gate") == "runs" and "no price data loaded" in f.get("why", "")
                                             for f in e.get("failed", []))]
        store.put_json(ledger.KEY, keep)
        print(f"removed {len(entries) - len(keep)} entries; {len(keep)} remain")
        runner.write_summary(store, s.data_dir)
    elif cmd == "nightly":
        # Each step in its own process, so memory one step used is back with the
        # system before the next starts (the server has 1 GB, shared with the dashboard).
        def step(name: str, must: bool) -> None:
            code = subprocess.run([sys.executable, "-m", "lab", name]).returncode
            if code:
                logging.getLogger("lab").error("step %s exited %d%s", name, code, "" if must else "; continuing")
                if must:
                    raise SystemExit(code)
        step("backfill", True)       # no-op once history is stored
        step("update", True)
        step("refresh-history", False)  # works from the stored files, so a failure is made up the next night
        step("fill-delisted", False)  # a Tiingo or DoltHub outage must not stop the backtests
        step("run", True)
        step("report", False)
        step("breadth", False)        # for the dashboard; never a reason to fail the night
    else:
        ap.error(f"unknown command {cmd}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
