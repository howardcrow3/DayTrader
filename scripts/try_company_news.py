"""Try the company news lookup on 30 real employers and write down what came back.

    python -m scripts.try_company_news --env /opt/daytrader/.env --out trial.md [--only toast,ramp]

Needs BRAVE_API_KEY, the packages in requirements.txt, and an AWS role that may call the model on Bedrock. Costs real
money: about 1 cent an employer, at most 3, and it stops at $2. It keeps its own counts in memory, so it uses none of an app's monthly limit and needs no app token.
Read every story afterwards: one about the wrong company is a failure, however good the rest are.
"""
from __future__ import annotations

import argparse
import asyncio
import logging
import re
import time
import uuid
from pathlib import Path

from dashboard import company_news
from dashboard.config import load_config, load_env
from dashboard.db import Store

# Large, middling and small, with many names that are also ordinary words or shared with other companies.
EMPLOYERS = [
    ("Microsoft", "microsoft.com"), ("Costco", "costco.com"), ("Delta Air Lines", "delta.com"), ("Target", "target.com"), ("Nike", "nike.com"),
    ("Caterpillar", "caterpillar.com"), ("Pfizer", "pfizer.com"), ("John Deere", "deere.com"), ("Mayo Clinic", "mayoclinic.org"), ("Chewy", "chewy.com"),
    ("Toast", "toasttab.com"), ("Square", "squareup.com"), ("Etsy", "etsy.com"), ("Duolingo", "duolingo.com"), ("Patagonia", "patagonia.com"),
    ("Ramp", "ramp.com"), ("Notion", "notion.so"), ("Linear", "linear.app"), ("Figma", "figma.com"), ("Klaviyo", "klaviyo.com"),
    ("Mercury", "mercury.com"), ("Buffer", "buffer.com"), ("Zapier", "zapier.com"), ("Oxide Computer Company", "oxide.computer"), ("Panic", "panic.com"),
    ("Allbirds", "allbirds.com"), ("Bob's Red Mill", "bobsredmill.com"), ("King Arthur Baking Company", "kingarthurbaking.com"),
    ("New Belgium Brewing", "newbelgium.com"), ("Sweetwater", "sweetwater.com"),
]


async def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--env", type=Path)
    p.add_argument("--out", type=Path, default=Path("company-news-trial.md"))
    p.add_argument("--only", default="", help="comma-separated words from the names")
    p.add_argument("--at-a-time", type=int, default=4)
    a = p.parse_args()
    load_env(a.env)
    logging.basicConfig(format="%(message)s")
    logging.getLogger("dashboard.company_news").setLevel(logging.DEBUG)     # these employers are no secret
    only = [w.strip().lower() for w in a.only.split(",") if w.strip()]
    chosen = [e for e in EMPLOYERS if not only or any(w in e[0].lower() for w in only)]
    cfg = {**load_config().get("company_news", {}), "apps": {"trial": {"monthly_usd": 2}}, "at_a_time": a.at_a_time}
    service = company_news.Service(Store(":memory:"), cfg)
    if missing := service.missing():
        raise SystemExit(f"Nothing was tried. Missing or empty in {a.env or '.env'}: {', '.join(missing)}")

    began = time.monotonic()

    async def one(name: str, website: str):
        body = {"request_id": str(uuid.uuid4()), "name": name, "website": website}
        code, answer = service.ask("trial", body)
        while code == 202:
            await asyncio.sleep(1)
            code, answer = service.ask("trial", body)
        print(f"{name}: {code}, {len(answer.get('stories', []))} stories, {answer.get('note') or answer.get('detail') or 'both sources'}", flush=True)
        return name, code, answer

    # A few at a time, so that the money set aside for waiting lookups does not reach the limit.
    gate = asyncio.Semaphore(a.at_a_time)

    async def gated(e):
        async with gate:
            return await one(*e)
    rows = await asyncio.gather(*(gated(e) for e in chosen))
    used = service.usage("trial")
    good = sum(bool(r[2].get("stories")) for r in rows)
    out = [f"# Company news trial, {time.strftime('%Y-%m-%d')}", "", f"{good} of {len(rows)} employers got at least one story. {used['searches']} searches, "
           f"${used['cost']:.2f} in all (${used['cost'] / max(1, len(rows)):.3f} each), {time.monotonic() - began:.0f} seconds, model {service.model.name}.", ""]
    for name, code, d in rows:
        out += [f"## {name}", "", f"{code}, note: {d.get('note') or d.get('detail') or 'none'}, press page: {(d.get('company') or {}).get('press_page')}", ""]
        for s in d.get("stories", []):
            out += [f"- **{s['headline']}** ({s['date']}, {s['kind']}) {s['summary']}"]
            out += [f"  - {x['outlet']}, {x['date']}, {x['from']}: [{re.sub(r'[][]', '', x['title'])}]({x['url']})" for x in s["sources"]]
        out.append("")
    a.out.write_text("\n".join(out))
    print(out[2], f"Written to {a.out}")


if __name__ == "__main__":
    asyncio.run(main())
