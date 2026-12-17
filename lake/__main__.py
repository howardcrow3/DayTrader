"""python -m lake <command>

  news-archive      copy headlines the dashboard stored since the last run into the lake (hourly)
  bars-backfill     unadjusted daily bars since history_start for every listed symbol (resumes)
  bars-update       the last 10 days of unadjusted bars for active symbols
  actions-backfill  corporate actions (splits, dividends, ticker changes) by month (resumes)
  actions-update    corporate actions of the last 45 days
  tickers           SEC ticker observations: new Form 3/4/5 quarters plus today's ticker list
  master            rebuild the security master from the above
  check-delisted    show how the probe symbols (SIVB, BBBY, ...) resolve and what bars they have
  check-pit         cut-and-rebuild look-ahead check on adjusted prices of the probe names
  nightly           backfills if missing, then updates, master and both checks (the server's run)
  status            what the lake holds
"""
from __future__ import annotations

import argparse
import json
import logging
import sys

from . import jobs, news, settings as settings_mod

COMMANDS = ["news-archive", "bars-backfill", "bars-update", "actions-backfill", "actions-update", "tickers",
            "master", "check-delisted", "check-pit", "nightly", "status"]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m lake", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=COMMANDS)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    s = settings_mod.load()
    store = settings_mod.store(s)
    cfg = s.raw.get("prices", {})
    cmd = args.command

    if cmd == "news-archive":
        news.archive(store, s.dashboard_db, s.raw.get("news", {}))
        return 0
    if cmd == "status":
        months = sorted({"/".join(k.split("/")[2:4]) for k in store.keys(news.TABLE + "/") if k.endswith(".parquet")})
        m = store.get_frame(jobs.MASTER)
        print(json.dumps({
            "news_state": store.get_json(news.STATE), "news_months": months,
            "raw_bar_years": list(jobs.prices.years(store)),
            "action_files": len(store.keys(jobs.prices.ACTIONS + "/")),
            "ticker_obs_files": len(store.keys(jobs.OBS + "/")),
            "master": None if m is None else {"rows": len(m), "securities": int(m["security_id"].nunique()),
                                              "by_source": m.groupby("id_source")["security_id"].nunique().to_dict()},
        }, indent=1, default=str))
        return 0

    lab_store = settings_mod.lab_store()

    def client():
        from lab.sources.alpaca_bars import Client
        return Client(s.alpaca_key, s.alpaca_secret)

    start = cfg.get("history_start", "2016-01-01")
    if cmd == "bars-backfill":
        jobs.bars_backfill(store, client(), start)
    elif cmd == "bars-update":
        jobs.bars_update(store, client())
    elif cmd == "actions-backfill":
        jobs.actions_backfill(store, client(), start)
    elif cmd == "actions-update":
        jobs.actions_update(store, client())
    elif cmd == "tickers":
        jobs.tickers_update(store, s.sec_user_agent, int(cfg.get("tickers_start_year", 2012)))
    elif cmd == "master":
        jobs.build_master(store, lab_store)
    elif cmd == "check-delisted":
        print(json.dumps(jobs.check_delisted(store, lab_store, list(cfg.get("delisted_probe", []))), indent=1, default=str))
    elif cmd == "check-pit":
        r = jobs.check_pit(store, lab_store, list(cfg.get("pit_probe", [])))
        print(json.dumps(r, indent=1))
        return 1 if r["failed"] else 0
    elif cmd == "nightly":
        c = client()
        errors = {}

        def step(name, fn, *a):
            # one source failing (a plan limit, an SEC outage) must not stop the others
            try:
                fn(*a)
            except Exception as e:  # noqa: BLE001
                logging.getLogger("lake").exception("%s failed", name)
                errors[name] = f"{type(e).__name__}: {e}"[:300]

        step("bars-backfill", jobs.bars_backfill, store, c, start)
        step("bars-update", jobs.bars_update, store, c)
        step("actions-backfill", jobs.actions_backfill, store, c, start)
        step("actions-update", jobs.actions_update, store, c)
        step("tickers", jobs.tickers_update, store, s.sec_user_agent, int(cfg.get("tickers_start_year", 2012)))
        jobs.build_master(store, lab_store)
        delisted = jobs.check_delisted(store, lab_store, list(cfg.get("delisted_probe", [])))
        r = jobs.check_pit(store, lab_store, list(cfg.get("pit_probe", [])))
        result = {"errors": errors, "delisted": delisted, "pit": r}
        store.put_json("_state/checks.json", result)
        print(json.dumps(result, indent=1, default=str))
        return 1 if r["failed"] or errors else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
