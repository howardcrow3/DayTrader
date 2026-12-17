"""Phase 1 jobs: unadjusted bars, corporate actions, ticker observations, the security master.

Every job is resumable: finished pieces are skipped, so a cut-off run picks up where it stopped.

  norm/bars_daily_raw/<year>/p<nnnn>.parquet       Alpaca adjustment=raw, listed symbols incl. delisted
  norm/bars_daily_raw/<year>/u<yyyymmdd>.parquet   nightly top-ups
  norm/corporate_actions/month=YYYY-MM.parquet     one file per month of actions (recent.parquet: last 45 days)
  raw/alpaca/corporate_actions/YYYY-MM.json        the API's pages as received
  norm/ticker_obs/<y>q<q>.parquet                  (cik, symbol) seen on SEC Form 3/4/5 filings that quarter
  norm/ticker_obs/current.parquet                  today's SEC ticker list
  raw/sec/company_tickers/fetched=YYYY-MM-DD.json  that list as received
  norm/security_master/master.parquet              the current master (+ history/master-YYYYMMDD.parquet)
  universe/assets.parquet                          Alpaca's asset list (active and inactive)
"""
from __future__ import annotations

import datetime as dt
import json
import logging

import pandas as pd

from lab import data as lab_data
from lab.sources import sec_form345
from lab.sources.alpaca_bars import Client
from lab.store import Store

from . import master as master_mod, pit, prices
from .sources import alpaca_actions, sec_tickers

log = logging.getLogger("lake.jobs")
MASTER = "norm/security_master/master.parquet"
OBS = "norm/ticker_obs"


def _today(today: dt.date | None) -> dt.date:
    return today or dt.date.today()


# -- bars ------------------------------------------------------------------------------------------
def assets(store: Store, client: Client, refresh: bool = False) -> pd.DataFrame:
    a = None if refresh else store.get_frame("universe/assets.parquet")
    return a if a is not None else lab_data.refresh_assets(store, client)


def bars_backfill(store: Store, client: Client, start: str, today: dt.date | None = None) -> list[int]:
    return lab_data.backfill(store, client, start, today, root=prices.RAW_ROOT, adjustment="raw",
                             assets=assets(store, client))


def bars_update(store: Store, client: Client, today: dt.date | None = None) -> int:
    return lab_data.update_recent(store, client, today=today, root=prices.RAW_ROOT, adjustment="raw",
                                  assets=assets(store, client, refresh=True))


# -- corporate actions -----------------------------------------------------------------------------
def months(start: str, today: dt.date) -> list[str]:
    """Whole months from start through last month, as YYYY-MM."""
    first = pd.Period(start[:7], "M")
    last = pd.Period(today.strftime("%Y-%m"), "M") - 1
    return [str(p) for p in pd.period_range(first, last, freq="M")] if last >= first else []


def actions_backfill(store: Store, client: Client, start: str, today: dt.date | None = None) -> int:
    rows = 0
    for m in months(start, _today(today)):
        key = f"{prices.ACTIONS}/month={m}.parquet"
        if store.exists(key):
            continue
        p = pd.Period(m, "M")
        df, pages = alpaca_actions.fetch(client, p.start_time.strftime("%Y-%m-%d"), p.end_time.strftime("%Y-%m-%d"))
        store.put_json(f"raw/alpaca/corporate_actions/{m}.json", pages)
        store.put_frame(key, df)
        rows += len(df)
        log.info("actions %s: %d", m, len(df))
    return rows


def actions_update(store: Store, client: Client, today: dt.date | None = None, days: int = 45) -> int:
    t = _today(today)
    df, pages = alpaca_actions.fetch(client, (t - dt.timedelta(days=days)).isoformat(), t.isoformat())
    store.put_json(f"raw/alpaca/corporate_actions/recent-{t:%Y%m%d}.json", pages)
    store.put_frame(f"{prices.ACTIONS}/recent.parquet", df)
    return len(df)


# -- ticker observations ---------------------------------------------------------------------------
def tickers_update(store: Store, user_agent: str, start_year: int, today: dt.date | None = None) -> list[str]:
    if not user_agent:
        raise SystemExit("Set SEC_USER_AGENT to your name and email.")
    t = _today(today)
    added = []
    for y, q in sec_form345.quarters(start_year, pd.Timestamp(t)):
        key = f"{OBS}/{y}q{q}.parquet"
        if store.exists(key):
            continue
        data = sec_form345.download(y, q, user_agent)
        if data is None:
            log.info("SEC %sq%s not published yet", y, q)
            continue
        store.put_frame(key, sec_tickers.parse_form345(data))
        del data
        added.append(key)
    raw = sec_tickers.fetch_current(user_agent)
    store.put_bytes(f"raw/sec/company_tickers/fetched={t:%Y-%m-%d}.json", raw)
    store.put_frame(f"{OBS}/current.parquet", sec_tickers.parse_current(json.loads(raw), t.isoformat()))
    return added


def load_obs(store: Store) -> pd.DataFrame:
    parts = [store.get_frame(k) for k in store.keys(OBS + "/") if k.endswith(".parquet")]
    parts = [p for p in parts if p is not None and len(p)]
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=sec_tickers.OBS)


# -- master ----------------------------------------------------------------------------------------
def fill_symbols(lab_store: Store | None) -> list[str]:
    if lab_store is None:
        return []
    f = lab_store.get_frame("bars/dolthub/fill.parquet", columns=["symbol"])
    return sorted(set(f["symbol"].astype(str))) if f is not None else []


def build_master(store: Store, lab_store: Store | None = None, today: dt.date | None = None) -> pd.DataFrame:
    a = store.get_frame("universe/assets.parquet")
    a = a if a is not None else pd.DataFrame(columns=["symbol", "name", "exchange", "status"])
    listed = sorted(set(lab_data.listed(a)) | set(fill_symbols(lab_store)))
    names = dict(zip(a["symbol"].astype(str), a["name"].astype(str)))
    m = master_mod.build(load_obs(store), listed, prices.load_actions(store), names)
    store.put_frame(MASTER, m)
    store.put_frame(f"norm/security_master/history/master-{_today(today):%Y%m%d}.parquet", m)
    log.info("master: %d rows, %d securities", len(m), m["security_id"].nunique())
    return m


def load_master(store: Store) -> pd.DataFrame:
    m = store.get_frame(MASTER)
    if m is None:
        raise SystemExit("No security master yet: run `python -m lake master`.")
    return m


# -- checks ----------------------------------------------------------------------------------------
def check_delisted(store: Store, lab_store: Store | None, probes: list[str]) -> list[dict]:
    """For each probe symbol: its security id(s), symbols, and the bars found across ticker changes."""
    m = load_master(store)
    fill = lab_store.get_frame("bars/dolthub/fill.parquet") if lab_store is not None else None
    ids = sorted(set(m.loc[m["symbol"].isin(probes), "security_id"]))
    raw = prices.read_raw(store, sorted(set(m.loc[m["security_id"].isin(ids), "symbol"])))
    out = []
    for p in probes:
        sids = sorted(set(m.loc[m["symbol"] == p, "security_id"]))
        for sid in sids or [None]:
            row = {"probe": p, "security_id": sid}
            if sid:
                rows = m[m["security_id"] == sid]
                h = prices.history(store, m, sid, fill=fill, raw=raw)
                row.update({"cik": None if pd.isna(rows["cik"].iloc[0]) else int(rows["cik"].iloc[0]),
                            "symbols": [f"{r.symbol} {r.valid_from}..{r.valid_to}" for r in rows.itertuples()],
                            "bars": len(h), "first": h["date"].min() if len(h) else None,
                            "last": h["date"].max() if len(h) else None,
                            "sources": sorted(set(h["source"])) if len(h) else []})
            out.append(row)
    return out


def check_pit(store: Store, lab_store: Store | None, symbols: list[str], n: int = 6) -> dict:
    """Cut-and-rebuild check on the adjusted history of a few securities (empty `failed` = clean)."""
    m = load_master(store)
    actions = prices.load_actions(store)
    fill = lab_store.get_frame("bars/dolthub/fill.parquet") if lab_store is not None else None
    today = dt.date.today().isoformat()
    sids = sorted({sid for s in symbols if (sid := master_mod.resolve(m, s, today))})
    raw = prices.read_raw(store, sorted(set(m.loc[m["security_id"].isin(sids), "symbol"])))
    report = {"checked": [], "failed": {}}
    for sid in sids:
        h = prices.history(store, m, sid, fill=fill, raw=raw)
        if not len(h):
            continue
        bad = pit.check_prices(h, actions, pit.cutoffs(h, n))
        report["checked"].append(sid)
        if bad:
            report["failed"][sid] = bad
    return report
