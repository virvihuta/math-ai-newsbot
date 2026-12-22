"""Offline tests: no network, no API key. Run with `pytest -q`."""
from datetime import date, datetime
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

import json

from newsbot import config, enrich, flags, llm, main, publish, rank
from newsbot.tex import tidy
from newsbot.models import Item, arxiv_ids_in
from newsbot.state import State


def paper(aid="2612.00001", cats=("math.NT",), title="On primes in short intervals", authors=("A. Author", "B. Author")):
    it = Item(id=f"arxiv:{aid}", source="arxiv", title=title, url=f"https://arxiv.org/abs/{aid}",
              summary="We prove a new bound.", authors=list(authors), categories=list(cats),
              group="arxiv_math", arxiv_ids=[aid])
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
        {"ref": 1, "primary_link": 99, "one_liner": "Two authors post a bound.", "why_it_matters": "W",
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
