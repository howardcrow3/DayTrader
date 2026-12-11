"""Find the current live video for a YouTube channel so the page can embed it."""
from __future__ import annotations

import re

import httpx

CANONICAL_RE = re.compile(r'<link rel="canonical" href="https://www\.youtube\.com/watch\?v=([\w-]{11})"')
LIVE_FLAG_RE = re.compile(r'"isLiveNow"\s*:\s*true|"isLive"\s*:\s*true|"style"\s*:\s*"LIVE"')
EMBED_RE = re.compile(r'"playableInEmbed"\s*:\s*(true|false)')
CHANNEL_RE = re.compile(r'"(?:channelId|externalId)"\s*:\s*"(UC[\w-]{22})"')


def parse_live_page(html: str) -> dict:
    """From https://www.youtube.com/<handle>/live: a live channel redirects to its watch page."""
    m = CANONICAL_RE.search(html)
    ch = CHANNEL_RE.search(html)
    emb = EMBED_RE.search(html)
    return {
        "embeddable": emb.group(1) == "true" if emb else None,
        "video_id": m.group(1) if m else None,
        "live": bool(m and LIVE_FLAG_RE.search(html)),
        "channel_id": ch.group(1) if ch else None,
    }


async def resolve(client: httpx.AsyncClient, handle: str) -> dict:
    handle = handle if handle.startswith(("@", "channel/")) else f"@{handle}"
    resp = await client.get(
        f"https://www.youtube.com/{handle}/live",
        headers={"Accept-Language": "en-US,en;q=0.9"},
        cookies={"CONSENT": "YES+1"},
    )
    resp.raise_for_status()
    return parse_live_page(resp.text)
