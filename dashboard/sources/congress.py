"""Congressional stock trades from House and Senate periodic transaction reports (PTRs).

The official filings live at the House Clerk (PDFs) and the Senate eFD site (HTML
behind a terms page). Financial Modeling Prep turns both into structured rows that
keep the official filing link, so this module reads FMP's house-latest and
senate-latest endpoints (FMP_API_KEY in .env).

Committee assignments come from the public unitedstates/congress-legislators data.
Members must file within 45 days of a trade, so these are never real time.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import re

import httpx

FMP_URL = "https://financialmodelingprep.com/stable/{endpoint}?page={page}&limit=100&apikey={key}"
COMMITTEES_URL = "https://raw.githubusercontent.com/unitedstates/congress-legislators/main/committees-current.yaml"
MEMBERSHIP_URL = "https://raw.githubusercontent.com/unitedstates/congress-legislators/main/committee-membership-current.yaml"
LEGISLATORS_URL = "https://raw.githubusercontent.com/unitedstates/congress-legislators/main/legislators-current.yaml"

AMOUNT_RE = re.compile(r"\$?([\d,]+)(?:\s*-\s*\$?([\d,]+))?")


def parse_amount(text: str) -> tuple[float | None, float | None]:
    """'$50,001 - $100,000' -> (50001, 100000); 'Over $50,000,000' -> (50000000, None)."""
    m = AMOUNT_RE.search(text or "")
    if not m:
        return None, None
    lo = float(m.group(1).replace(",", ""))
    hi = float(m.group(2).replace(",", "")) if m.group(2) else None
    if hi is None and "over" not in (text or "").lower():
        hi = lo
    return lo, hi


def midpoint(lo: float | None, hi: float | None) -> float | None:
    if lo is None:
        return None
    return (lo + hi) / 2 if hi else lo * 1.5


def side(kind: str) -> str | None:
    k = (kind or "").lower()
    if "purchase" in k or k == "buy":
        return "buy"
    if "sale" in k or "sell" in k:
        return "sell"
    if "exchange" in k:
        return "exchange"
    return None


def parse_fmp(rows: list[dict], chamber: str) -> list[dict]:
    """FMP disclosure rows -> stock trades. Bonds, funds without a ticker, etc. are skipped."""
    out: dict[str, dict] = {}
    for r in rows:
        sym = (r.get("symbol") or "").strip().upper().replace(".", "-")
        s = side(r.get("type", ""))
        if not sym or not s or not re.fullmatch(r"[A-Z][A-Z0-9-]{0,6}", sym):
            continue
        if r.get("assetType") and not re.search(r"stock|equity|share", r["assetType"], re.I):
            continue
        lo, hi = parse_amount(r.get("amount", ""))
        name = f"{r.get('firstName', '')} {r.get('lastName', '')}".strip() or r.get("office", "")
        key = "|".join(str(r.get(k, "")) for k in ("senateID", "transactionDate", "symbol", "type", "amount", "owner", "link"))
        tid = "cg-" + hashlib.sha1(key.encode()).hexdigest()[:12]
        if tid in out:  # identical rows on one report: separate lots of the same trade
            out[tid]["lots"] += 1
            continue
        out[tid] = {
            "id": tid,
            "kind": "congress",
            "chamber": chamber,
            "symbol": sym,
            "company": r.get("assetDescription") or sym,
            "who": name,
            "bioguide": r.get("senateID") or None,
            "district": r.get("district") or "",
            "owner": r.get("owner") or "Self",
            "side": s,
            "type": r.get("type", ""),
            "amount": r.get("amount", ""),
            "amount_low": lo,
            "amount_high": hi,
            "value": midpoint(lo, hi),
            "trade_date": (r.get("transactionDate") or "")[:10],
            "filed": (r.get("disclosureDate") or "")[:10],
            "url": r.get("link") or "",
            "comment": r.get("comment") or "",
            "lots": 1,
        }
    return list(out.values())


# --- committees -------------------------------------------------------------------------
def _yaml():
    import yaml  # pyyaml; only needed for committee matching
    return yaml


def parse_committees(committees_yaml: str, membership_yaml: str) -> dict:
    """{"members": {bioguide: [committee id, ...]}, "names": {id: name}}; subcommittees fold into their parent."""
    y = _yaml()
    names = {c["thomas_id"]: c["name"] for c in y.safe_load(committees_yaml) or [] if c.get("thomas_id")}
    members: dict[str, set[str]] = {}
    for cid, people in (y.safe_load(membership_yaml) or {}).items():
        top = cid[:4]
        if top not in names:
            continue
        for p in people or []:
            if p.get("bioguide"):
                members.setdefault(p["bioguide"], set()).add(top)
    return {"members": {k: sorted(v) for k, v in members.items()}, "names": names}


async def fetch_fmp(client: httpx.AsyncClient, key: str, endpoint: str, pages: int = 2) -> list[dict]:
    rows: list[dict] = []
    for p in range(pages):
        r = await client.get(FMP_URL.format(endpoint=endpoint, page=p, key=key))
        r.raise_for_status()
        data = r.json()
        if not isinstance(data, list):
            raise RuntimeError(str(data)[:200])
        rows += data
        if len(data) < 100:
            break
    return rows


async def fetch_committees(client: httpx.AsyncClient) -> dict:
    a = await client.get(COMMITTEES_URL)
    b = await client.get(MEMBERSHIP_URL)
    a.raise_for_status()
    b.raise_for_status()
    return parse_committees(a.text, b.text)


# --- Equibles (free key: 100 calls a day) ---------------------------------------------
EQUIBLES_URL = "https://api.equibles.com/v1/congress/{path}"


def parse_equibles(rows: list[dict]) -> list[dict]:
    """Equibles /v1/congress/trades rows -> stock trades in the same shape as parse_fmp."""
    out: dict[str, dict] = {}
    for r in rows:
        sym = (r.get("ticker") or "").strip().upper().replace(".", "-")
        s = side(r.get("transactionType", ""))
        if not sym or not s or not re.fullmatch(r"[A-Z][A-Z0-9-]{0,6}", sym):
            continue
        if (r.get("assetType") or "ST").upper() not in ("ST", "STOCK", ""):
            continue  # options, bonds and funds are skipped, as with FMP
        lo, hi = r.get("amountFrom"), r.get("amountTo")
        lo = float(lo) if lo is not None else None
        hi = float(hi) if hi is not None else None
        amount = f"${lo:,.0f} - ${hi:,.0f}" if lo is not None and hi else (f"Over ${lo:,.0f}" if lo is not None else "")
        key = "|".join(str(r.get(k, "")) for k in ("memberId", "transactionDate", "ticker", "transactionType",
                                                     "amountFrom", "amountTo", "ownerType", "subholding", "filingDate"))
        tid = "cg-" + hashlib.sha1(key.encode()).hexdigest()[:12]
        if tid in out:
            out[tid]["lots"] += 1
            continue
        out[tid] = {
            "id": tid,
            "kind": "congress",
            "chamber": "Senate" if r.get("memberPosition") == "Senator" else "House",
            "symbol": sym,
            "company": r.get("assetName") or sym,
            "who": r.get("memberName") or "",
            "bioguide": None,
            "district": "",
            "owner": r.get("ownerType") or "Self",
            "side": s,
            "type": r.get("transactionType", ""),
            "amount": amount,
            "amount_low": lo,
            "amount_high": hi,
            "value": midpoint(lo, hi),
            "trade_date": (r.get("transactionDate") or "")[:10],
            "filed": (r.get("filingDate") or "")[:10],
            "url": "",
            "comment": "",
            "lots": 1,
        }
    return list(out.values())


async def fetch_equibles(client: httpx.AsyncClient, key: str, watch: list[str], days: int = 30,
                         max_tickers: int = 20) -> list[dict]:
    """Most-bought and most-sold stocks lately, plus the watchlist, then each one's trades.

    About max_tickers + 2 calls a run; the free plan allows 100 calls a day.
    """
    headers = {"Authorization": f"Bearer {key}"}
    tickers: list[str] = []
    for direction, n in (("buys", max_tickers // 2), ("sells", max_tickers // 4)):
        r = await client.get(EQUIBLES_URL.format(path="market-activity"),
                             params={"days": days, "direction": direction, "limit": n}, headers=headers)
        r.raise_for_status()
        tickers += [d["ticker"] for d in r.json().get("data", []) if d.get("ticker")]
    tickers = list(dict.fromkeys(tickers + list(watch)))[:max_tickers]
    start = (dt.date.today() - dt.timedelta(days=days * 3)).isoformat()
    rows: list[dict] = []
    for t in tickers:
        r = await client.get(EQUIBLES_URL.format(path="trades"),
                             params={"ticker": t, "startDate": start, "limit": 50}, headers=headers)
        if r.status_code == 404:
            continue
        r.raise_for_status()
        rows += r.json().get("data", [])
    return rows


# --- member names -> bioguide ids (Equibles gives names, committees are keyed by bioguide) ---
def _norm(text: str) -> list[str]:
    return [w for w in re.sub(r"[^a-z ]", " ", (text or "").lower()).split() if len(w) > 1 and w not in ("jr", "sr", "ii", "iii")]


def parse_legislators(legislators_yaml: str) -> dict:
    """{"full": {"first last": bioguide}, "last": {last: [(first words, bioguide), ...]}}."""
    y = _yaml()
    full: dict[str, str] = {}
    last: dict[str, list] = {}
    for p in y.safe_load(legislators_yaml) or []:
        bid = (p.get("id") or {}).get("bioguide")
        n = p.get("name") or {}
        if not bid or not n.get("last"):
            continue
        for variant in (n.get("official_full"), f"{n.get('first', '')} {n.get('last', '')}",
                        f"{n.get('nickname', '')} {n.get('last', '')}" if n.get("nickname") else None):
            if variant:
                full[" ".join(_norm(variant))] = bid
        ln = " ".join(_norm(n["last"]))
        last.setdefault(ln, []).append((_norm(f"{n.get('first', '')} {n.get('nickname', '')} {n.get('middle', '')}"), bid))
    return {"full": full, "last": last}


def match_bioguide(name: str, index: dict) -> str | None:
    words = _norm(name)
    if not words:
        return None
    hit = index.get("full", {}).get(" ".join(words))
    if hit:
        return hit
    for i in range(len(words) - 1, 0, -1):  # try the longest trailing last name first ("de la Cruz")
        cands = index.get("last", {}).get(" ".join(words[i:]), [])
        firsts = set(words[:i])
        same = [b for f, b in cands if firsts & set(f)] or (cands if len(cands) == 1 else [])
        if len(same) == 1:
            return same[0] if isinstance(same[0], str) else same[0][1]
    return None


async def fetch_legislators(client: httpx.AsyncClient) -> dict:
    r = await client.get(LEGISLATORS_URL)
    r.raise_for_status()
    return parse_legislators(r.text)
