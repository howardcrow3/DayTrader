"""Shared HTTP client settings, and a short record of what a failing source actually sent."""
from __future__ import annotations

import contextlib
import contextvars
import os
import re
import time

import httpx

# Several public sources (Yahoo, BLS) reject requests without a browser-like User-Agent.
USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)

KEEP = 3            # last answers kept per run
SAMPLE = 6000       # characters of each
_seen: contextvars.ContextVar[list | None] = contextvars.ContextVar("answers", default=None)


class Client(httpx.AsyncClient):
    async def send(self, request, *, stream=False, **kw):
        r = await super().send(request, stream=stream, **kw)
        seen = _seen.get()
        if seen is not None and not stream:
            seen.append(r)
            del seen[:-KEEP]
        return r


def client(timeout: float = 20.0) -> httpx.AsyncClient:
    return Client(
        timeout=timeout,
        headers={"User-Agent": USER_AGENT, "Accept": "*/*"},
        follow_redirects=True,
    )


@contextlib.contextmanager
def recording():
    """The last few answers received inside this block, for describe() when the job fails."""
    seen: list[httpx.Response] = []
    token = _seen.set(seen)
    try:
        yield seen
    finally:
        _seen.reset(token)


def _clean(text: str) -> str:
    """Take out every key this server holds, in case a source repeats one back."""
    for name, value in os.environ.items():
        if len(value) >= 8 and re.search(r"KEY|TOKEN|SECRET|PASSWORD|USER_AGENT|EMAIL|SMTP_USER", name):
            text = text.replace(value, "***")
    return text


def describe(answers: list[httpx.Response]) -> dict:
    """What a repair needs to see: where each answer came from (no query string, which can hold a key), its
    status, and a piece of the body, from the first table or the start of the page body when it is a web page."""
    rows = []
    for r in answers:
        kind = r.headers.get("content-type", "")
        body = r.text if re.search(r"text|json|xml|javascript", kind) or not kind else ""
        title = re.search(r"<title[^>]*>(.*?)</title>", body[:200_000], re.I | re.S)
        start = 0
        if "html" in kind:
            at = re.search(r"<table", body, re.I) or re.search(r"<body", body, re.I)
            start = at.start() if at else 0
        rows.append({"url": _clean(str(r.url.copy_with(query=None, fragment=None))), "status": r.status_code, "type": kind,
                     "bytes": len(r.content), "title": _clean(title.group(1).strip()[:200]) if title else None,
                     "tables": len(re.findall(r"<table", body, re.I)) if "html" in kind else None,
                     "body": _clean(body[start:start + SAMPLE + 500])[:SAMPLE]})
    return {"at": time.time(), "answers": rows}
