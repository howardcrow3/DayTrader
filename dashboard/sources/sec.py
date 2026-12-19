"""SEC EDGAR: Form 4 insider filings, kept only when they are open-market purchases.

Form 4 transaction code "P" is an open-market or private purchase. Everything else
(grants "A", option exercises "M", sales "S", gifts "G", tax withholding "F", ...)
is dropped, as is any filing that ticks the Rule 10b5-1 plan box.

SEC fair-access rules: identify yourself in the User-Agent ("Name email") and stay
under 10 requests a second. Set SEC_USER_AGENT in .env.
"""
from __future__ import annotations

import asyncio
import re
import xml.etree.ElementTree as ET

import httpx

CURRENT_URL = ("https://www.sec.gov/cgi-bin/browse-edgar?action=getcurrent&type=4&company=&dateb="
               "&owner=include&start={start}&count=100&output=atom")
ARCHIVE = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}"
TICKERS_URL = "https://www.sec.gov/files/company_tickers.json"
SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"

ATOM = "{http://www.w3.org/2005/Atom}"
ACC_RE = re.compile(r"accession-number=(\d{10}-\d{2}-\d{6})")
LINK_RE = re.compile(r"/Archives/edgar/data/(\d+)/(\d{18})/")
ROLE_TOP = re.compile(r"\b(ceo|chief executive|cfo|chief financial|president|chair(man|woman|person)?)\b", re.I)


def headers(user_agent: str) -> dict:
    return {"User-Agent": user_agent, "Accept-Encoding": "gzip, deflate"}


class Pacer:
    """Keeps requests to the SEC under a fixed rate."""

    def __init__(self, per_second: float = 5.0):
        self.gap = 1.0 / per_second
        self._next = 0.0
        self._lock = asyncio.Lock()

    async def wait(self) -> None:
        async with self._lock:
            loop = asyncio.get_running_loop()
            now = loop.time()
            if now < self._next:
                await asyncio.sleep(self._next - now)
            self._next = max(now, self._next) + self.gap


# --- feed of the latest Form 4 filings ------------------------------------------------
def parse_current(text: str) -> list[dict]:
    """Latest-filings Atom feed -> one entry per accession (the feed lists each twice)."""
    root = ET.fromstring(text)
    out, seen = [], set()
    for e in root.iter(f"{ATOM}entry"):
        ident = (e.findtext(f"{ATOM}id") or "")
        link = e.find(f"{ATOM}link")
        href = link.get("href", "") if link is not None else ""
        m = ACC_RE.search(ident)
        lm = LINK_RE.search(href)
        if not m or not lm or m.group(1) in seen:
            continue
        seen.add(m.group(1))
        out.append({"accession": m.group(1), "cik": int(lm.group(1)), "folder": lm.group(2),
                    "index_url": href, "updated": e.findtext(f"{ATOM}updated") or ""})
    return out


def pick_xml(index: dict) -> str | None:
    """Name of the ownership XML inside a filing folder (from its index.json)."""
    items = index.get("directory", {}).get("item", [])
    names = [i["name"] for i in items if i.get("name", "").lower().endswith(".xml")]
    names = [n for n in names if not n.lower().startswith("filingsummary")]
    return names[0] if names else None


# --- one Form 4 -----------------------------------------------------------------------
def _v(node, path: str) -> str | None:
    """Text of path/value, or of path itself when it has no <value> child."""
    if node is None:
        return None
    el = node.find(path)
    if el is None:
        return None
    val = el.find("value")
    text = (val.text if val is not None else el.text) or ""
    return text.strip() or None


def _num(s: str | None) -> float | None:
    try:
        return float(s.replace(",", "")) if s else None
    except ValueError:
        return None


def _flag(s: str | None) -> bool:
    return (s or "").strip().lower() in ("1", "true", "yes")


def parse_form4(xml_text: str) -> dict:
    """Ownership XML -> issuer, owners, and every non-derivative transaction."""
    root = ET.fromstring(xml_text.encode() if isinstance(xml_text, str) else xml_text)
    issuer = root.find("issuer")
    owners = []
    for o in root.findall("reportingOwner"):
        rel = o.find("reportingOwnerRelationship")
        title = _v(rel, "officerTitle") or ""
        roles = []
        if _flag(_v(rel, "isDirector")):
            roles.append("Director")
        if _flag(_v(rel, "isOfficer")):
            roles.append(title or "Officer")
        if _flag(_v(rel, "isTenPercentOwner")):
            roles.append("10% owner")
        if _flag(_v(rel, "isOther")):
            roles.append(_v(rel, "otherText") or "Other")
        owners.append({"cik": _v(o, "reportingOwnerId/rptOwnerCik"),
                       "name": _v(o, "reportingOwnerId/rptOwnerName") or "",
                       "title": title, "roles": roles})
    txns = []
    for t in root.findall("nonDerivativeTable/nonDerivativeTransaction"):
        txns.append({
            "security": _v(t, "securityTitle") or "",
            "date": (_v(t, "transactionDate") or "")[:10],
            "code": _v(t, "transactionCoding/transactionCode") or "",
            "shares": _num(_v(t, "transactionAmounts/transactionShares")),
            "price": _num(_v(t, "transactionAmounts/transactionPricePerShare")),
            "acq_disp": _v(t, "transactionAmounts/transactionAcquiredDisposedCode") or "",
            "owned_after": _num(_v(t, "postTransactionAmounts/sharesOwnedFollowingTransaction")),
            "direct": (_v(t, "ownershipNature/directOrIndirectOwnership") or "D") == "D",
        })
    return {
        "issuer_cik": _v(issuer, "issuerCik"),
        "issuer": _v(issuer, "issuerName") or "",
        "symbol": (_v(issuer, "issuerTradingSymbol") or "").upper().replace(".", "-"),
        "period": (_v(root, "periodOfReport") or "")[:10],
        "plan_10b5_1": _flag(_v(root, "aff10b5One")),
        "owners": owners,
        "transactions": txns,
    }


def open_market_buy(doc: dict, accession: str, url: str, filed: str, min_value: float) -> dict | None:
    """Collapse a Form 4 to one purchase record, or None if it holds no qualifying buy."""
    if doc["plan_10b5_1"] or not doc["symbol"] or doc["symbol"] in ("NONE", "N/A"):
        return None
    buys = [t for t in doc["transactions"] if t["code"] == "P" and t["acq_disp"] == "A" and t["shares"] and t["price"]]
    if not buys:
        return None
    shares = sum(t["shares"] for t in buys)
    value = sum(t["shares"] * t["price"] for t in buys)
    if value < min_value:
        return None
    after = next((t["owned_after"] for t in reversed(buys) if t["owned_after"] is not None), None)
    before = after - shares if after is not None else None
    owner = doc["owners"][0] if doc["owners"] else {"name": "", "title": "", "roles": [], "cik": None}
    return {
        "id": f"f4-{accession}",
        "kind": "insider",
        "symbol": doc["symbol"],
        "company": doc["issuer"],
        "issuer_cik": doc["issuer_cik"],
        "who": owner["name"],
        "owner_cik": owner.get("cik"),
        "role": ", ".join(owner["roles"]) or "Insider",
        "top_role": bool(ROLE_TOP.search(owner["title"] or "")),
        "joint_owners": [o["name"] for o in doc["owners"][1:]],
        "shares": shares,
        "price": value / shares,
        "value": value,
        "stake_change": shares / before if before and before > 0 else None,
        "trade_date": min(t["date"] for t in buys),
        "filed": filed[:10],
        "url": url,
        "rows": len(buys),
    }


# --- reference data ---------------------------------------------------------------------
def parse_company_tickers(data: dict) -> dict[str, int]:
    """company_tickers.json -> {TICKER: cik}."""
    return {v["ticker"].upper().replace(".", "-"): int(v["cik_str"]) for v in data.values()}


# Sector buckets used for committee matching, from SIC codes.
SIC_SECTORS: list[tuple[int, int, str]] = [
    (100, 999, "Agriculture & food"), (1000, 1299, "Materials"), (1300, 1399, "Energy"),
    (1400, 1499, "Materials"), (1500, 1799, "Industrials"), (2000, 2199, "Agriculture & food"),
    (2200, 2799, "Consumer"), (2800, 2829, "Materials"), (2830, 2836, "Health care"),
    (2837, 2899, "Materials"), (2900, 2999, "Energy"), (3000, 3569, "Industrials"),
    (3570, 3579, "Technology"), (3580, 3659, "Industrials"), (3660, 3699, "Technology"),
    (3700, 3719, "Consumer"), (3720, 3729, "Defense & aerospace"), (3730, 3759, "Industrials"),
    (3760, 3769, "Defense & aerospace"), (3770, 3799, "Industrials"), (3812, 3812, "Defense & aerospace"),
    (3826, 3829, "Technology"), (3840, 3851, "Health care"), (3800, 3999, "Industrials"),
    (4000, 4799, "Transportation"), (4800, 4899, "Communication"), (4900, 4999, "Utilities"),
    (5000, 5999, "Consumer"), (6000, 6499, "Financials"), (6500, 6553, "Real estate"),
    (6798, 6798, "Real estate"), (6554, 6799, "Financials"), (7370, 7379, "Technology"),
    (8000, 8099, "Health care"), (8730, 8734, "Health care"), (7000, 8999, "Industrials"),
]


def sic_sector(sic: str | int | None) -> str | None:
    try:
        n = int(sic)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    for lo, hi, name in SIC_SECTORS:  # first match wins: narrow ranges are listed first
        if lo <= n <= hi:
            return name
    return None


# --- network ---------------------------------------------------------------------------
RETRY_STATUS = {429, 500, 502, 503, 504}


async def get(client: httpx.AsyncClient, pacer: Pacer, url: str, ua: str, retries: int = 1,
              backoff: float = 3.0) -> httpx.Response:
    """GET from the SEC; a timeout, dropped connection, 429 or 5xx is tried once more after a pause."""
    for attempt in range(retries + 1):
        await pacer.wait()
        try:
            r = await client.get(url, headers=headers(ua))
        except httpx.TransportError:
            if attempt == retries:
                raise
        else:
            if r.status_code not in RETRY_STATUS or attempt == retries:
                r.raise_for_status()
                return r
        await asyncio.sleep(backoff * (attempt + 1))
    raise RuntimeError("unreachable")


async def fetch_new_filings(client, pacer, ua: str, seen: set[str], pages: int = 5) -> list[dict]:
    """Latest Form 4 accessions not seen before, newest first (stops at the first page of known ones)."""
    new: list[dict] = []
    for p in range(pages):
        entries = parse_current((await get(client, pacer, CURRENT_URL.format(start=p * 100), ua)).text)
        fresh = [e for e in entries if e["accession"] not in seen]
        new += [e for e in fresh if e["accession"] not in {n["accession"] for n in new}]
        if len(fresh) < len(entries) or not entries:
            break
    return new


async def fetch_buy(client, pacer, ua: str, entry: dict, min_value: float) -> dict | None:
    base = ARCHIVE.format(cik=entry["cik"], acc=entry["folder"])
    index = (await get(client, pacer, f"{base}/index.json", ua)).json()
    name = pick_xml(index)
    if not name:
        return None
    doc = parse_form4((await get(client, pacer, f"{base}/{name}", ua)).text)
    return open_market_buy(doc, entry["accession"], entry["index_url"], entry["updated"], min_value)


async def fetch_sic(client, pacer, ua: str, cik: int) -> str | None:
    data = (await get(client, pacer, SUBMISSIONS_URL.format(cik=int(cik)), ua)).json()
    return data.get("sic")
