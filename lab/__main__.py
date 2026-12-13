"""python -m lab <command>

  backfill         download daily bars since history_start (resumes)
  update           last 10 days of bars + new SEC insider quarters
  insiders         SEC Form 4 purchase history since history_start
  fill-delisted    DoltHub bars for delisted symbols Alpaca lacks
  check-delisted   show which sources have the probe symbols (SIVB, BBBY, ...)
  test FILE        evaluate one strategy file, record nothing
  run              test every strategy file not yet in the ledger, record it
  report           print and store the ledger summary
  nightly          backfill if missing, update, fill-delisted, run, report
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from . import data, ledger, runner, settings as settings_mod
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
        wanted = set(s.raw["data"]["delisted_probe"]) | (set(ev["symbol"]) & inactive)
        data.fill_from_dolthub(store, sorted(wanted), s.raw["data"]["dolthub_db"], s.history_start)

    if cmd == "backfill":
        print("years written:", data.backfill(store, alpaca(), s.history_start))
    elif cmd == "update":
        print("bars:", data.update_recent(store, alpaca()))
        print("insider quarters:", data.update_insider_events(store, s.sec_user_agent, int(s.history_start[:4])))
    elif cmd == "insiders":
        print("insider quarters:", data.update_insider_events(store, s.sec_user_agent, int(s.history_start[:4])))
    elif cmd == "fill-delisted":
        fill()
    elif cmd == "check-delisted":
        print(data.coverage(store, s.raw["data"]["delisted_probe"]).to_string(index=False))
    elif cmd == "test":
        if not args.path:
            ap.error("test needs a strategy file")
        print(json.dumps(runner.test_file(Path(args.path), store, s), indent=1, default=str))
    elif cmd == "run":
        for e in runner.run_new(store, s):
            print(e["file"], e["verdict"], [f["gate"] for f in e.get("failed", [])])
    elif cmd == "report":
        print(runner.write_summary(store))
    elif cmd == "nightly":
        client = alpaca()
        data.backfill(store, client, s.history_start)  # no-op once history is stored
        data.update_recent(store, client)
        data.update_insider_events(store, s.sec_user_agent, int(s.history_start[:4]))
        try:
            fill()  # a DoltHub outage must not stop the backtests
        except Exception:
            logging.getLogger("lab").exception("DoltHub fill failed; continuing without it")
        runner.run_new(store, s)
        runner.write_summary(store)
        print(f"ledger: {len(ledger.load(store))} entries")
    else:
        ap.error(f"unknown command {cmd}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
