"""Check every source in docs/sources_catalog.toml from the machine this runs on.

Run it on the EC2 server to learn which sources answer AWS:

    python -m scripts.probe_sources            # print a table
    python -m scripts.probe_sources --update   # also write aws/checked back into the catalog

Only sources with a `probe` URL are fetched (those need no key). The SEC is skipped because it
requires the declared User-Agent, which the dashboard sends itself.
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
import sys
import tomllib
from pathlib import Path

import httpx

CATALOG = Path(__file__).resolve().parent.parent / "docs" / "sources_catalog.toml"
UA = "Mozilla/5.0 (compatible; blackumber-probe/1.0)"
STATUSES = {"works", "in_use", "blocked", "rate_limited", "dead", "untested"}


def load(path: Path = CATALOG) -> list[dict]:
    with path.open("rb") as f:
        return tomllib.load(f)["source"]


def classify(code: int | None) -> str:
    """Map an HTTP status (None = no connection) to a catalog `aws` value."""
    if code is None:
        return "blocked"
    if 200 <= code < 400:
        return "works"
    if code == 429:
        return "rate_limited"
    if code in (404, 410):
        return "dead"
    return "blocked"


def probe(url: str, client: httpx.Client) -> tuple[int | None, str]:
    try:
        r = client.get(url)
        return r.status_code, r.reason_phrase
    except httpx.HTTPError as e:
        return None, type(e).__name__


def set_fields(text: str, source_id: str, aws: str, checked: str) -> str:
    """Rewrite aws/checked inside the [[source]] block whose id is source_id, keeping comments."""
    blocks = re.split(r"(?m)^(?=\[\[source\]\])", text)
    for i, block in enumerate(blocks):
        if re.search(rf'(?m)^id = "{re.escape(source_id)}"$', block):
            block = re.sub(r'(?m)^aws = ".*"$', f'aws = "{aws}"', block)
            block = re.sub(r'(?m)^checked = ".*"$', f'checked = "{checked}"', block)
            blocks[i] = block
    return "".join(blocks)


def main(argv: list[str] | None = None, client: httpx.Client | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--update", action="store_true", help="write results into the catalog")
    ap.add_argument("--catalog", type=Path, default=CATALOG)
    args = ap.parse_args(argv)

    sources = load(args.catalog)
    client = client or httpx.Client(timeout=15, follow_redirects=True, headers={"User-Agent": UA})
    today = dt.date.today().isoformat()
    text = args.catalog.read_text()
    for s in sources:
        url = s.get("probe", "")
        if not url:
            continue
        code, why = probe(url, client)
        status = classify(code)
        print(f"{status:13} {code or '---':>4} {s['id']:24} {why}")
        if args.update:
            text = set_fields(text, s["id"], status, today)
    if args.update:
        args.catalog.write_text(text)
        print(f"updated {args.catalog}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
