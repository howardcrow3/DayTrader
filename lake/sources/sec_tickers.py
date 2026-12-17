"""Which ticker each SEC registrant (CIK) traded under, and when.

The SEC publishes no ticker history, but every Form 3, 4 and 5 states the issuer's CIK and its
trading symbol on the filing date. The quarterly Form 3/4/5 data sets (the same files the lab's
insider job reads) therefore give dated (CIK, symbol) observations for nearly every listed company.
Banks that file with the FDIC instead (First Republic, Signature) are absent; the master falls back
to a symbol id for those.

company_tickers.json adds today's mapping, including companies with no insider filings.
"""
from __future__ import annotations

import io
import json
import zipfile

import httpx
import pandas as pd

from lab.sources.sec_form345 import _table

CURRENT = "https://www.sec.gov/files/company_tickers.json"
OBS = ["cik", "symbol", "first", "last", "n", "name", "src"]


def clean_symbol(s: pd.Series) -> pd.Series:
    s = s.fillna("").astype(str).str.strip().str.upper().str.replace(".", "-", regex=False)
    return s.where(s.str.fullmatch(r"[A-Z][A-Z\-]{0,9}"), "")


def parse_form345(data: bytes) -> pd.DataFrame:
    """(cik, symbol) with the first and last filing date seen in this quarter's data set."""
    sub = _table(zipfile.ZipFile(io.BytesIO(data)), "SUBMISSION")
    df = pd.DataFrame({
        "cik": pd.to_numeric(sub["ISSUERCIK"], errors="coerce"),
        "symbol": clean_symbol(sub["ISSUERTRADINGSYMBOL"]),
        "filed": pd.to_datetime(sub["FILING_DATE"], format="mixed", errors="coerce").dt.strftime("%Y-%m-%d"),
        "name": sub.get("ISSUERNAME", pd.Series("", index=sub.index)).fillna("").astype(str).str.strip(),
    }).dropna(subset=["cik", "filed"])
    df = df[(df["symbol"] != "") & (df["symbol"] != "NONE") & (df["symbol"] != "N-A")]
    df["cik"] = df["cik"].astype("int64")
    out = df.sort_values("filed").groupby(["cik", "symbol"], as_index=False).agg(
        first=("filed", "min"), last=("filed", "max"), n=("filed", "size"), name=("name", "last"))
    out["src"] = "form345"
    return out[OBS]


def parse_current(payload: dict, today: str) -> pd.DataFrame:
    rows = [(int(v["cik_str"]), v.get("ticker", ""), v.get("title", "")) for v in payload.values()]
    df = pd.DataFrame(rows, columns=["cik", "symbol", "name"])
    df["symbol"] = clean_symbol(df["symbol"])
    df = df[df["symbol"] != ""].drop_duplicates(["cik", "symbol"])
    df["first"] = df["last"] = today
    df["n"] = 1
    df["src"] = "sec_current"
    return df[OBS].reset_index(drop=True)


def fetch_current(user_agent: str, http: httpx.Client | None = None) -> bytes:
    http = http or httpx.Client(timeout=60, headers={"User-Agent": user_agent})
    r = http.get(CURRENT)
    r.raise_for_status()
    json.loads(r.content)  # fail here, not later, on an HTML error page
    return r.content
