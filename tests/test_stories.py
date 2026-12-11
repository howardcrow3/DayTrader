import asyncio
import time

from dashboard import stories
from dashboard.db import Store

NOW = 1_800_000_000.0


def art(i, source, title, mins_ago, summary="", tickers=()):
    return {"id": f"a{i}", "source": source, "title": title, "link": f"https://x/{i}", "summary": summary,
            "published": NOW - mins_ago * 60, "topics": [], "tickers": list(tickers)}


ARTICLES = [
    art(1, "CNBC", "Nvidia CEO Jensen Huang unveils next-generation chip platform", 90),
    art(2, "Bloomberg", "Huang says AI demand still outstrips Nvidia supply", 80),
    art(3, "Reuters", "Nvidia shares rise as CEO Huang details chip roadmap", 70),
    art(4, "WSJ", "Nvidia's next chip: what Jensen Huang revealed", 50),
    art(5, "CNBC", "Fed holds rates steady, signals one cut in 2027", 600),
    art(6, "Reuters", "Federal Reserve keeps rates unchanged; Powell says inflation progress slowed", 590),
    art(7, "MarketWatch", "Oil prices climb as OPEC+ weighs pause in output increases", 120),
    art(8, "Yahoo Finance", "Crude oil rises after OPEC+ delegates signal output pause", 100),
    art(9, "BLS", "Unemployment Insurance Weekly Claims", 30),
]


def test_group_merges_same_story_and_splits_others():
    groups = stories.group([dict(a) for a in ARTICLES])
    by_member = {frozenset(a["id"] for a in g["articles"]) for g in groups}
    assert frozenset({"a1", "a2", "a3", "a4"}) in by_member
    assert frozenset({"a5", "a6"}) in by_member
    assert frozenset({"a7", "a8"}) in by_member
    assert frozenset({"a9"}) in by_member


def test_cards_rank_and_tickers():
    groups = stories.group([dict(a) for a in ARTICLES])
    cards = sorted((stories.to_card(g, NOW, set(), None) for g in groups), key=lambda c: -c["score"])
    top = cards[0]
    assert top["count"] == 4 and top["tickers"][0] == "NVDA"
    assert top["outlets"] == ["Bloomberg", "CNBC", "Reuters", "WSJ"]
    assert top["articles"][0]["id"] == "a4"  # newest first
    assert not top["summarized"]


class FakeSummarizer:
    def __init__(self):
        self.calls = 0

    async def summarize(self, card):
        self.calls += 1
        return {"title": "Nvidia lays out chip roadmap", "summary": "Huang previewed chips.", "why": ["Big index weight"],
                "tickers": ["NVDA"], "tone": "positive"}


def test_build_summarizes_once_until_story_grows(tmp_path):
    store = Store(tmp_path / "t.db")
    store.add_news([dict(a) for a in ARTICLES])
    cfg = {"quotes": {"watchlist": []}, "stories": {"summarize_min_outlets": 2}}
    fs = FakeSummarizer()
    cards = asyncio.run(stories.build(store, cfg, fs, now=NOW))
    assert fs.calls == 3  # three stories with 2+ outlets
    nv = next(c for c in cards if "NVDA" in c["tickers"])
    assert nv["summarized"] and nv["title"] == "Nvidia lays out chip roadmap" and nv["tone"] == "positive"
    asyncio.run(stories.build(store, cfg, fs, now=NOW))
    assert fs.calls == 3  # cached: membership unchanged
    store.add_news([art(10, "Yahoo Finance", "Nvidia stock climbs after Huang chip roadmap", 10)])
    asyncio.run(stories.build(store, cfg, fs, now=NOW))
    assert fs.calls == 4  # the grown story is summarized again


def test_prompt_lists_sources():
    groups = stories.group([dict(a) for a in ARTICLES[:4]])
    p = stories.build_prompt(stories.to_card(groups[0], NOW, set(), None))
    assert p.count("\n- [") == 4 and "[Bloomberg," in p
