"""Reads a company's own website: what it does, where its press page is, and the dated articles there.

Everything here is plain parsing of text that is already fetched; nothing makes a network call.
"""
from __future__ import annotations

import datetime as dt
import html as htmllib
import io
import re
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import feedparser

MONTHS = {m: i for i, names in enumerate((("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"), ("may",), ("jun", "june"),
                                          ("jul", "july"), ("aug", "august"), ("sep", "sept", "september"), ("oct", "october"), ("nov", "november"),
                                          ("dec", "december")), 1) for m in names}
_M = "|".join(sorted(MONTHS, key=len, reverse=True))
DATE = re.compile(rf"\b(?P<y1>20\d\d)-(?P<m1>\d\d)-(?P<d1>\d\d)|\b(?P<m2>{_M})\.?\s+(?P<d2>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<y2>20\d\d)\b"
                  rf"|\b(?P<d3>\d{{1,2}})(?:st|nd|rd|th)?\s+(?P<m3>{_M})\.?,?\s+(?P<y3>20\d\d)\b", re.I)
PUBLISHED = re.compile(r'"datePublished"\s*:\s*"([^"]{10,40})"')
# Sites where each customer has a subdomain or a folder of their own: another subdomain there is another company.
SHARED = {"wordpress.com", "blogspot.com", "github.io", "wixsite.com", "squarespace.com", "webflow.io", "weebly.com", "medium.com", "substack.com",
          "google.com", "notion.site", "myshopify.com", "netlify.app", "vercel.app", "facebook.com", "linkedin.com"}
PRESS_WORDS = {"newsroom": 4, "press": 3, "news": 3, "media": 2, "announcements": 2, "blog": 1}


def find_date(text: str) -> str | None:
    """The first full date written in the text, as YYYY-MM-DD. Forms like 11/4/2026 are skipped: they mean two things."""
    for m in DATE.finditer(text or ""):
        g = m.groupdict()
        for y, mo, d in ((g["y1"], g["m1"], g["d1"]), (g["y2"], g["m2"], g["d2"]), (g["y3"], g["m3"], g["d3"])):
            if y:
                try:
                    return dt.date(int(y), int(mo) if mo.isdigit() else MONTHS[mo.lower()], int(d)).isoformat()
                except ValueError:
                    break
    return None


def squash(text: str) -> str:
    return " ".join((text or "").split())


class _Reader(HTMLParser):
    """Turns a page into its links, dates and headings in the order they appear, plus its text."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta, self.feeds, self.items, self.words = {}, [], [], []
        self.title, self.ld = "", ""
        self._skip, self._in, self._link = None, None, None

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if tag in ("script", "style", "noscript", "svg", "template"):
            self._skip = self._skip or ("ld" if "ld+json" in a.get("type", "") else tag, tag)
        elif tag == "meta":
            self.meta.setdefault((a.get("property") or a.get("name") or a.get("itemprop") or "").lower(), a.get("content", ""))
        elif tag == "link" and "alternate" in a.get("rel", "").lower() and re.search(r"rss|atom", a.get("type", "")):
            self.feeds.append(a.get("href", ""))
        elif tag == "title":
            self._in = "title"
        elif tag == "a":
            self._close_link()
            self._link = {"href": a.get("href", ""), "text": [], "date": None}
        elif tag == "time" and find_date(a.get("datetime", "")):
            self._date(find_date(a["datetime"]))

    def _date(self, when):
        if self._link is not None:
            self._link["date"] = self._link["date"] or when
        else:
            self.items.append(("date", when))

    def _close_link(self):
        if self._link:
            text = squash(" ".join(self._link["text"]))
            self.items.append(("link", self._link["href"], text, self._link["date"] or find_date(text)))
        self._link = None

    def handle_endtag(self, tag):
        if self._skip and tag == self._skip[1]:
            self._skip = None
        elif tag == "title":
            self._in = None
        elif tag == "a":
            self._close_link()

    def handle_data(self, data):
        if self._skip:
            if self._skip[0] == "ld":
                self.ld += data
        elif self._in == "title":
            self.title += data
        elif data.strip():
            self.words.append(data)
            if self._link is not None:
                self._link["text"].append(data)
            elif find_date(data):
                self._date(find_date(data))


def read(html: str) -> _Reader:
    r = _Reader()
    r.feed(html)
    r.close()
    r._close_link()
    return r


def about(html: str) -> dict:
    """What the page says the company is: its title, its own description and its first words."""
    r = read(html)
    return {"title": squash(r.title)[:200], "description": squash(r.meta.get("description") or r.meta.get("og:description") or "")[:400],
            "text": squash(" ".join(r.words))[:800]}


def base(url: str) -> str:
    """The part of the host that belongs to one owner: news.acme.co.uk and www.acme.co.uk are both acme.co.uk."""
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    parts = host.split(".")
    n = 3 if len(parts) > 2 and len(parts[-1]) == 2 and parts[-2] in {"co", "com", "org", "net", "gov", "ac", "edu"} else 2
    owner = ".".join(parts[-n:])
    return host if owner in SHARED else owner


def _join(page: str, href: str) -> str | None:
    try:
        url = urljoin(page, href.strip()).split("#")[0]
        return url if urlsplit(url).scheme in ("http", "https") and base(url) == base(page) else None
    except ValueError:
        return None


def press_page(html: str, url: str) -> str | None:
    best, top = None, (0, 0)
    for item in read(html).items:
        if item[0] != "link" or not (link := _join(url, item[1])) or link.rstrip("/") == url.rstrip("/"):
            continue
        parts = urlsplit(link)
        text = re.findall(r"[a-z]+", item[2].lower())
        path = re.findall(r"[a-z]+", parts.path.lower()) + (parts.hostname or "").split(".")[:1]
        score = max([PRESS_WORDS.get(w, 0) for w in text] if len(text) <= 4 else [0], default=0) + max([PRESS_WORDS.get(w, 0) for w in path], default=0)
        rank = (score, -len(link))
        if score and len([p for p in parts.path.split("/") if p]) <= 3 and (best is None or rank > top):
            best, top = link, rank
    return best


def listing(html: str, url: str) -> list[dict]:
    """The articles a press page links to. A page prints each date either above or below its headline; whichever
    reading gives more headlines a date is the right one. An article with no date keeps None."""
    items = []
    for i in read(html).items:
        if i[0] == "date":
            items.append({"date": i[1]})
        elif len(i[2].split()) >= 4 and (link := _join(url, i[1])) and link.rstrip("/") != url.rstrip("/") and urlsplit(link).path.strip("/"):
            items.append({"title": i[2], "url": link, "own": i[3]})

    def dates(seq):
        out, last = {}, None
        for x in seq:
            if "url" in x:
                out[id(x)], last = last, None
            else:
                last = x["date"]
        return out

    def below():        # the first date after each headline and before the next one
        out, current = {}, None
        for x in items:
            if "url" in x:
                current = x
                out[id(x)] = None
            elif current is not None and out[id(current)] is None:
                out[id(current)] = x["date"]
        return out
    chosen = max((dates(items), below()), key=lambda d: sum(v is not None for v in d.values()))
    out: dict[str, dict] = {}
    for x in items:
        if "url" in x:
            row = {"title": x["title"], "url": x["url"], "date": x["own"] or chosen[id(x)], "text": ""}
            old = out.setdefault(x["url"], row)
            old["date"] = old["date"] or row["date"]
    return list(out.values())


def feeds(html: str, url: str) -> list[str]:
    return [f for f in (_join(url, h) for h in read(html).feeds) if f and "comment" not in f]


def feed(text: str, url: str) -> list[dict]:
    out = []
    # Given as a stream: feedparser would open a bare string that looks like an address or a file.
    for e in feedparser.parse(io.BytesIO(text.encode())).entries:
        when, link = e.get("published_parsed") or e.get("updated_parsed"), _join(url, e.get("link") or "")
        if when and link and e.get("title"):
            out.append({"title": squash(plain(e["title"])), "url": link, "date": f"{when.tm_year:04d}-{when.tm_mon:02d}-{when.tm_mday:02d}",
                        "text": squash(plain(e.get("summary", "")))[:800]})
    return out


def plain(text: str) -> str:
    """Text without tags or entities."""
    return squash(htmllib.unescape(re.sub(r"<[^>]{0,500}>", " ", text or "")))


_CLOCK = re.compile(r"\s*,?\s*\d{1,2}:\d\d(?:\s*[ap]\.?m\.?)?(?:\s+(?:[ECMP][SD]?T|GMT|UTC)\b)?", re.I)
_BUTTON = re.compile(r"\s+(?:read (?:the )?(?:article|more|story|post)|learn more|continue reading)\W*$", re.I)


def headline(text: str, outlet: str = "") -> str:
    """A headline without what surrounds it on the page: a date in front, a button behind, the outlet's own name at the end."""
    text = squash(text)
    if m := DATE.match(text):
        text = text[m.end():]
        if clock := _CLOCK.match(text):
            text = text[clock.end():]
        text = text.lstrip(" ,:|•·–—-")
    text = _BUTTON.sub("", text)
    own = re.sub(r"\W", "", outlet.lower())
    m = re.match(r"(.+)(?:\s[|–—·-]\s|\sby\s)(.+)$", text, re.I)
    if m and own and re.sub(r"\W", "", m[2].lower()) == own and len(m[1].split()) >= 3:
        text = m[1].rstrip()
    return text


def article(html: str) -> dict:
    """The date an article page gives itself, its headline and the start of its text."""
    r = read(html)
    ld = PUBLISHED.search(r.ld)
    date = next((d for d in (find_date(v) for v in (r.meta.get("article:published_time"), r.meta.get("datepublished"), r.meta.get("date"),
                                                    ld and ld.group(1)) if v) if d), None)
    lead = squash(r.meta.get("og:description") or r.meta.get("description") or "")
    long = [w for w in map(squash, r.words) if len(w.split()) >= 8]
    return {"date": date, "title": squash(r.meta.get("og:title") or r.title)[:200], "text": squash(" ".join([lead] + [w for w in long if w != lead]))[:1500]}
