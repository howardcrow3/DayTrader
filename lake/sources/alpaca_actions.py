"""Corporate actions from Alpaca's market data API: splits, dividends, ticker changes, mergers.

GET https://data.alpaca.markets/v1/corporate-actions?start=&end=&types=&limit=1000&page_token=
answers {"corporate_actions": {"forward_splits": [...], "cash_dividends": [...], ...}, "next_page_token": ...}
(field names from Alpaca's own Python SDK, alpaca.data.models.corporate_actions). How far back the
history goes on the free plan is not documented; `python -m lake actions-backfill` logs empty months.

Every action becomes one row:
  type          forward_split | reverse_split | unit_split | stock_dividend | cash_dividend | spin_off |
                name_change | cash_merger | stock_merger | stock_and_cash_merger | redemption |
                worthless_removal | rights_distribution
  symbol, cusip            the security the action applies to (old symbol for a name change)
  new_symbol, new_cusip    what it becomes, where there is one
  old_rate, new_rate       split ratio (new shares per old), or merger/spin-off rates
  rate                     cash per share (dividends, cash mergers) or stock dividend fraction
  ex_date                  first day prices trade without the entitlement; adjustment applies before it
  effective_date, process_date, record_date, payable_date
  known_at                 ex_date when there is one, else effective_date, else process_date. The
                           declaration date is not given, so this is the conservative choice: an as-of
                           view never applies an action before the market traded on it.
"""
from __future__ import annotations

import logging

import pandas as pd

from lab.sources.alpaca_bars import Client, from_alpaca

URL = "https://data.alpaca.markets/v1/corporate-actions"
TYPES = ["forward_split", "reverse_split", "unit_split", "stock_dividend", "cash_dividend", "spin_off",
         "name_change", "cash_merger", "stock_merger", "stock_and_cash_merger", "redemption",
         "worthless_removal", "rights_distribution"]
COLUMNS = ["type", "symbol", "cusip", "new_symbol", "new_cusip", "old_rate", "new_rate", "rate", "special",
           "ex_date", "effective_date", "process_date", "record_date", "payable_date", "known_at", "action_id"]
DATES = ["ex_date", "effective_date", "process_date", "record_date", "payable_date", "known_at"]
log = logging.getLogger("lake.actions")


def _sym(v):
    return from_alpaca(v) if isinstance(v, str) and v else None


def normalize(kind: str, a: dict) -> dict:
    """One raw action (from the list under its plural type name) as a row."""
    t = kind[:-1] if kind.endswith("s") else kind
    symbol = a.get("symbol") or a.get("old_symbol") or a.get("source_symbol") or a.get("acquiree_symbol")
    cusip = a.get("cusip") or a.get("old_cusip") or a.get("source_cusip") or a.get("acquiree_cusip")
    new_symbol = a.get("new_symbol") or a.get("acquirer_symbol")
    new_cusip = a.get("new_cusip") or a.get("acquirer_cusip")
    old_rate = a.get("old_rate", a.get("source_rate", a.get("acquiree_rate")))
    new_rate = a.get("new_rate", a.get("acquirer_rate"))
    rate = a.get("rate", a.get("cash_rate"))
    known = a.get("ex_date") or a.get("effective_date") or a.get("process_date")
    return {"type": t, "symbol": _sym(symbol), "cusip": cusip, "new_symbol": _sym(new_symbol),
            "new_cusip": new_cusip, "old_rate": old_rate, "new_rate": new_rate, "rate": rate,
            "special": bool(a.get("special", False)),
            "ex_date": a.get("ex_date"), "effective_date": a.get("effective_date"),
            "process_date": a.get("process_date"), "record_date": a.get("record_date"),
            "payable_date": a.get("payable_date"), "known_at": known, "action_id": a.get("id")}


def parse(payload: dict) -> pd.DataFrame:
    rows = [normalize(kind, a) for kind, items in (payload.get("corporate_actions") or {}).items()
            for a in items or []]
    df = pd.DataFrame(rows, columns=COLUMNS)
    for c in ("old_rate", "new_rate", "rate"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    for c in DATES:
        df[c] = df[c].astype("string")
    return df


def fetch(client: Client, start: str, end: str) -> tuple[pd.DataFrame, list[dict]]:
    """All actions processed between start and end (inclusive), every page; also the raw pages."""
    params = {"start": start, "end": end, "types": ",".join(TYPES), "limit": 1000}
    pages, frames, token = [], [], None
    while True:
        if token:
            params["page_token"] = token
        payload = client._get(URL, dict(params))
        pages.append(payload)
        frames.append(parse(payload))
        token = payload.get("next_page_token")
        if not token:
            break
    return pd.concat(frames, ignore_index=True), pages
