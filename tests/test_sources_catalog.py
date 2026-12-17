import re

import httpx

from scripts import probe_sources as ps

REQUIRED = {"id", "name", "area", "kind", "url", "covers", "key", "limits", "format", "aws",
            "checked", "licence", "in_dashboard", "recommend", "notes"}


def test_catalog_entries_are_complete_and_valid():
    sources = ps.load()
    assert len(sources) > 40
    ids = [s["id"] for s in sources]
    assert len(ids) == len(set(ids)), "duplicate ids"
    for s in sources:
        assert REQUIRED <= s.keys(), s["id"]
        assert re.fullmatch(r"[a-z0-9_]+", s["id"])
        assert s["area"] in {"economic", "financial", "world", "markets_alt"}, s["id"]
        assert s["kind"] in {"rss", "api", "csv", "ics", "json"}, s["id"]
        assert s["key"] in {"none", "free", "paid"}, s["id"]
        assert s["aws"] in ps.STATUSES, s["id"]
        assert s["recommend"] in {"add", "maybe", "no", ""}, s["id"]
        assert s["licence"] in {"open", "attribution", "personal", "display"}, s["id"]
        assert s["url"].startswith("http"), s["id"]
        if s.get("probe"):
            assert s["probe"].startswith("https://"), s["id"]


def test_dashboard_feeds_are_in_catalog():
    import tomllib
    from pathlib import Path
    cfg = tomllib.loads((Path(__file__).resolve().parent.parent / "config.toml").read_text())
    urls = {s["url"] for s in ps.load()}
    for feed in cfg["news"]["feeds"]:
        assert feed["url"] in urls, feed["name"]


def test_classify():
    assert ps.classify(200) == "works"
    assert ps.classify(301) == "works"
    assert ps.classify(403) == "blocked"
    assert ps.classify(429) == "rate_limited"
    assert ps.classify(404) == "dead"
    assert ps.classify(None) == "blocked"


def test_update_rewrites_only_probed_blocks(tmp_path):
    cat = tmp_path / "c.toml"
    cat.write_text(
        '# keep me\n[[source]]\nid = "a"\nprobe = "https://a.test/"\naws = "untested"\nchecked = ""\n\n'
        '[[source]]\nid = "b"\nprobe = ""\naws = "untested"\nchecked = ""\n'
    )
    codes = {"a.test": 429}
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(codes[r.url.host])))
    ps.main(["--update", "--catalog", str(cat)], client=client)
    text = cat.read_text()
    assert text.startswith("# keep me")
    a, b = text.split('id = "b"')
    assert 'aws = "rate_limited"' in a and 'checked = ""' not in a
    assert 'aws = "untested"' in b and 'checked = ""' in b


def test_markdown_is_up_to_date():
    from scripts import catalog_markdown as cm
    assert cm.OUT.read_text() == cm.document(ps.load()), "run python -m scripts.catalog_markdown"
