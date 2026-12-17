"""The security master: one permanent id per security, and which symbol it traded under when.

Tickers change (FB became META) and are reused (a symbol freed by a failed company goes to a new
listing), so no other table should join on a symbol alone. Each row of the master says that from
valid_from to valid_to, `symbol` meant `security_id`.

Ids:
  C<10-digit CIK>           a company's main security, kept across ticker changes
  C<10-digit CIK>-<SYMBOL>  a second share class trading at the same time (GOOG beside GOOGL)
  S-<SYMBOL>                no CIK found: ETFs, funds, FDIC-registered banks. Carried across a
                            ticker change when Alpaca reports the name change.

How rows are built (`build`):
  1. Ticker observations: (cik, symbol, first seen, last seen, count) from SEC insider filings and
     today's SEC ticker list. A pair seen on only one filing is dropped as a likely typo, unless it
     is today's mapping.
  2. A symbol used by several CIKs over time is split between them: each CIK holds it from its first
     observation until the next CIK's first observation. The earliest holder's window starts in 1900,
     so bars a vendor stores under a later ticker still find their company.
  3. Within one CIK, symbols whose observed spans overlap by more than OVERLAP_DAYS are separate
     share classes; otherwise a later symbol continues the earlier one (a ticker change).
  4. Listed symbols with no CIK get S- ids; Alpaca name changes link an old S- symbol to its new one.

The master is today's best knowledge of the past. It identifies securities; it must not be used as a
feature (a row's valid_to or status reveals the future).
"""
from __future__ import annotations

import pandas as pd

OVERLAP_DAYS = 180
START, END = "1900-01-01", "9999-12-31"
COLUMNS = ["security_id", "cik", "symbol", "valid_from", "valid_to", "obs_first", "obs_last", "name", "id_source"]


def _day_before(d: str) -> str:
    return (pd.Timestamp(d) - pd.Timedelta(days=1)).strftime("%Y-%m-%d")


def clean_obs(obs: pd.DataFrame) -> pd.DataFrame:
    """One row per (cik, symbol): earliest first, latest last, total count; typos dropped."""
    g = obs.groupby(["cik", "symbol"], as_index=False).agg(
        first=("first", "min"), last=("last", "max"), n=("n", "sum"), name=("name", "last"),
        current=("src", lambda s: bool((s == "sec_current").any())))
    keep = (g["n"] >= 2) | g["current"]
    return g[keep].reset_index(drop=True)


def symbol_windows(obs: pd.DataFrame) -> pd.DataFrame:
    """Who held each symbol when: (cik, symbol, valid_from, valid_to)."""
    rows = []
    for sym, g in obs.sort_values("first").groupby("symbol", sort=False):
        g = g.reset_index(drop=True)
        # a CIK seen only inside another's span, far less often, is a filer's mistake
        big = g["n"].max()
        g = g[~((g["n"] < 0.1 * big) & g.apply(lambda r: ((g["first"] <= r["first"]) & (g["last"] >= r["last"])
                                                         & (g["n"] == big)).any(), axis=1))]
        g = g.reset_index(drop=True)
        for i, r in g.iterrows():
            frm = START if i == 0 else r["first"]
            to = _day_before(g.loc[i + 1, "first"]) if i + 1 < len(g) else END
            if to < frm:
                continue
            rows.append({"cik": int(r["cik"]), "symbol": sym, "valid_from": frm, "valid_to": to,
                         "obs_first": r["first"], "obs_last": r["last"], "name": r["name"]})
    return pd.DataFrame(rows, columns=["cik", "symbol", "valid_from", "valid_to", "obs_first", "obs_last", "name"])


def assign_ids(win: pd.DataFrame) -> pd.DataFrame:
    """security_id per window: ticker changes continue a chain, overlapping symbols start a new one."""
    out = []
    for cik, g in win.sort_values(["obs_first", "symbol"]).groupby("cik", sort=False):
        chains: list[dict] = []   # {"id", "last"}
        sym_chain: dict[str, str] = {}
        for _, r in g.iterrows():
            if r["symbol"] in sym_chain:
                sid = sym_chain[r["symbol"]]
            else:
                free = [c for c in chains if pd.Timestamp(c["last"]) - pd.Timestamp(r["obs_first"])
                        <= pd.Timedelta(days=OVERLAP_DAYS)]
                base = f"C{int(cik):010d}"
                if free:
                    c = max(free, key=lambda c: c["last"])
                elif not chains:
                    c = {"id": base, "last": r["obs_last"]}
                    chains.append(c)
                else:
                    c = {"id": f"{base}-{r['symbol']}", "last": r["obs_last"]}
                    chains.append(c)
                sid = sym_chain[r["symbol"]] = c["id"]
            for c in chains:
                if c["id"] == sid:
                    c["last"] = max(c["last"], r["obs_last"])
            out.append({**r.to_dict(), "security_id": sid, "id_source": "cik"})
    return pd.DataFrame(out)


def symbol_only(symbols: list[str], covered: set[str], name_changes: pd.DataFrame,
                names: dict[str, str]) -> pd.DataFrame:
    """S- ids for listed symbols no CIK claims; a name change carries the old id to the new symbol."""
    rows, owner = [], {}
    nc = name_changes.dropna(subset=["symbol", "new_symbol"]).sort_values("known_at") \
        if len(name_changes) else name_changes
    for _, a in nc.iterrows():
        old, new, day = a["symbol"], a["new_symbol"], str(a["known_at"])[:10]
        if old in covered or new in covered:
            continue
        sid = owner.get(old, f"S-{old}")
        owner[old] = owner[new] = sid
        rows.append({"security_id": sid, "cik": None, "symbol": old, "valid_from": START,
                     "valid_to": _day_before(day), "obs_first": None, "obs_last": day,
                     "name": names.get(old, ""), "id_source": "symbol"})
        rows.append({"security_id": sid, "cik": None, "symbol": new, "valid_from": day, "valid_to": END,
                     "obs_first": day, "obs_last": None, "name": names.get(new, ""), "id_source": "symbol"})
    linked = {r["symbol"] for r in rows}
    for s in sorted(set(symbols) - covered - linked):
        rows.append({"security_id": f"S-{s}", "cik": None, "symbol": s, "valid_from": START, "valid_to": END,
                     "obs_first": None, "obs_last": None, "name": names.get(s, ""), "id_source": "symbol"})
    return pd.DataFrame(rows, columns=COLUMNS)


def build(obs: pd.DataFrame, listed_symbols: list[str], actions: pd.DataFrame,
          names: dict[str, str] | None = None) -> pd.DataFrame:
    names = names or {}
    clean = clean_obs(obs)
    win = symbol_windows(clean)
    ided = assign_ids(win) if len(win) else pd.DataFrame(columns=COLUMNS)
    nc = actions[actions["type"] == "name_change"] if len(actions) else actions
    rest = symbol_only(listed_symbols, set(ided["symbol"]) if len(ided) else set(), nc, names)
    out = pd.concat([ided[COLUMNS] if len(ided) else None, rest], ignore_index=True)
    out["cik"] = out["cik"].astype("Int64")
    return out.sort_values(["security_id", "valid_from"]).reset_index(drop=True)


def resolve(master: pd.DataFrame, symbol: str, on: str) -> str | None:
    """The security a symbol meant on a date (YYYY-MM-DD)."""
    m = master[(master["symbol"] == symbol) & (master["valid_from"] <= on) & (master["valid_to"] >= on)]
    return m["security_id"].iloc[0] if len(m) else None
