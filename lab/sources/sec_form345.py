"""History of insider open-market purchases from the SEC's Form 3/4/5 data sets.

The SEC publishes every Form 3, 4 and 5 as quarterly zip files of tab-separated
tables (SUBMISSION, REPORTINGOWNER, NONDERIV_TRANS, ...). This keeps the same
events the dashboard shows live: code P purchases, acquired (A), summed per
filing, dated by the FILING date (the day the public could know).

Needs SEC_USER_AGENT ("Name email"), as for the dashboard.
"""
from __future__ import annotations

import io
import zipfile

import httpx
import pandas as pd

# The SEC moved the files between paths over time (2026q2 on is under
# datastandardsinnovation); try each, newest location first.
URLS = [
    "https://www.sec.gov/files/datastandardsinnovation/data/insider-transactions-data-sets/{y}q{q}_form345.zip",
    "https://www.sec.gov/files/structureddata/data/insider-transactions-data-sets/{y}q{q}_form345.zip",
    "https://www.sec.gov/files/structureddata/data/form-345-data-sets/{y}q{q}_form345.zip",
]
TOP_ROLE = r"(?i)\b(?:ceo|chief executive|cfo|chief financial|president|chair)"


def _table(z: zipfile.ZipFile, name: str) -> pd.DataFrame:
    member = next(n for n in z.namelist() if n.upper().endswith(name.upper() + ".TSV"))
    with z.open(member) as f:
        return pd.read_csv(f, sep="\t", dtype=str, keep_default_na=False, quoting=3, on_bad_lines="skip")


def parse_zip(data: bytes, min_value: float = 0.0) -> pd.DataFrame:
    """One row per filing with open-market purchases: filed, symbol, value, owner, role, top_role."""
    z = zipfile.ZipFile(io.BytesIO(data))
    sub = _table(z, "SUBMISSION")
    trans = _table(z, "NONDERIV_TRANS")
    owners = _table(z, "REPORTINGOWNER")

    t = trans[(trans["TRANS_CODE"] == "P") & (trans["TRANS_ACQUIRED_DISP_CD"] == "A")].copy()
    t["value"] = pd.to_numeric(t["TRANS_SHARES"], errors="coerce") * pd.to_numeric(t["TRANS_PRICEPERSHARE"],
                                                                                   errors="coerce")
    t = t.dropna(subset=["value"])
    agg = t.groupby("ACCESSION_NUMBER", as_index=False).agg(value=("value", "sum"), trade_date=("TRANS_DATE", "max"))

    cols = ["ACCESSION_NUMBER", "FILING_DATE", "ISSUERTRADINGSYMBOL", "DOCUMENT_TYPE"]
    if "AFF10B5ONE" in sub.columns:
        cols.append("AFF10B5ONE")
    s = sub[cols]
    df = agg.merge(s, on="ACCESSION_NUMBER", how="inner")
    df = df[df["DOCUMENT_TYPE"].isin(["4", "4/A"])]
    if "AFF10B5ONE" in df.columns:  # a purchase under a 10b5-1 plan carries no new information
        df = df[~df["AFF10B5ONE"].str.strip().str.lower().isin(["1", "true", "y", "yes"])]

    o = owners.copy()
    o["role"] = (o.get("RPTOWNER_RELATIONSHIP", "") + " " + o.get("RPTOWNER_TITLE", "")).str.strip()
    o = o.groupby("ACCESSION_NUMBER", as_index=False).agg(owner=("RPTOWNERNAME", "first"), role=("role", "first"))
    df = df.merge(o, on="ACCESSION_NUMBER", how="left")

    df["filed"] = pd.to_datetime(df["FILING_DATE"], format="mixed", errors="coerce").dt.strftime("%Y-%m-%d")
    df["trade_date"] = pd.to_datetime(df["trade_date"], format="mixed", errors="coerce").dt.strftime("%Y-%m-%d")
    df["symbol"] = df["ISSUERTRADINGSYMBOL"].str.strip().str.upper().str.replace(".", "-", regex=False)
    df = df[(df["symbol"].str.len() > 0) & (df["symbol"] != "NONE") & df["filed"].notna()]
    df = df[df["value"] >= min_value]
    df["role"] = df["role"].fillna("")
    df["top_role"] = df["role"].str.contains(TOP_ROLE, regex=True)
    out = df.rename(columns={"ACCESSION_NUMBER": "accession"})
    return out[["accession", "filed", "trade_date", "symbol", "value", "owner", "role", "top_role"]] \
        .sort_values(["filed", "symbol"]).reset_index(drop=True)


def quarters(start_year: int, through: pd.Timestamp) -> list[tuple[int, int]]:
    out = []
    for y in range(start_year, through.year + 1):
        for q in range(1, 5):
            # a quarter's file appears after the quarter ends
            if pd.Timestamp(year=y, month=3 * q, day=1) + pd.offsets.MonthEnd(0) < through:
                out.append((y, q))
    return out


def download(year: int, q: int, user_agent: str, http: httpx.Client | None = None) -> bytes | None:
    """The quarter's zip, or None when no location has it yet."""
    http = http or httpx.Client(timeout=300, headers={"User-Agent": user_agent}, follow_redirects=True)
    for url in URLS:
        r = http.get(url.format(y=year, q=q))
        if r.status_code == 404:
            continue
        r.raise_for_status()
        if not r.content.startswith(b"PK"):  # an HTML page, not a zip
            continue
        return r.content
    return None
