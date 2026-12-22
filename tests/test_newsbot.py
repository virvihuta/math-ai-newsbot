"""Offline tests: no network, no API key. Run with `pytest -q`."""
import json
import shutil
import subprocess
import time
from pathlib import Path
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from newsbot import config, enrich, flags, llm, main, publish, rank, sources
from newsbot.tex import tidy
from newsbot.models import Item, arxiv_ids_in
from newsbot.state import State


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Every fetch fails unless a test provides the data, so tests never touch the web."""
    def blocked(*a, **k):
        raise RuntimeError("no network in tests")
    monkeypatch.setattr("newsbot.net.get", blocked)
    monkeypatch.setattr("newsbot.sources._feed", blocked)
    monkeypatch.setattr(main, "link_works", lambda url: True)


def lab_post(url="https://openai.com/index/voyager", title="Introducing Voyager", relevance=8.0, **kw):
    it = Item(id=f"lab:{url}", source="lab", title=title, url=url, group="labs", topics=["ai"],
              signals={"lab": "OpenAI"}, authors=["OpenAI"], **kw)
    it.add_primary(url)
    it.relevance = relevance
    return it


def paper(aid="2612.00001", cats=("math.NT",), title="On primes in short intervals", authors=("A. Author", "B. Author")):
    is_math = any(c.startswith("math.") for c in cats)
    it = Item(id=f"arxiv:{aid}", source="arxiv", title=title, url=f"https://arxiv.org/abs/{aid}",
              summary="We prove a new bound.", authors=list(authors), categories=list(cats),
              group="arxiv_math" if is_math else "arxiv_ai", arxiv_ids=[aid],
              topics=(["math"] if is_math else []) + (["ai"] if any(c.startswith("cs.") for c in cats) else []))
    it.add_primary(it.url)
    return it


def hn(oid="1", url="https://example.com/news", points=300, title="Big math news"):
    it = Item(id=f"hn:{oid}", source="hn", title=title, url=url, arxiv_ids=arxiv_ids_in(url),
              signals={"points": points, "comments": 50, "age_hours": 3.0, "velocity": points / 3})
    it.links["HN discussion"] = f"https://news.ycombinator.com/item?id={oid}"
    return it


# --- parsing helpers -----------------------------------------------------------

def test_arxiv_ids_normalise_versions_and_pdf_links():
    text = 'see https://arxiv.org/pdf/2612.12345v2 and <a href="https://arxiv.org/abs/2612.12345">'
    assert arxiv_ids_in(text) == ["2612.12345"]


def test_paper_links_found_in_article_html():
    html = ('<a href="https://arxiv.org/pdf/2610.07584v1">paper</a> '
            '<a href="https://doi.org/10.1007/s00222-026-01234-5">journal</a>.')
    assert enrich.paper_links_in(html) == [
        "https://arxiv.org/abs/2610.07584", "https://doi.org/10.1007/s00222-026-01234-5"]


def test_lab_blog_counts_as_primary():
    assert enrich.is_primary_domain("https://openai.com/index/voyager/")
    assert enrich.is_primary_domain("https://www.nature.com/articles/s41586-026-1")
    assert not enrich.is_primary_domain("https://www.reuters.com/tech/x")


@pytest.mark.parametrize("raw,clean", [
    (r"A proof of the Bollob\'as--Leader conjecture", "A proof of the Bollobás–Leader conjecture"),
    (r"The maximum size of a Sidon set in $\mathbb F_2^{11}$", "The maximum size of a Sidon set in 𝔽₂¹¹"),
    (r"Kalai's $3^d$ Conjecture", "Kalai's 3ᵈ Conjecture"),
    (r"Sets in $\{0,1\}^n$ with $\varepsilon \le 1/2$", "Sets in {0,1}ⁿ with ε ≤ 1/2"),
    (r"Erd\H{o}s and $O(n\log n)$", "Erdős and O(n log n)"),
    ("A plain title (2026)", "A plain title (2026)"),
])
def test_latex_in_titles_becomes_plain_text(raw, clean):
    assert tidy(raw) == clean


# --- merging and ranking -------------------------------------------------------

def test_hn_story_about_todays_paper_is_merged_into_the_paper():
    p = paper("2612.11111")
    h = hn(url="https://arxiv.org/abs/2612.11111v1")
    h.relevance = 8
    merged = rank.merge([h, p])
    assert len(merged) == 1
    m = merged[0]
    assert m.source == "arxiv" and m.sources == ["arxiv", "hn"]
    assert m.signals["points"] == 300 and m.relevance == 8
    assert m.primary_candidates == ["https://arxiv.org/abs/2612.11111"]
    assert "hn:1" in m.all_ids


def test_more_sources_and_focus_areas_rank_higher():
    a, b = paper("1", cats=("math.NT",)), paper("2", cats=("math.PR",))
    a.relevance = b.relevance = 6
    assert rank.score(a) > rank.score(b)  # number theory is weighted up
    c = paper("3", cats=("math.PR",))
    c.relevance = 6
    c.sources.append("hn")
    assert rank.score(c) > rank.score(b)


def test_math_gm_is_excluded_from_arxiv(monkeypatch):
    entry = lambda cat, aid: SimpleNamespace(  # noqa: E731
        get=lambda k, d=None, _c=cat: {"arxiv_announce_type": "new", "tags": [SimpleNamespace(term=_c)],
                                       "summary": "Abstract: x", "author": "Solo"}.get(k, d),
        link=f"https://arxiv.org/abs/{aid}", title="T")
    feed = SimpleNamespace(entries=[entry("math.GM", "2612.00001"), entry("math.NT", "2612.00002")])
    monkeypatch.setattr("newsbot.sources._feed", lambda url: feed)
    from newsbot import sources
    assert [i.id for i in sources.fetch_arxiv()] == ["arxiv:2612.00002"]


# --- AI sources ------------------------------------------------------------------

NOW = datetime.now(timezone.utc)


def _page_response(text):
    return SimpleNamespace(text=text, json=lambda: json.loads(text))


def test_lab_rss_keeps_new_posts_and_skips_customer_stories(monkeypatch):
    def entry(url, title, hours_ago, tags=()):
        return SimpleNamespace(link=url, title=title, get=lambda k, d=None: {
            "summary": "<p>About it.</p>", "tags": [SimpleNamespace(term=t) for t in tags],
            "published_parsed": time.gmtime((NOW - timedelta(hours=hours_ago)).timestamp())}.get(k, d))
    feed = SimpleNamespace(entries=[
        entry("https://openai.com/index/voyager", "Introducing Voyager", 5, ["Release"]),
        entry("https://openai.com/business/customer-stories/acme", "Acme uses GPT", 5),
        entry("https://openai.com/index/old", "Old post", 24 * 5),
    ])
    monkeypatch.setattr("newsbot.sources._feed", lambda url: feed)
    items = sources.fetch_lab("OpenAI", 36)
    assert [i.title for i in items] == ["Introducing Voyager"]
    it = items[0]
    assert it.topics == ["ai"] and it.group == "labs" and it.primary_candidates == [it.url]
    assert it.signals["lab"] == "OpenAI" and it.categories == ["Release"]


def test_anthropic_sitemap_and_meta_blog_page(monkeypatch):
    today = NOW.strftime("%Y-%m-%d")
    lastmod = (NOW - timedelta(hours=2)).isoformat().replace("+00:00", "Z")
    pages = {
        "https://www.anthropic.com/sitemap.xml":
            f"<url><loc>https://www.anthropic.com/news/new-model</loc><lastmod>{lastmod}</lastmod></url>"
            "<url><loc>https://www.anthropic.com/news/old</loc><lastmod>2025-01-01T00:00:00Z</lastmod></url>"
            f"<url><loc>https://www.anthropic.com/careers</loc><lastmod>{lastmod}</lastmod></url>",
        "https://www.anthropic.com/news/new-model":
            '<meta property="og:title" content="Introducing Claude &amp; friends">'
            f'<meta property="article:published_time" content="{today}T00:00:00.000Z">',
        "https://ai.meta.com/blog/":
            '<a href="https://ai.meta.com/blog/new-thing/">x</a><a href="https://ai.meta.com/blog/old-thing/">y</a>',
        "https://ai.meta.com/blog/new-thing/":
            f'<meta property="og:title" content="New thing"> {NOW.strftime("%B")} {NOW.day}, {NOW.year}',
        "https://ai.meta.com/blog/old-thing/": '<meta property="og:title" content="Old thing"> March 1, 2026',
    }
    monkeypatch.setattr("newsbot.net.get", lambda url, **k: _page_response(pages[url]))
    [post] = sources.fetch_lab("Anthropic", 36)
    assert post.title == "Introducing Claude & friends"
    assert post.published.isoformat().startswith(lastmod[:16])   # the sitemap's time, not midnight
    assert [i.title for i in sources.fetch_lab("Meta AI", 36)] == ["New thing"]


def test_undated_launch_page_is_new_when_first_seen(monkeypatch):
    """Model launch pages have no date: new = first seen in the window, remembered in state."""
    long_ago = "2026-01-05T10:00:00Z"
    sitemap = {"xml": "<url><loc>https://www.anthropic.com/claude-old-model</loc>"
                      f"<lastmod>{long_ago}</lastmod></url>"}
    pages = {"https://www.anthropic.com/claude-old-model": '<meta property="og:title" content="Introducing Old">',
             "https://www.anthropic.com/claude-new-model":
                 '<meta property="og:title" content="Introducing New"> cites a paper from May 22, 2025'}
    monkeypatch.setattr("newsbot.net.get", lambda url, **k: _page_response(
        sitemap["xml"] if url.endswith("sitemap.xml") else pages[url]))
    seen = {}
    assert sources.fetch_lab("Anthropic", 36, seen) == []          # first run: the old page is old
    assert seen["https://www.anthropic.com/claude-old-model"].startswith("2026-01-05")
    # The old page gets edited and a new launch page appears.
    sitemap["xml"] = (f"<url><loc>https://www.anthropic.com/claude-old-model</loc><lastmod>{NOW.isoformat()}</lastmod></url>"
                      "<url><loc>https://www.anthropic.com/claude-new-model</loc></url>")
    assert [i.title for i in sources.fetch_lab("Anthropic", 36, seen)] == ["Introducing New"]


def test_state_remembers_lab_pages(tmp_path):
    st = State(str(tmp_path / "s.json"))
    st.pages["https://x/a"] = "2026-12-22T10:00:00+00:00"
    assert st.pages_changed
    st.save(date(2026, 12, 22))
    again = State(str(tmp_path / "s.json"))
    assert again.pages == {"https://x/a": "2026-12-22T10:00:00+00:00"} and not again.pages_changed


def test_hugging_face_keeps_well_upvoted_recent_papers(monkeypatch):
    when = NOW.isoformat().replace("+00:00", "Z")
    data = [
        {"title": "Agents prove $\\mathbb{R}$ lemmas", "paper": {"id": "2612.11111", "upvotes": 80,
         "submittedOnDailyAt": when, "summary": "We formalize.", "authors": [{"name": "A"}]}},
        {"title": "Small tweak", "paper": {"id": "2612.22222", "upvotes": 3, "submittedOnDailyAt": when}},
        {"title": "Old", "paper": {"id": "2612.33333", "upvotes": 90, "submittedOnDailyAt": "2025-01-01T00:00:00Z"}},
    ]
    monkeypatch.setattr("newsbot.net.get", lambda url, **k: _page_response(json.dumps(data)))
    [it] = sources.fetch_hf(36, 20)
    assert it.title == "Agents prove ℝ lemmas" and it.topics == ["ai"]
    assert it.primary_candidates == ["https://arxiv.org/abs/2612.11111"] and it.signals["upvotes"] == 80


def test_hn_post_about_a_lab_announcement_merges_into_the_lab_post():
    lab = lab_post()
    h = hn(url="https://openai.com/index/voyager/", points=900)
    h.add_topics(["ai"])
    [m] = rank.merge([h, lab])
    assert m.source == "lab" and m.signals["points"] == 900 and "HN discussion" in m.links


def test_ai_news_must_be_big_and_math_angle_ranks_higher():
    small, big = lab_post("https://x.ai/a", relevance=6), lab_post("https://x.ai/b", relevance=8)
    assert not rank.big_enough(small) and rank.big_enough(big)
    assert rank.finalists([small, big]) == [big]
    plain, mathy = lab_post("https://x.ai/c"), lab_post("https://x.ai/d", math_related=True)
    assert rank.score(mathy) > rank.score(plain)
    weak_math = paper("2612.55555", cats=("math.PR",))
    weak_math.relevance = 3
    assert rank.big_enough(weak_math)   # math keeps its own ranking


def test_top5_has_two_math_and_two_ai_when_they_exist():
    s = lambda name, *t: SimpleNamespace(name=name, item=SimpleNamespace(topics=list(t)))  # noqa: E731
    ranked = [s("m1", "math"), s("m2", "math"), s("m3", "math"), s("m4", "math"), s("m5", "math"),
              s("a1", "ai"), s("a2", "ai")]
    assert [x.name for x in rank.choose_mix(ranked, 5, 2)] == ["m1", "m2", "m3", "a1", "a2"]
    one_ai = ranked[:5] + [s("a1", "ai")]
    assert [x.name for x in rank.choose_mix(one_ai, 5, 2)] == ["m1", "m2", "m3", "m4", "a1"]
    both = [s("b", "math", "ai"), s("m1", "math"), s("m2", "math"), s("m3", "math"), s("a1", "ai")]
    assert [x.name for x in rank.choose_mix(both, 5, 2)] == ["b", "m1", "m2", "m3", "a1"]


def test_prefilter_tags_news_and_keeps_source_tags(monkeypatch):
    news, p = hn("3", title="New AI model tops a math benchmark"), paper("2612.66666")
    monkeypatch.setattr(llm, "_json_call", lambda *a, **k: {"picks": [
        {"ref": 1, "score": 9, "topics": ["ai"], "big": True, "math_related": True, "why": "x"},
        {"ref": 2, "score": 6, "topics": ["ai"], "big": False, "math_related": False, "why": "x"}]})
    llm.prefilter([news, p], "news", keep=5)
    assert news.topics == ["ai"] and news.big and news.math_related
    assert p.topics == ["math"]   # arXiv category decides, not the model


def test_card_badges():
    it = lab_post(math_related=True, big=True)
    s = llm.write_without_model([it], 1)[0]
    s.hype_risk, s.flags = "high", ["Benchmark numbers are self-reported by the authors"]
    assert publish.badges(s) == ["big", "math related", "unverified"]
    m = llm.write_without_model([paper()], 1)[0]
    m.flags = ["Preprint: not peer reviewed yet"]
    assert publish.badges(m) == []   # a preprint alone isn't "unverified"
    j = publish.story_json(s)
    assert j["topics"] == ["ai"] and j["headline"] == "Introducing Voyager" and j["sources"] == ["OpenAI"]


def test_lab_alert_needs_the_big_flag():
    assert main.alert_worthy(lab_post(relevance=9, big=True))
    assert not main.alert_worthy(lab_post(relevance=9, big=False))
    news = hn(points=400)
    news.add_topics(["ai"])
    news.relevance = 8
    assert main.alert_worthy(news)


# --- red flags -----------------------------------------------------------------

def test_famous_problem_by_single_author_is_flagged():
    it = paper(title="A proof of the Riemann Hypothesis", authors=("Lone Wolf",))
    got = flags.rule_flags(it)
    assert any("famous open problem by a single author" in f for f in got)
    assert "Preprint: not peer reviewed yet" in got


def test_news_without_primary_source_is_flagged():
    got = flags.rule_flags(hn(title="AI solves math"))
    assert any("No primary source" in f for f in got)
    assert any("Hype wording" in f for f in got)
    assert "Only one source so far" in got


def test_model_concern_that_repeats_a_rule_flag_is_dropped():
    have = ["Preprint: not peer reviewed yet"]
    assert flags.is_repeat("Preprint, not peer reviewed", have)
    assert flags.is_repeat("Not yet peer-reviewed", have)
    assert not flags.is_repeat("Relies on computer searches, which need independent verification", have)
    assert not flags.is_repeat("Single author, claim needs expert review", have)


# --- the writer can't invent links or stories ------------------------------------

def test_writer_output_is_validated(monkeypatch):
    p, h = paper("2612.22222"), hn("9")
    p.flags = ["Preprint: not peer reviewed yet"]
    fake = {"stories": [
        {"ref": 7, "primary_link": 1, "one_liner": "x", "why_it_matters": "x", "hook": "x",
         "crazy_part": "x", "verification": "preprint", "hype_risk": "low", "concerns": []},  # bad ref
        {"ref": 1, "primary_link": 99, "headline": "Two authors claim a new bound on primes",
         "one_liner": "Two authors post a bound.", "why_it_matters": "W",
         "hook": "The final boss of number theory?", "crazy_part": "C", "verification": "preprint",
         "hype_risk": "medium", "concerns": ["Abstract is vague", "Preprint, not peer reviewed"]},
        {"ref": 1, "primary_link": 1, "one_liner": "dup", "why_it_matters": "x", "hook": "x",
         "crazy_part": "x", "verification": "preprint", "hype_risk": "low", "concerns": []},  # repeat
        {"ref": 2, "primary_link": 1, "one_liner": "News", "why_it_matters": "W", "hook": "H",
         "crazy_part": "C", "verification": "news_coverage_only", "hype_risk": "high", "concerns": []},
    ]}
    monkeypatch.setattr(llm, "_json_call", lambda *a, **k: fake)
    stories = llm.write([p, h], 5)
    assert [s.item.id for s in stories] == ["arxiv:2612.22222", "hn:9"]
    assert stories[0].primary_url == "https://arxiv.org/abs/2612.22222"  # bad index -> first allowed link
    assert stories[0].flags == ["Preprint: not peer reviewed yet", "Abstract is vague"]
    assert stories[1].primary_url == "https://example.com/news"  # only link it had
    assert stories[0].headline == "Two authors claim a new bound on primes"
    assert stories[1].headline == "Big math news"   # no headline given -> the title


def test_writer_failure_falls_back_to_rules(monkeypatch):
    def boom(*a, **k):
        raise llm.LLMUnavailable("down")
    monkeypatch.setattr(llm, "_json_call", boom)
    monkeypatch.setattr(main, "link_works", lambda url: True)
    run = main.Run(dry_run=True, no_llm=False)
    run.use_llm = True
    stories = run.write([paper()], 1)
    assert stories[0].written_by == "rules" and "down" in run.llm_problem


def test_prefilter_ignores_out_of_range_refs(monkeypatch):
    items = [paper("1"), paper("2")]
    monkeypatch.setattr(llm, "_json_call", lambda *a, **k: {"picks": [
        {"ref": 2, "score": 12, "why": "great"}, {"ref": 0, "score": 5, "why": "?"}, {"ref": 5, "score": 9, "why": "?"}]})
    llm.prefilter(items, "arxiv_math", keep=5)
    assert items[0].relevance is None and items[1].relevance == 10


# --- saved results for the website ----------------------------------------------

ROME = ZoneInfo(config.TIMEZONE)


def _story(it):
    s = llm.write_without_model([it], 1)[0]
    s.flags = ["Preprint: not peer reviewed yet"]
    return s


def test_story_json_has_every_field_the_page_shows():
    h = hn("5", url="https://www.reuters.com/x")
    j = publish.story_json(_story(h))
    for key in ("title", "one_liner", "why_it_matters", "primary", "hook", "crazy_part", "flags", "hype_risk"):
        assert key in j
    assert j["primary"] == {"url": "https://www.reuters.com/x", "is_paper": False}  # coverage, not a paper
    assert {"label": "HN discussion", "url": "https://news.ycombinator.com/item?id=5"} in j["links"]
    assert j["published"] is None  # HN item with no date: the page says "not recorded"

    p = publish.story_json(_story(paper("2612.33333")))
    assert p["primary"]["is_paper"] and p["areas"] == ["number theory"]


def test_runs_are_saved_by_day_with_an_index(tmp_path):
    store = publish.Store(str(tmp_path))
    d1 = datetime(2026, 12, 21, 6, 17, tzinfo=ROME)
    d2 = datetime(2026, 12, 22, 6, 17, tzinfo=ROME)
    store.add_digest(d1, [_story(paper("1"))], {"scanned": {"arXiv": 10}})
    store.add_digest(d2, [_story(paper("2")), _story(paper("3"))], {})
    store.add_alert(d2.replace(hour=14), _story(hn("7")), {})
    store.add_digest(d2.replace(hour=9), [], {})  # forced re-run: kept, not overwritten
    day2 = json.loads((tmp_path / "days" / "2026-12-22.json").read_text())
    assert [len(r["stories"]) for r in day2["digests"]] == [2, 0]
    assert day2["alerts"][0]["story"]["id"] == "hn:7" and day2["alerts"][0]["at"].startswith("2026-12-22T14:17")
    index = json.loads((tmp_path / "index.json").read_text())
    assert [d["date"] for d in index["days"]] == ["2026-12-22", "2026-12-21"]  # newest first
    assert index["days"][0] == {"date": "2026-12-22", "stories": 0, "has_digest": True, "alerts": 1}


def test_crash_shows_on_the_page_until_the_next_good_run(tmp_path):
    store = publish.Store(str(tmp_path))
    status = tmp_path / "status.json"
    store.clear_problem("digest")
    assert not status.exists()  # a good run with nothing to clear writes nothing
    store.set_problem("digest", datetime(2026, 12, 22, 6, 17, tzinfo=ROME), "RuntimeError: every source failed")
    assert "digest" in json.loads(status.read_text())["problems"]
    store.clear_problem("digest")
    assert json.loads(status.read_text())["problems"] == {}


def test_digest_run_saves_json_and_state(monkeypatch, tmp_path):
    monkeypatch.setattr(main.sources, "fetch_arxiv", lambda: [paper("2612.44444")])
    monkeypatch.setattr(main.sources, "fetch_quanta", lambda: [])
    monkeypatch.setattr(main.sources, "fetch_hn", lambda *a: [])
    monkeypatch.setattr(main.sources, "fetch_reddit", lambda: [])
    monkeypatch.setattr(main, "link_works", lambda url: True)
    st, store = State(str(tmp_path / "s.json")), publish.Store(str(tmp_path / "data"))
    now = datetime(2026, 12, 22, 6, 17, tzinfo=ROME)
    main.run_digest(SimpleNamespace(dry_run=False, no_llm=True, force=False), now, st, store)
    day = json.loads((tmp_path / "data" / "days" / "2026-12-22.json").read_text())
    assert day["digests"][0]["stories"][0]["id"] == "arxiv:2612.44444"
    assert day["digests"][0]["meta"]["model_problem"] == "turned off (--no-llm)"
    assert State(str(tmp_path / "s.json")).already_sent(["arxiv:2612.44444"])


# --- schedule and state ------------------------------------------------------------

def _args(**kw):
    return SimpleNamespace(dry_run=True, no_llm=True, force=False, **kw)


@pytest.mark.parametrize("hour,expected_fetch", [(5, False), (6, True), (7, True)])
def test_digest_waits_for_morning(monkeypatch, tmp_path, hour, expected_fetch):
    called = []
    monkeypatch.setattr(main.sources, "fetch_arxiv", lambda: called.append(1) or [])
    monkeypatch.setattr(main.sources, "fetch_quanta", lambda: [])
    monkeypatch.setattr(main.sources, "fetch_hn", lambda *a: [])
    monkeypatch.setattr(main.sources, "fetch_reddit", lambda: [])
    now = datetime(2026, 12, 22, hour, 17, tzinfo=ZoneInfo(config.TIMEZONE))
    main.run_digest(_args(), now, State(str(tmp_path / "s.json")), publish.Store(str(tmp_path / "data")))
    assert bool(called) == expected_fetch


def test_digest_only_once_per_day(monkeypatch, tmp_path):
    st = State(str(tmp_path / "s.json"))
    st.record("digest", date(2026, 12, 22), ["arxiv:1"])
    monkeypatch.setattr(main.sources, "fetch_arxiv", lambda: pytest.fail("should not fetch"))
    now = datetime(2026, 12, 22, 7, 17, tzinfo=ZoneInfo(config.TIMEZONE))
    main.run_digest(_args(), now, st, publish.Store(str(tmp_path / "data")))


def test_alert_cap_and_quiet_hours(monkeypatch, tmp_path):
    monkeypatch.setattr(main.sources, "fetch_hn", lambda *a: pytest.fail("should not fetch"))
    st = State(str(tmp_path / "s.json"))
    night = datetime(2026, 12, 22, 2, 7, tzinfo=ZoneInfo(config.TIMEZONE))
    store = publish.Store(str(tmp_path / "data"))
    main.run_alert(_args(), night, st, store)
    st.record("alert", date(2026, 12, 22), ["hn:1"])
    st.record("alert", date(2026, 12, 22), ["hn:2"])
    noon = datetime(2026, 12, 22, 12, 7, tzinfo=ZoneInfo(config.TIMEZONE))
    main.run_alert(_args(), noon, st, store)


def test_state_prunes_old_entries(tmp_path):
    st = State(str(tmp_path / "s.json"))
    st.record("digest", date(2026, 11, 1), ["arxiv:old"])
    st.record("digest", date(2026, 12, 20), ["arxiv:new"])
    st.save(date(2026, 12, 21))
    again = State(str(tmp_path / "s.json"))
    assert again.already_sent(["arxiv:new"]) and not again.already_sent(["arxiv:old"])


# --- Copy for Claude --------------------------------------------------------------

ROOT = Path(__file__).resolve().parent.parent
PROMPT_FILE = ROOT / "prompts" / "copy_for_claude.txt"


def test_copy_for_claude_prompt_file_has_every_instruction():
    text = PROMPT_FILE.read_text()
    assert "{{story}}" in text
    for must in ("primary source", "2 or 3 other credible sources", "30 to 45 seconds", "The final boss of X",
                 "Here's the crazy part.", "Comment MATH", "3 alternative opening hooks",
                 "first 3 seconds", "caption", "No em dashes", "too weak or too unverified"):
        assert must in text, must
    assert "\u2014" not in text  # the prompt itself has no em dashes either
    assert text.rstrip().endswith("Give me the script and a list of the facts you checked, with sources.")


def test_site_ships_the_prompt_file():
    assert "cp -R prompts _site/prompts" in (ROOT / ".github/workflows/pages.yml").read_text()
    sw = (ROOT / "site/sw.js").read_text()
    assert '"prompts/copy_for_claude.txt"' in sw and '"claude.js"' in sw  # works offline too
    html = (ROOT / "site/index.html").read_text()
    assert html.index("claude.js") < html.index("app.js")


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
def test_copy_for_claude_text():
    story = {
        "headline": "AI proves a 40-year-old graph conjecture",
        "title": "A proof of the $k$-colouring conjecture",
        "topics": ["math", "ai"],
        "badges": ["math related", "unverified"],
        "published": "2026-12-21T23:30:00+00:00",
        "one_liner": "Researchers say a model found the key lemma; cost was $&100.",
        "why_it_matters": "First open problem of this size closed with AI help.",
        "primary": {"url": "https://arxiv.org/abs/2612.40000", "is_paper": True},
        "links": [{"label": "HN discussion", "url": "https://news.ycombinator.com/item?id=9"},
                  {"label": "Bad", "url": "javascript:alert(1)"}],
        "flags": ["Preprint: not peer reviewed yet"],
        "verification_label": "Preprint",
        "hype_risk": "high",
    }
    script = """
      const c = require(process.argv[1]);
      const fs = require("fs");
      const [template, story] = [fs.readFileSync(process.argv[2], "utf8"), JSON.parse(process.argv[3])];
      process.stdout.write(JSON.stringify({
        full: c.claudePrompt(template, story, { foundAt: "2026-12-22T05:20:00Z" }),
        old: c.storyBlock({ headline: "Old story", primary: {} }, { topics: ["math"], foundAt: "2026-12-20T05:20:00Z" }),
      }));
    """
    out = subprocess.run(["node", "-e", script, str(ROOT / "site/claude.js"), str(PROMPT_FILE), json.dumps(story)],
                         capture_output=True, text=True, check=True).stdout
    got = json.loads(out)
    full = got["full"]
    for line in ("Headline: AI proves a 40-year-old graph conjecture", "Tag: Math + AI",
                 "Published: 22 Dec 2026",  # 23:30 UTC is the next day in Rome
                 "Original title: A proof of the $k$-colouring conjecture",
                 "What happened: Researchers say a model found the key lemma; cost was $&100.",
                 "Why it matters: First open problem", "Primary source: https://arxiv.org/abs/2612.40000",
                 "- HN discussion: https://news.ycombinator.com/item?id=9", "Badges: math related, unverified",
                 "- Preprint: not peer reviewed yet", "Bot's rating: Preprint, hype risk high"):
        assert line in full, line
    assert "javascript:" not in full and "{{story}}" not in full
    assert not any(l.lstrip().startswith("#") for l in full.splitlines())  # notes are left out
    assert full.index("THE STORY") < full.index("Step 1") < full.index("Here's the crazy part.")
    assert full.endswith("Give me the script and a list of the facts you checked, with sources.")
    # Stories saved before the publish date was recorded
    assert "Published: not recorded (my bot found it on 20 Dec 2026)" in got["old"]
    assert "Primary source: none found" in got["old"] and "Red flags: none found automatically" in got["old"]
