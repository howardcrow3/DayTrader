"""Fetches pages from addresses that came from outside, without letting them reach anything private.

Only http and https on their usual ports, only hosts whose every address is public, and every redirect is
checked again. The connection goes to the address that was checked, not to a second look-up of the name, so a
name that changes its answer between the check and the call gains nothing. Answers are cut at MAX_BYTES,
counted after unpacking.
"""
from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import urllib.robotparser
import zlib
from dataclasses import dataclass

import httpx

USER_AGENT = "Mozilla/5.0 (compatible; CompanyNewsBot/1.0)"
BOT = "CompanyNewsBot"
MAX_BYTES = 1_500_000
MAX_REDIRECTS = 4
SECONDS = 10
READABLE = re.compile(r"text/|html|xml|json", re.I)
NAT64 = ipaddress.ip_network("64:ff9b::/96")


class Refused(Exception):
    """The address may not be fetched."""


@dataclass
class Page:
    url: str
    status: int
    type: str
    text: str


def is_public(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    if ip.version == 6 and (ip.ipv4_mapped or ip.sixtofour or ip.teredo or ip in NAT64):
        return False                # an IPv4 address in disguise: no public site needs one
    return ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_unspecified or ip.is_loopback or ip.is_link_local)


async def _resolve(host: str) -> list[str]:
    found = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return [f[4][0] for f in found]


def parse(url: str) -> httpx.URL:
    """The address as a URL, or Refused when its form alone rules it out."""
    try:
        u = httpx.URL(url)
        port = u.port
    except (httpx.InvalidURL, ValueError, TypeError):
        raise Refused("not a web address") from None
    if u.scheme not in ("http", "https") or not u.host:
        raise Refused("only http and https addresses")
    if u.userinfo or port not in (None, 80, 443):
        raise Refused("no logins or unusual ports")
    return u


def _unpack(raw: bytes, encoding: str) -> bytes:
    if encoding in ("", "identity"):
        return raw[:MAX_BYTES]
    if encoding not in ("gzip", "x-gzip", "deflate"):
        return b""
    try:
        return zlib.decompressobj(47).decompress(raw, MAX_BYTES)
    except zlib.error:
        return b""


def _decode(body: bytes, kind: str) -> str:
    m = re.search(r"charset=[\"']?([\w-]+)", kind) or re.search(r"<meta[^>]+charset=[\"']?([\w-]+)", body[:3000].decode("latin-1"), re.I)
    try:
        text = body.decode(m.group(1) if m else "utf-8", "replace")
    except (LookupError, UnicodeError):
        text = body.decode("utf-8", "replace")
    return text[:MAX_BYTES]


class Fetcher:
    def __init__(self, resolve=_resolve, transport: httpx.AsyncBaseTransport | None = None):
        self.resolve, self.transport = resolve, transport

    async def _address(self, host: str) -> str:
        try:
            found = [host] if re.fullmatch(r"[\d.]+|.*:.*", host) else await self.resolve(host)
        except (OSError, UnicodeError):
            raise Refused("the name does not resolve") from None
        if not found or not all(is_public(a) for a in found):
            raise Refused("not a public address")
        return min(found, key=lambda a: ":" in a)      # IPv4 first: the server may have no IPv6 route

    async def get(self, url: str, read: bool = True, seconds: float = SECONDS) -> Page:
        """The page after redirects. Raises Refused, httpx.HTTPError or TimeoutError. With read=False only the status counts."""
        async with asyncio.timeout(seconds):
            for _ in range(MAX_REDIRECTS + 1):
                u = parse(url)
                host = u.raw_host.decode("ascii")
                address = await self._address(host.strip("[]"))
                # A client per call: a kept connection is known by its address, and one address can serve many sites.
                async with httpx.AsyncClient(transport=self.transport, trust_env=False, timeout=seconds, follow_redirects=False) as c:
                    request = c.build_request("GET", u.copy_with(host=address, fragment=None), extensions={"sni_hostname": host}, headers={
                        "Host": u.netloc.decode("ascii"), "User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.5",
                        "Accept-Language": "en", "Accept-Encoding": "gzip"})
                    r = await c.send(request, stream=True)
                    try:
                        if r.status_code in (301, 302, 303, 307, 308) and r.headers.get("location"):
                            try:
                                url = str(u.join(r.headers["location"]))
                            except (httpx.InvalidURL, ValueError):
                                raise Refused("bad redirect") from None
                            continue
                        kind, raw = r.headers.get("content-type", "text/html"), b""
                        if read and READABLE.search(kind):
                            async for chunk in r.aiter_raw():
                                raw += chunk
                                if len(raw) >= MAX_BYTES:
                                    break
                        return Page(str(u), r.status_code, kind, _decode(_unpack(raw, r.headers.get("content-encoding", "").strip().lower()), kind))
                    finally:
                        await r.aclose()
        raise Refused("too many redirects")


class Robots:
    """Asks each site's robots.txt once whether a page may be read."""

    def __init__(self, fetcher: Fetcher):
        self.fetcher, self.rules = fetcher, {}

    async def allowed(self, url: str) -> bool:
        u = parse(url)
        site = f"{u.scheme}://{u.netloc.decode('ascii')}"
        if site not in self.rules:
            rules = urllib.robotparser.RobotFileParser()
            page = await self.fetcher.get(site + "/robots.txt", seconds=5)
            if page.status in (401, 403) or page.status >= 500:
                rules.disallow_all = True
            elif page.status >= 400 or "html" in page.type:      # no such file, or a site that answers everything with a page
                rules.allow_all = True
            else:
                rules.parse(page.text.splitlines())
            self.rules[site] = rules
        return self.rules[site].can_fetch(BOT, url)
