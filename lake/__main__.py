"""python -m lake <command>

  news-archive   copy headlines the dashboard stored since the last run into the lake (hourly)
  status         what the lake holds: news rows, months, last run
"""
from __future__ import annotations

import argparse
import json
import logging
import sys

from . import news, settings as settings_mod


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m lake", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=["news-archive", "status"])
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    s = settings_mod.load()
    store = settings_mod.store(s)
    if args.command == "news-archive":
        news.archive(store, s.dashboard_db, s.raw.get("news", {}))
    elif args.command == "status":
        months = sorted({k.split("/")[2] + "/" + k.split("/")[3] for k in store.keys(news.TABLE + "/")
                         if k.endswith(".parquet")})
        print(json.dumps({"news_state": store.get_json(news.STATE), "news_months": months}, indent=1, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
