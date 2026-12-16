"""Write docs/news-sources.md from docs/sources_catalog.toml.

    python -m scripts.catalog_markdown          # rewrite docs/news-sources.md
    python -m scripts.catalog_markdown --area world   # print one area's table
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from scripts.probe_sources import CATALOG, load

OUT = CATALOG.parent / "news-sources.md"
AREAS = [
    ("economic", "Economic data and official releases"),
    ("financial", "Financial news"),
    ("world", "World news"),
    ("markets_alt", "Prediction markets and alternative data"),
]
AWS = {"in_use": "in use", "rate_limited": "rate limited"}


def cell(text: str) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def table(sources: list[dict]) -> str:
    rows = ["| Source | Covers | Key | Limits | Format | AWS | Licence | On dashboard | Rec | Notes |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    order = {"works": 0, "in_use": 1, "untested": 2, "rate_limited": 3, "blocked": 4, "dead": 5}
    for s in sorted(sources, key=lambda s: (not s["in_dashboard"], order[s["aws"]], s["name"].lower())):
        rows.append("| " + " | ".join([
            f"[{cell(s['name'])}]({s['url']})", cell(s["covers"]), s["key"], cell(s["limits"]),
            cell(s["format"]), AWS.get(s["aws"], s["aws"]), s["licence"], "yes" if s["in_dashboard"] else "",
            s["recommend"], cell(s["notes"]),
        ]) + " |")
    return "\n".join(rows)


def document(sources: list[dict]) -> str:
    parts = [
        "# Free news and data sources",
        "",
        "Generated from `docs/sources_catalog.toml` by `python -m scripts.catalog_markdown`; edit the TOML, "
        "not this file. Test sources from the EC2 server with `python -m scripts.probe_sources --update`.",
        "",
        "AWS: works = confirmed from EC2; in use = live on the dashboard, not flagged; untested = not yet "
        "fetched from EC2. Rec = recommendation for sources not yet on the dashboard. Licence = what the data "
        "lake may do with it: open, attribution, personal (private research only) or display (never stored).",
    ]
    for area, title in AREAS:
        parts += ["", f"## {title}", "", table([s for s in sources if s["area"] == area])]
    return "\n".join(parts) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--area")
    args = ap.parse_args(argv)
    sources = load()
    if args.area:
        print(table([s for s in sources if s["area"] == args.area]))
    else:
        OUT.write_text(document(sources))
    return 0


if __name__ == "__main__":
    sys.exit(main())
