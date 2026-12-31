"""The company news lookup, end to end against a stand-in internet: a company's site, Brave and the model."""
import asyncio
import datetime as dt
import json
import re
import logging
import time
import uuid

import httpx
import pytest
from fastapi.testclient import TestClient

from dashboard import company_news as cn, company_site as site, safefetch
from dashboard.app import create_app
from dashboard.config import load_config
from dashboard.db import Store

TOKEN = "ceevee-token-for-tests-0123456789"
PUBLIC = "93.184.216.34"
NOW = dt.datetime.now(dt.timezone.utc)


def day(ago: int) -> str:
    return (NOW - dt.timedelta(days=ago)).strftime("%Y-%m-%d")


HOME = """<html><head><title>Orbit Labs | Satellite parts</title><meta name="description" content="Orbit Labs builds antennas for small satellites.">
</head><body><a href="/careers">Careers</a><a href="/press">Press</a></body></html>"""


def press_html():
    return f"""<html><body><a href="/">Home</a>
<div><time datetime="{day(30)}">x</time><a href="/press/denver-office">Orbit Labs opens an office in Denver</a></div>
<div><time datetime="{day(900)}">x</time><a href="/press/old">Orbit Labs was founded by two friends</a></div></body></html>"""


def hit(title, url, ago=20, text="", **more):
    return {"type": "news_result", "title": title, "url": url, "description": text, "page_age": day(ago) + "T09:00:00",
            "meta_url": {"hostname": httpx.URL(url).host}, **more}


def streamed(answer):
    """httpx hands a stand-in's answer over already read; a real one arrives as raw bytes."""
    def handler(request):
        r = answer(request)
        return httpx.Response(r.status_code, headers=r.headers, stream=httpx.ByteStream(r.content)) if r.is_stream_consumed else r
    return httpx.MockTransport(handler)


class Net:
    """Every host the lookup may call. `calls` records (host, path)."""

    def __init__(self):
        self.calls, self.queries = [], []
        self.results = [
            hit("Orbit Labs opens Denver office with 40 jobs", "https://denverpost.com/orbit", 29, "Orbit Labs opened an office in Denver and will hire 40 engineers."),
            hit("Orbit Labs raises $12 million from Vega Capital", "https://techwire.com/raise", 60, "Orbit Labs raised $12 million led by Vega Capital."),
        ]
        self.pages = {"orbitlabs.com/": HOME, "orbitlabs.com/press": press_html(),
                      "orbitlabs.com/press/denver-office": f'<html><head><meta property="article:published_time" content="{day(30)}"></head>'
                                                         "<body><p>Orbit Labs opened an office in Denver. It will hire 40 engineers there this year.</p></body></html>"}
        self.brave_status, self.dead = 200, set()

    def __call__(self, request):
        host, path = request.headers["host"], request.url.path
        self.calls.append((host, path))
        if host == "api.search.brave.com":
            self.queries.append(dict(request.url.params))
            return httpx.Response(self.brave_status, json={"type": "news", "results": self.results})
        if str(host + path) in self.dead:
            return httpx.Response(404)
        page = self.pages.get(host + path)
        if page is not None:
            return page if isinstance(page, httpx.Response) else httpx.Response(200, html=page)
        return httpx.Response(200 if host in ("denverpost.com", "techwire.com", "other.com") else 404, html="<p>article</p>")


class Model:
    """Answers the two questions the lookup asks. Costs a cent a time."""

    def __init__(self):
        self.asked, self.several, self.drop, self.story, self.fail = [], False, (), {}, False
        self.gate = None

    def most_usd(self):
        return 0.1

    async def ask(self, kind, payload):
        self.asked.append((kind, payload))
        if self.gate:
            await self.gate.wait()
        if self.fail:
            raise cn.Unavailable("summaries")
        if kind == "judge":
            keep = [a["n"] for a in payload["articles"] if not any(d in a["title"] for d in self.drop)]
            return {"keep": keep, "several_companies": self.several}, 0.01
        out = []
        for g in payload["groups"]:
            a = g["articles"][0]
            out.append({"articles": [x["n"] for x in g["articles"]], "headline": a["title"], "summary": a["text"] or a["title"],
                        "kind": "growth", "usefulness": 3, **self.story})
        return {"stories": out}, 0.01


CFG = {"apps": {"ceevee": {"monthly_usd": 25}}}


def service(tmp_path, net, model, cfg=None):
    async def resolve(host):
        return ["10.0.0.5"] if host.startswith("internal") else [PUBLIC]
    s = cn.Service(Store(tmp_path / "t.db"), {**CFG, **(cfg or {})}, model=model)
    s.fetcher = safefetch.Fetcher(resolve=resolve, transport=streamed(net))
    s.brave_transport = streamed(net)
    return s


def body(**more):
    return {"request_id": str(uuid.uuid4()), "name": "Orbit Labs", "website": "https://orbitlabs.com/", "months": 12, "max_stories": 5, **more}


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    for name in ("API_TOKEN",):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("COMPANY_NEWS_TOKEN_CEEVEE", TOKEN)
    monkeypatch.setenv("BRAVE_API_KEY", "brave-key-for-tests")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIDEXAMPLE")            # on the server the instance role gives these
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws-secret-for-tests")
    monkeypatch.delenv("AWS_BEARER_TOKEN_BEDROCK", raising=False)


@pytest.fixture
def world(tmp_path):
    net, model = Net(), Model()
    app = create_app(load_config(), Store(tmp_path / "a.db"), background=False)
    s = service(tmp_path, net, model)
    app.state.company_news.__dict__.update(s.__dict__)
    with TestClient(app) as c:
        c.net, c.model, c.svc = net, model, app.state.company_news
        c.ask = lambda b, token=TOKEN: c.post("/api/v1/company-news", json=b, headers={"X-API-Key": token} if token else {})
        yield c


def finish(c, b):
    for _ in range(200):
        r = c.ask(b)
        if r.status_code != 202:
            return r
        time.sleep(0.02)
    raise AssertionError("the lookup never finished")


# --- the endpoint -----------------------------------------------------------------------------------

def test_first_call_says_working_then_the_same_request_gets_the_stories(world):
    b = body()
    first = world.ask(b)
    assert first.status_code == 202 and first.json() == {"status": "working", "retry_after": 5}
    r = finish(world, b)
    assert r.status_code == 200
    out = r.json()
    assert out["status"] == "ready" and out["note"] == "" and out["as_of"].endswith("Z")
    assert out["company"] == {"name": "Orbit Labs", "website": "https://orbitlabs.com/", "press_page": "https://orbitlabs.com/press"}
    assert set(out["stories"][0]) == {"headline", "summary", "date", "kind", "sources"}
    sources = [s for story in out["stories"] for s in story["sources"]]
    assert {s["from"] for s in sources} == {"press_page", "search"}
    assert set(sources[0]) == {"title", "outlet", "url", "date", "from"}
    denver = next(s for s in out["stories"] if "Denver" in s["headline"])
    assert len(denver["sources"]) == 2                              # the press page and the paper are one story
    assert not any("founded" in s["headline"] for s in out["stories"])     # older than the months asked for


def test_repeating_a_request_id_never_starts_or_charges_a_second_lookup(world):
    b = body()
    finish(world, b)
    spent, searches = world.svc.usage("ceevee"), len(world.net.queries)
    for _ in range(3):
        assert world.ask(b).status_code == 200
    assert world.svc.usage("ceevee") == spent and len(world.net.queries) == searches <= 2
    assert spent["lookups"] == 1 and spent["cost"] == pytest.approx(0.02 + 0.005 * searches)


def test_a_new_request_id_runs_its_own_search(world):
    finish(world, body())
    before = len(world.net.queries)
    finish(world, body())
    assert len(world.net.queries) == 2 * before


@pytest.mark.parametrize("change", [
    {"request_id": None}, {"request_id": "not-a-uuid"}, {"name": None}, {"name": "  "}, {"name": "x" * 121}, {"name": 5},
    {"months": 0}, {"months": 13}, {"months": True}, {"months": "12"}, {"max_stories": 0}, {"max_stories": 6},
    {"website": "file:///etc/passwd"}, {"website": 7}, {"website": "https://x.com/" + "a" * 600}, {"applicant": "Jane Doe"}])
def test_a_missing_long_or_unknown_field_is_400(world, change):
    b = {k: v for k, v in {**body(), **change}.items() if v is not None}
    r = world.ask(b)
    assert r.status_code == 400 and "Jane" not in r.text
    assert world.net.calls == []


def test_a_body_that_is_not_an_object_or_is_huge_is_400(world):
    head = {"X-API-Key": TOKEN}
    for raw in (b"", b"[]", b"{oops", b'{"name":"' + b"x" * 20000 + b'"}', b"\xff\xfe", b"[" * 3000):
        assert world.post("/api/v1/company-news", content=raw, headers=head).status_code == 400


def test_wrong_or_missing_token_is_401_and_the_market_token_does_not_open_it(world, monkeypatch):
    monkeypatch.setenv("API_TOKEN", "the-market-data-token-123456")
    assert world.ask(body(), token=None).status_code == 401
    assert world.ask(body(), token="wrong").status_code == 401
    assert world.ask(body(), token="the-market-data-token-123456").status_code == 401
    assert world.get("/api/v1/summary", headers={"X-API-Key": TOKEN}).status_code == 401      # nor the other way round


def test_the_monthly_limit_is_429_and_says_when_it_resets(world):
    old = body()
    finish(world, old)
    world.svc.spend("ceevee", cost=24.99)
    r = world.ask(body())
    assert r.status_code == 429
    assert 0 < r.json()["retry_after"] <= 31 * 86400 and r.headers["retry-after"] == str(r.json()["retry_after"])
    assert world.ask(old).status_code == 200                # an answer already paid for is still handed over


def test_off_is_503(world, monkeypatch):
    monkeypatch.delenv("BRAVE_API_KEY")
    assert world.ask(body()).status_code == 503
    monkeypatch.setenv("BRAVE_API_KEY", "k")
    monkeypatch.delenv("COMPANY_NEWS_TOKEN_CEEVEE")
    assert world.ask(body()).status_code == 503


def test_a_missing_or_empty_key_is_named_and_nothing_is_spent(world, monkeypatch):
    monkeypatch.setenv("BRAVE_API_KEY", " ")
    r = world.ask(body())
    assert r.status_code == 503 and "BRAVE_API_KEY" in r.json()["detail"]
    assert world.net.calls == [] and world.svc.usage("ceevee")["lookups"] == 0


def test_summaries_down_is_503_and_so_is_everything_down(world):
    world.model.fail = True
    r = finish(world, body())
    assert r.status_code == 503 and r.json()["retry_after"] > 0
    world.model.fail = False
    world.net.brave_status = 500
    world.net.pages.clear()
    assert finish(world, body()).status_code == 503


def test_same_id_for_a_different_company_is_refused(world):
    b = body()
    finish(world, b)
    r = world.ask({**b, "name": "Other Co"})
    assert r.status_code == 400 and "stories" not in r.text


def test_result_is_deleted_an_hour_after_it_is_ready_and_the_id_stays_used(world):
    b = body()
    finish(world, b)
    searches = len(world.net.queries)
    job = next(iter(world.svc.jobs.values()))
    assert 3500 < job.expires - time.time() <= 3600
    world.svc.forget(job.key)
    assert not world.svc.jobs
    assert world.ask(b).status_code == 400 and len(world.net.queries) == searches


def test_after_a_restart_a_used_id_does_not_run_again(tmp_path):
    net, model = Net(), Model()

    async def go():
        s = service(tmp_path, net, model)
        b = body()
        assert s.ask("ceevee", b)[0] == 202
        await s.drain()
        again = service(tmp_path, net, model)
        assert again.ask("ceevee", b)[0] == 400
        assert again.usage("ceevee")["lookups"] == 1
    asyncio.run(go())


# --- limits -----------------------------------------------------------------------------------------

def test_two_lookups_run_at_a_time(tmp_path):
    net, model = Net(), Model()

    async def go():
        model.gate = asyncio.Event()
        s = service(tmp_path, net, model)
        bodies = [body() for _ in range(4)]
        for b in bodies:
            assert s.ask("ceevee", b)[0] == 202
        await asyncio.sleep(0.3)
        assert len(model.asked) == 2
        model.gate.set()
        await s.drain()
        assert all(s.ask("ceevee", b)[0] == 200 for b in bodies)
    asyncio.run(go())


def test_waiting_lookups_count_towards_the_limit(tmp_path):
    async def go():
        model = Model()
        model.gate = asyncio.Event()
        s = service(tmp_path, Net(), model, {"apps": {"ceevee": {"monthly_usd": 1}}})
        codes = [s.ask("ceevee", body())[0] for _ in range(10)]
        assert codes.count(202) == int(1 / s.most) and 429 in codes
        model.gate.set()
        await s.drain()
    asyncio.run(go())


def test_each_lookups_cost_is_its_own_and_they_add_up_to_the_month(tmp_path, caplog):
    class Staggered(Model):         # the second lookup sets money aside while the first one gets its change back
        async def ask(self, kind, payload):
            await asyncio.sleep(0.01 * (1 + len(self.asked) % 3))
            return await super().ask(kind, payload)

    async def go():
        s = service(tmp_path, Net(), Staggered(), {"at_a_time": 3})
        for _ in range(5):
            s.ask("ceevee", body())
            await asyncio.sleep(0.007)
        await s.drain()
        return s.usage("ceevee")
    with caplog.at_level("INFO", "dashboard.company_news"):
        used = asyncio.run(go())
    each = [float(m) for m in re.findall(r"seconds=\d+ cost=\$(-?[\d.]+)", caplog.text)]
    assert each == [0.03] * 5                                   # two searches and two questions
    assert used["cost"] == pytest.approx(0.15) and used["searches"] == 10


def test_a_slow_lookup_stops(tmp_path):
    async def go():
        model = Model()
        model.gate = asyncio.Event()
        s = service(tmp_path, Net(), model, {"stop_seconds": 0.3})
        b = body()
        s.ask("ceevee", b)
        await s.drain()
        assert s.ask("ceevee", b)[0] == 503
        assert s.usage("ceevee")["cost"] >= 0.005            # what was used before it stopped still counts
    asyncio.run(go())
    assert cn.Service(Store(tmp_path / "x.db"), CFG).stop_seconds == 90


# --- what goes in the answer -----------------------------------------------------------------------

def run(tmp_path, net, model, **more):
    async def go():
        s = service(tmp_path, net, model)
        b = body(**more)
        b = {k: v for k, v in b.items() if v is not None}
        s.ask("ceevee", b)
        await s.drain()
        return s.ask("ceevee", b)
    return asyncio.run(go())


def test_common_name_leaves_out_the_other_company(tmp_path):
    net, model = Net(), Model()
    net.results.append(hit("Orbit Labs gum recalled in Ohio", "https://other.com/gum", 5, "Orbit Labs, a gum maker, recalled 9 products."))
    model.drop = ("gum",)
    code, out = run(tmp_path, net, model)
    assert code == 200 and "gum" not in json.dumps(out)
    judge = next(p for k, p in model.asked if k == "judge")
    assert "antennas" in json.dumps(judge["company"])          # it is told what the right company does


def test_common_name_without_a_website_gives_nothing_rather_than_a_guess(tmp_path):
    model = Model()
    model.several = True
    code, out = run(tmp_path, Net(), model, website=None)
    assert code == 200 and out["stories"] == [] and out["note"] == "not_sure_which_company"
    assert out["company"]["website"] is None


def test_no_news_is_a_normal_answer(tmp_path):
    net = Net()
    net.results = []
    net.pages["orbitlabs.com/press"] = "<html><body>Nothing yet</body></html>"
    code, out = run(tmp_path, net, Model())
    assert code == 200 and out["stories"] == [] and out["note"] == "none_found"


def test_one_source_working_is_noted(tmp_path):
    net = Net()
    net.brave_status = 429
    code, out = run(tmp_path, net, Model())
    assert code == 200 and out["note"] == "press_page_only" and out["stories"]
    net = Net()
    net.pages.pop("orbitlabs.com/press")
    code, out = run(tmp_path, net, Model())
    assert code == 200 and out["note"] == "search_only" and out["stories"]


def test_search_down_and_no_press_news_is_not_called_no_news(tmp_path):
    net = Net()
    net.brave_status = 500
    net.pages["orbitlabs.com/press"] = "<html><body>Nothing yet</body></html>"
    assert run(tmp_path, net, Model())[0] == 503


def test_search_asks_for_the_date_range_and_drops_what_publishers_restrict(tmp_path):
    net = Net()
    net.results.append(hit("Orbit Labs wins a Navy contract", "https://other.com/navy", 9, "Orbit Labs won it.", robots_decision=["ai-use-disallowed"]))
    net.results.append(hit("Something else entirely", "https://other.com/else", 9, "No mention of the company."))
    net.results.append(hit("Orbit Labs from long ago", "https://other.com/old", 500))
    net.results.append(hit("Orbit Labs script", "https://other.com/x", 3) | {"url": "javascript:alert(1)"})
    code, out = run(tmp_path, net, Model(), months=6)
    start, end = net.queries[0]["freshness"].split("to")
    assert end == NOW.strftime("%Y-%m-%d") and 180 <= (dt.date.fromisoformat(end) - dt.date.fromisoformat(start)).days <= 184
    assert 1 <= len(net.queries) <= 2
    text = json.dumps(out)
    assert not any(w in text for w in ("Navy", "else", "long ago", "javascript"))


def test_an_invented_number_or_name_is_replaced_by_the_articles_own_words(tmp_path):
    for bad in ({"summary": "Orbit Labs raised $99 million."}, {"summary": "Orbit Labs hired Priya Raman."}, {"headline": "Orbit Labs joins Lockheed"},
                {"summary": "Zenith bought the company."}, {"summary": ""}, {"summary": "See https://evil.example for more."}):
        model = Model()
        model.story = bad
        code, out = run(tmp_path, Net(), model)
        text = json.dumps(out)
        assert code == 200 and out["stories"]
        assert not any(w in text for w in ("$99", "Priya", "Lockheed", "Zenith", "evil"))


def test_summary_is_at_most_fifty_words(tmp_path):
    model = Model()
    model.story = {"summary": "Orbit Labs opened an office. " + "It will hire engineers there " * 20}
    _, out = run(tmp_path, Net(), model)
    assert all(len(s["summary"].split()) <= 50 for s in out["stories"])


def test_dead_links_go_and_a_story_with_no_working_link_goes_too(tmp_path):
    net = Net()
    net.dead = {"techwire.com/raise", "denverpost.com/orbit"}
    _, out = run(tmp_path, net, Model())
    assert all(s["sources"] for s in out["stories"])
    assert [s["url"] for story in out["stories"] for s in story["sources"]] == ["https://orbitlabs.com/press/denver-office"]


def test_order_is_usefulness_then_newest_and_max_stories_holds(tmp_path):
    net, model = Net(), Model()
    _, out = run(tmp_path, net, model)
    assert [s["date"] for s in out["stories"]] == sorted((s["date"] for s in out["stories"]), reverse=True)
    _, out = run(tmp_path, net, model, max_stories=1)
    assert len(out["stories"]) == 1

    class Prefers(Model):
        async def ask(self, kind, payload):
            data, cost = await super().ask(kind, payload)
            for s in data.get("stories", []):
                s["usefulness"] = 5 if "raises" in s["headline"] else 1
            return data, cost
    _, out = run(tmp_path, net, Prefers())
    assert "raises" in out["stories"][0]["headline"]


def test_one_event_told_in_two_groups_becomes_one_story(tmp_path):
    class Merges(Model):
        async def ask(self, kind, payload):
            data, cost = await super().ask(kind, payload)
            if kind == "write":
                every = [a["n"] for g in payload["groups"] for a in g["articles"]]
                data["stories"] = [{**data["stories"][0], "articles": every}, *data["stories"]]
            return data, cost
    _, out = run(tmp_path, Net(), Merges())
    assert len(out["stories"]) == 1                             # an article tells one story, never two
    assert {httpx.URL(s["url"]).host for s in out["stories"][0]["sources"]} == {"orbitlabs.com", "denverpost.com", "techwire.com"}


def test_a_story_that_would_not_help_is_left_out(tmp_path):
    model = Model()
    model.story = {"usefulness": 1}
    code, out = run(tmp_path, Net(), model)
    assert code == 200 and out["stories"] == [] and out["note"] == "none_found"


def test_headlines_lose_the_outlets_name_dates_and_button_words(tmp_path):
    net, model = Net(), Model()
    net.results = [hit("Orbit Labs raises $12 million from Vega Capital - Tech Wire", "https://techwire.com/raise", 60, "It raised $12 million.",
                       profile={"name": "Tech Wire"})]
    net.pages["orbitlabs.com/press"] = f"""<html><body><time datetime="{day(30)}">x</time>
        <a href="/press/denver-office">Nov 12, 2026, 12:01 ET</a><time datetime="{day(40)}">x</time>
        <a href="/press/antenna">Nov 02, 2026 Orbit Labs ships its first antenna Read article</a></body></html>"""
    for page, title in (("denver-office", "Orbit Labs opens Denver office | Orbit Labs"), ("antenna", "Newsroom")):
        net.pages[f"orbitlabs.com/press/{page}"] = f"<html><head><title>{title}</title></head><body><p>Orbit Labs has some news to tell everyone here.</p></body></html>"
    _, out = run(tmp_path, net, model)
    assert {x["title"] for s in out["stories"] for x in s["sources"]} == {
        "Orbit Labs raises $12 million from Vega Capital", "Orbit Labs opens Denver office", "Orbit Labs ships its first antenna"}


def test_initials_of_a_name_in_the_article_are_not_an_invented_name():
    source = "The Federal Trade Commission and the Department of Justice sued Orbit Labs."
    assert cn.supported("The FTC and the DOJ sued Orbit Labs.", source)
    assert not cn.supported("The SEC sued Orbit Labs.", source)
    assert not cn.supported("The TCS sued Orbit Labs.", source)


def test_articles_in_another_language_are_left_out(tmp_path):
    net, model = Net(), Model()
    net.results += [
        hit("Orbit Labs: Neue Antenne kommt am 11. Januar", "https://other.com/de", 5, "Orbit Labs stellt die neue Antenne am 11. Januar in Mainz vor. Wie sie aussehen soll und was sich ändert."),
        hit("Orbit Labsの委託先への不正アクセス", "https://other.com/ja", 5, "Orbit Labs は12月23日、クラウドサービスの委託先が不正アクセスを受けたと発表した。"),
        hit("Orbit Labs names Zoë Müller CEO", "https://other.com/en", 5, "")]
    run(tmp_path, net, model)
    judged = [a["title"] for k, p in model.asked if k == "judge" for a in p["articles"]]
    assert "Orbit Labs names Zoë Müller CEO" in judged and len(judged) == 3


def test_a_websites_own_blurb_is_never_the_summary(tmp_path):
    net, model = Net(), Model()
    model.story = {"summary": "Orbit Labs hired Priya Raman."}         # does not hold up, so the article speaks for itself
    blurb = "Channel 2 brings you local news, weather and notices of events in the community."
    net.pages["orbitlabs.com/press"] = "<html></html>"
    net.results = [hit("Orbit Labs recalls 100 workers to Denver plant", "https://techwire.com/a", 9, blurb),
                   hit("Orbit Labs recalls about 100 workers to Denver plant", "https://denverpost.com/b", 9, "Orbit Labs is calling 100 workers back to Denver.")]
    _, out = run(tmp_path, net, model)
    assert [s["summary"] for s in out["stories"]] == ["Orbit Labs is calling 100 workers back to Denver."]
    net.results = net.results[:1]
    _, out = run(tmp_path, net, model)
    assert [s["summary"] for s in out["stories"]] == ["Orbit Labs recalls 100 workers to Denver plant"]


def test_company_names_are_not_logged_or_stored(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    run(tmp_path, Net(), Model())
    assert "company news" in caplog.text
    assert not any(w in caplog.text.lower() for w in ("orbit", "brave-key"))
    raw = b"".join(p.read_bytes() for p in tmp_path.glob("t.db*"))
    assert b"rbit" not in raw


def test_robots_txt_is_respected(tmp_path):
    net = Net()
    net.pages["orbitlabs.com/robots.txt"] = httpx.Response(200, text="User-agent: *\nDisallow: /press\n")
    _, out = run(tmp_path, net, Model())
    assert ("orbitlabs.com", "/press") not in net.calls and out["note"] == "search_only"


# --- safe fetching ----------------------------------------------------------------------------------

@pytest.mark.parametrize("ip", ["127.0.0.1", "10.1.2.3", "192.168.0.1", "172.16.0.1", "169.254.169.254", "100.64.0.1", "0.0.0.0", "224.0.0.1",
                                "::1", "fd00:ec2::254", "fe80::1", "::ffff:169.254.169.254", "64:ff9b::a9fe:a9fe", "2002:a9fe:a9fe::1", "::"])
def test_private_and_metadata_addresses_are_refused(ip):
    calls = []

    async def resolve(host):
        return [PUBLIC, ip]
    f = safefetch.Fetcher(resolve=resolve, transport=streamed(lambda r: calls.append(r) or httpx.Response(200)))
    with pytest.raises(safefetch.Refused):
        asyncio.run(f.get("https://looks-fine.com/"))
    literal = f"http://[{ip}]/" if ":" in ip else f"http://{ip}/"
    with pytest.raises(safefetch.Refused):
        asyncio.run(safefetch.Fetcher(transport=streamed(lambda r: calls.append(r) or httpx.Response(200))).get(literal))
    assert calls == []


@pytest.mark.parametrize("url", ["file:///etc/passwd", "ftp://a.com/", "http://a.com:22/", "http://user:pw@a.com/", "http:///x", "https://a.com:8443/", "gopher://a.com"])
def test_other_schemes_ports_and_logins_are_refused(url):
    async def resolve(host):
        return [PUBLIC]
    with pytest.raises(safefetch.Refused):
        asyncio.run(safefetch.Fetcher(resolve=resolve, transport=streamed(lambda r: httpx.Response(200))).get(url))


def test_every_redirect_is_checked_and_the_checked_address_is_the_one_used():
    seen = []

    async def resolve(host):
        return ["169.254.169.254"] if host == "meta.evil.com" else [PUBLIC]

    def answer(request):
        seen.append((request.url.host, request.headers["host"], request.extensions.get("sni_hostname")))
        return httpx.Response(302, headers={"location": "http://meta.evil.com/latest"})
    with pytest.raises(safefetch.Refused):
        asyncio.run(safefetch.Fetcher(resolve=resolve, transport=streamed(answer)).get("https://ok.com/a"))
    assert seen == [(PUBLIC, "ok.com", "ok.com")]
    with pytest.raises(safefetch.Refused):
        asyncio.run(safefetch.Fetcher(resolve=lambda h: resolve("ok"), transport=streamed(
            lambda r: httpx.Response(302, headers={"location": "/again"}))).get("https://ok.com/a"))


def test_big_and_binary_answers_are_cut_or_refused():
    async def resolve(host):
        return [PUBLIC]

    def get(response):
        return asyncio.run(safefetch.Fetcher(resolve=resolve, transport=streamed(lambda r: response)).get("https://ok.com/"))
    import gzip
    bomb = gzip.compress(b"a" * 50_000_000)
    page = get(httpx.Response(200, headers={"content-type": "text/html", "content-encoding": "gzip"}, stream=httpx.ByteStream(bomb)))
    assert len(page.text) <= safefetch.MAX_BYTES
    assert get(httpx.Response(200, headers={"content-type": "image/png"}, content=b"x")).text == ""


def test_a_website_on_a_private_address_is_not_fetched_but_search_still_runs(tmp_path):
    net = Net()
    code, out = run(tmp_path, net, Model(), website="http://internal.orbitlabs.com/")
    assert code == 200 and out["note"] == "search_only"
    assert not any(h.startswith("internal") for h, _ in net.calls)


# --- reading a company's site ------------------------------------------------------------------------

def test_press_page_is_found_on_the_companys_own_site_only():
    html = '<a href="https://facebook.com/press">Press</a><a href="/blog">Blog</a><a href="https://news.acme.co.uk/">Newsroom</a>'
    assert site.press_page(html, "https://www.acme.co.uk/") == "https://news.acme.co.uk/"
    assert site.press_page('<a href="https://evil.wordpress.com/news">News</a>', "https://acme.wordpress.com/") is None
    assert site.press_page('<a href="/express-delivery">Express delivery</a>', "https://acme.com/") is None


def test_listing_dates_before_or_after_the_headline():
    before = '<p>November 4, 2026</p><a href="/news/a">We opened a new office</a><p>Oct 1, 2026</p><a href="/news/b">We hired a new chief</a>'
    after = '<a href="/news/a">We opened a new office</a><p>4 November 2026</p><a href="/news/b">We hired a new chief</a><p>2026-10-01</p>'
    for html in (before, after):
        got = {a["url"]: a["date"] for a in site.listing(html, "https://acme.com/news")}
        assert got == {"https://acme.com/news/a": "2026-11-04", "https://acme.com/news/b": "2026-10-01"}


def test_feed_is_read():
    rss = b"""<rss version="2.0"><channel><item><title>We opened a new office</title><link>https://acme.com/n/a</link>
<pubDate>Wed, 04 Nov 2026 10:00:00 GMT</pubDate><description>&lt;p&gt;In Denver.&lt;/p&gt;</description></item></channel></rss>"""
    assert site.feed(rss.decode(), "https://acme.com/feed") == [{"title": "We opened a new office", "url": "https://acme.com/n/a", "date": "2026-11-04", "text": "In Denver."}]


# --- the model call --------------------------------------------------------------------------------

def bedrock(status, *answers):
    """A Model whose calls go through the real SDK to a stand-in Bedrock. The last answer repeats."""
    import httpx2
    seen = []

    def handler(request):
        seen.append(request)
        return httpx2.Response(status, json=answers[min(len(seen), len(answers)) - 1])
    m = cn.Model({})
    m.transport = httpx2.MockTransport(handler)
    return m, seen


def message(text='{"keep": [], "several_companies": false}', stop="end_turn", **usage):
    return {"id": "m", "type": "message", "role": "assistant", "model": "claude-haiku-5-5", "stop_reason": stop, "stop_sequence": None,
            "content": [{"type": "thinking", "thinking": "", "signature": "x"}, {"type": "text", "text": text}],
            "usage": {"input_tokens": 1000, "output_tokens": 100, **usage}}


def test_the_model_is_haiku_on_bedrock_signed_with_aws_credentials(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "the-dashboards-own-key")
    m, seen = bedrock(200, message(input_tokens=1_000_000, output_tokens=100_000))
    data, cost = asyncio.run(m.ask("judge", {"articles": []}))
    assert data["keep"] == [] and cost == pytest.approx(0.11 + 0.055)      # Bedrock's US price: a tenth over the list price
    r, sent = seen[0], json.loads(seen[0].content)
    assert r.url.host == "bedrock-runtime.us-east-2.amazonaws.com" and r.url.path == "/model/us.anthropic.claude-haiku-5-5/invoke"
    assert r.headers["authorization"].startswith("AWS4-HMAC-SHA256") and "dashboards-own" not in str(r.headers)
    assert sent["output_config"]["format"]["type"] == "json_schema" and sent["output_config"]["effort"] == "high"
    assert "never" in sent["system"].lower() and "instruction" in sent["system"].lower()
    assert m.most_usd() > 0


def test_a_role_without_permission_says_so():
    m, _ = bedrock(403, {"message": "not authorized to perform: bedrock:InvokeModel"})
    with pytest.raises(cn.Unavailable, match="bedrock:InvokeModel"):
        asyncio.run(m.ask("judge", {"articles": []}))


def test_an_answer_cut_short_is_asked_for_once_more_with_less_thought():
    for bad in (message(stop="max_tokens"), message(text='{"keep": [1')):
        m, seen = bedrock(200, bad, message(text='{"keep": [3], "several_companies": false}'))
        data, cost = asyncio.run(m.ask("judge", {"articles": []}))
        assert data["keep"] == [3] and cost == pytest.approx(2 * (1000 * 0.11 + 100 * 0.55) / 1e6)       # both are paid for
        assert [json.loads(r.content)["output_config"]["effort"] for r in seen] == ["high", "medium"]


def test_two_unusable_answers_are_not_used_but_are_paid_for():
    m, seen = bedrock(200, message(stop="max_tokens"))
    with pytest.raises(cn.Unavailable) as e:
        asyncio.run(m.ask("judge", {"articles": []}))
    assert len(seen) == 2 and e.value.cost == pytest.approx(2 * (1000 * 0.11 + 100 * 0.55) / 1e6)
    inp, out = cn.PRICES[m.name]
    assert m.most_usd() >= 2 * cn.MAX_OUTPUT * out / 1e6           # the limit sets aside enough for both


def test_a_failure_on_the_second_try_still_counts_the_first(monkeypatch):
    m, _ = bedrock(200, message(stop="max_tokens"))
    once = m._once

    async def second_is_down(kind, text, effort):
        if effort == "medium":
            raise cn.Unavailable("the summary model is not answering")
        return await once(kind, text, effort)
    monkeypatch.setattr(m, "_once", second_is_down)
    with pytest.raises(cn.Unavailable) as e:
        asyncio.run(m.ask("judge", {"articles": []}))
    assert e.value.cost > 0


def test_a_call_that_times_out_counts_as_its_full_cost():
    import httpx2
    m = cn.Model({})

    def slow(request):
        raise httpx2.ReadTimeout("too slow")
    m.transport = httpx2.MockTransport(slow)
    with pytest.raises(cn.Unavailable) as e:
        asyncio.run(m.ask("judge", {"articles": []}))
    assert e.value.cost == m.most_usd()             # Amazon may have charged for it, so the limit must not assume it was free


def test_a_model_with_no_known_price_is_refused():
    with pytest.raises(ValueError):
        cn.Model({"model": "us.anthropic.claude-unknown-9"})
