"""Fetchers. Each returns a list of Items, or raises; the caller decides what a failure means."""
from __future__ import annotations

import calendar
import html
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

import feedparser

from . import config, net
from .tex import tidy
from .models import Item, arxiv_ids_in

_TAG_RE = re.compile(r"<[^>]+>")


def strip_html(text: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(_TAG_RE.sub(" ", text or ""))).strip()


def _parsed_time(struct) -> datetime | None:
    if not struct:
        return None
    return datetime.fromtimestamp(calendar.timegm(struct), tz=timezone.utc)


def _feed(url: str):
    parsed = feedparser.parse(net.get(url).content)
    if parsed.bozo and not parsed.entries:
        raise RuntimeError(f"could not parse feed {url}: {parsed.bozo_exception}")
    return parsed


# --- arXiv -------------------------------------------------------------------

def fetch_arxiv() -> list[Item]:
    """Today's new submissions and cross-lists (replacements are skipped)."""
    items = []
    for e in _feed(config.ARXIV_FEED).entries:
        if e.get("arxiv_announce_type") not in ("new", "cross"):
            continue
        cats = [t.term for t in e.get("tags", [])]
        if not cats or cats[0] in config.ARXIV_EXCLUDE_PRIMARY:
            continue
        ids = arxiv_ids_in(e.link)
        if not ids:
            continue
        aid = ids[0]
        summary = e.get("summary", "")
        if "Abstract:" in summary:
            summary = summary.split("Abstract:", 1)[1]
        authors = [a.strip() for a in (e.get("author") or "").split(",") if a.strip()]
        is_math = any(c.startswith("math.") for c in cats)
        item = Item(
            id=f"arxiv:{aid}",
            source="arxiv",
            title=tidy(strip_html(e.title)),
            url=f"https://arxiv.org/abs/{aid}",
            summary=tidy(strip_html(summary)),
            authors=authors,
            categories=cats,
            published=_parsed_time(e.get("published_parsed")),
            group="arxiv_math" if is_math else "arxiv_ai",
            arxiv_ids=[aid],
            signals={"announce_type": e.get("arxiv_announce_type")},
            topics=(["math"] if is_math else []) + (["ai"] if any(c.startswith("cs.") for c in cats) else []),
        )
        item.add_primary(item.url)
        items.append(item)
    return items


# --- Hacker News -------------------------------------------------------------

HN_SEARCH = "https://hn.algolia.com/api/v1/search_by_date"


def fetch_hn(window_hours: float, min_points: int) -> list[Item]:
    since = int(time.time() - window_hours * 3600)
    params = {
        "tags": "story",
        "numericFilters": f"points>={min_points},created_at_i>{since}",
        "hitsPerPage": 1000,
    }
    hits = net.get(HN_SEARCH, params=params).json()["hits"]
    now = time.time()
    items = []
    for h in hits:
        hn_url = f"https://news.ycombinator.com/item?id={h['objectID']}"
        url = h.get("url") or hn_url
        age = max((now - h["created_at_i"]) / 3600, 0.01)
        points = h.get("points") or 0
        item = Item(
            id=f"hn:{h['objectID']}",
            source="hn",
            title=strip_html(h.get("title") or ""),
            url=url,
            summary=strip_html(h.get("story_text") or "")[:1500],
            published=datetime.fromtimestamp(h["created_at_i"], tz=timezone.utc),
            group="news",
            arxiv_ids=arxiv_ids_in(url),
            signals={
                "points": points,
                "comments": h.get("num_comments") or 0,
                "age_hours": round(age, 1),
                "velocity": round(points / max(age, 1.0), 1),
                "domain": urlparse(url).netloc.removeprefix("www."),
            },
        )
        if url != hn_url:
            item.links["HN discussion"] = hn_url
        items.append(item)
    return items


# --- Quanta ------------------------------------------------------------------

def fetch_quanta(window_days: float = config.QUANTA_WINDOW_DAYS) -> list[Item]:
    cutoff = datetime.now(timezone.utc) - timedelta(days=window_days)
    items = []
    for e in _feed(config.QUANTA_FEED).entries:
        published = _parsed_time(e.get("published_parsed"))
        if published and published < cutoff:
            continue
        desc = strip_html(re.split(r"<p>The post ", e.get("summary", ""), maxsplit=1)[0])
        slug = urlparse(e.link).path.strip("/").split("/")[-1]
        items.append(Item(
            id=f"quanta:{slug}",
            source="quanta",
            title=strip_html(e.title),
            url=e.link,
            summary=desc,
            authors=[e.get("author", "")] if e.get("author") else [],
            categories=[t.term for t in e.get("tags", [])],
            published=published,
            group="news",
            topics=_quanta_topics([t.term for t in e.get("tags", [])]),
        ))
    return items


def _quanta_topics(tags: list[str]) -> list[str]:
    topics = (["math"] if "Mathematics" in tags else []) + (["ai"] if "artificial intelligence" in
                                                             " ".join(tags).lower() else [])
    return topics  # empty for other sections: the pre-filter decides


# --- r/math (best effort) ------------------------------------------------------

def fetch_reddit() -> list[Item]:
    items = []
    for e in _feed(config.REDDIT_FEED).entries:
        items.append(Item(
            id=f"reddit:{e.get('id', e.link)}",
            source="reddit",
            title=strip_html(e.title),
            url=e.link,
            summary=strip_html(e.get("summary", ""))[:1500],
            published=_parsed_time(e.get("updated_parsed")),
            group="news",
            arxiv_ids=arxiv_ids_in(e.get("summary", "")),
            topics=["math"],
        ))
    return items


# --- AI lab blogs ----------------------------------------------------------------

_MONTH_DATE = re.compile(r"(January|February|March|April|May|June|July|August|September|October|"
                         r"November|December) (\d{1,2}), (20\d\d)")


def _meta(html_text: str, key: str) -> str:
    for pattern in (rf'<meta[^>]+(?:property|name)="{re.escape(key)}"[^>]+content="([^"]*)"',
                    rf'<meta[^>]+content="([^"]*)"[^>]+(?:property|name)="{re.escape(key)}"'):
        m = re.search(pattern, html_text)
        if m:
            return html.unescape(m.group(1)).strip()
    return ""


def _iso(text: str) -> datetime | None:
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _page(url: str) -> dict:
    """Title, description and publish date of one blog post, from its HTML."""
    text = net.get(url).text[:3_000_000]
    published = _iso(_meta(text, "article:published_time"))
    date_only = False
    if not published:
        m = re.search(r'"datePublished"\s*:\s*"([^"]+)"', text)
        published = _iso(m.group(1)) if m else None
    if not published:
        m = _MONTH_DATE.search(text)
        if m:
            published = datetime.strptime(" ".join(m.groups()), "%B %d %Y").replace(tzinfo=timezone.utc)
            date_only = True
    title = _meta(text, "og:title") or strip_html((re.search(r"<title>(.*?)</title>", text, re.S) or [None, ""])[1])
    return {"title": strip_html(title), "summary": strip_html(_meta(text, "og:description")),
            "published": published, "date_only": date_only}


_LONG_AGO = datetime(2000, 1, 1, tzinfo=timezone.utc)


def _lab_posts(name: str, cfg: dict, since: datetime, seen: dict[str, str]) -> list[dict]:
    if "rss" in cfg:
        return [{"url": e.link, "title": strip_html(e.title), "summary": strip_html(e.get("summary", ""))[:1500],
                 "published": _parsed_time(e.get("published_parsed")), "date_only": False,
                 "tags": [t.term for t in e.get("tags", [])]}
                for e in _feed(cfg["rss"]).entries]
    posts = []
    if "sitemap" in cfg:
        # Some pages (model launches) carry no date at all, and the sitemap's "last changed"
        # time also moves when an old page is edited. So the bot remembers when it first saw
        # each page (`seen`, kept in the state file); a page without a date of its own is new
        # for the window after it first appeared. The very first run seeds `seen` from the
        # sitemap times.
        xml = net.get(cfg["sitemap"]).text
        first_run, now = not seen, datetime.now(timezone.utc)
        recent = []
        for loc, lastmod in re.findall(r"<loc>([^<]+)</loc>\s*(?:<lastmod>([^<]+)</lastmod>)?", xml):
            url, modified = loc.strip(), _iso(lastmod) if lastmod else None
            if not re.search(cfg["path"], urlparse(url).path):
                continue
            if url not in seen:
                # First run: pages with no sitemap time count as old (they are index pages).
                seen[url] = ((modified or _LONG_AGO) if first_run else now).isoformat()
            first_seen = _iso(seen[url])
            if (modified and modified >= since) or first_seen >= since:
                recent.append((max(filter(None, [modified, first_seen])), url, modified, first_seen))
        for _, url, modified, first_seen in sorted(recent, reverse=True)[:config.LAB_MAX_PAGES]:
            page = _page(url)
            if page["published"] is None or page["date_only"]:
                # No date in the page's own tags (a date found in the text can be a citation).
                page["published"], page["date_only"] = first_seen, False
            elif page["published"].time() == datetime.min.time():
                # Dated by day only. A sitemap time within two days is the real publish time;
                # otherwise judge freshness by the day.
                if modified and timedelta(0) <= modified - page["published"] <= timedelta(days=2):
                    page["published"] = modified
                else:
                    page["date_only"] = True
            posts.append({"url": url, **page})
    elif "listing" in cfg:
        listing = net.get(cfg["listing"]).text
        links = list(dict.fromkeys(re.findall(cfg["link"], listing)))
        for url in links[:cfg.get("max_pages", config.LAB_MAX_PAGES)]:
            posts.append({"url": url, **_page(url)})
    return posts


def fetch_lab(name: str, window_hours: float, seen: dict[str, str] | None = None) -> list[Item]:
    """New posts from one lab's blog. Lab posts are AI news and their own primary source.
    `seen` (url -> first seen, ISO time) is updated in place for sitemap-based labs."""
    cfg = config.LABS[name]
    since = datetime.now(timezone.utc) - timedelta(hours=window_hours)
    items = []
    for post in _lab_posts(name, cfg, since, {} if seen is None else seen):
        published, url = post.get("published"), post["url"]
        if not published or not post.get("title"):
            continue
        fresh = published.date() >= since.date() if post.get("date_only") else published >= since
        if not fresh or (cfg.get("skip") and re.search(cfg["skip"], url)):
            continue
        item = Item(
            id=f"lab:{urlparse(url).netloc.removeprefix('www.')}{urlparse(url).path.rstrip('/')}",
            source="lab",
            title=post["title"],
            url=url,
            summary=post.get("summary", ""),
            authors=[name],
            categories=post.get("tags", [])[:3],
            published=published,
            group="labs",
            signals={"lab": name},
            topics=["ai"],
        )
        item.add_primary(url)
        items.append(item)
    return items


# --- Hugging Face Daily Papers -----------------------------------------------------

def fetch_hf(window_hours: float = config.HF_WINDOW_HOURS, min_upvotes: int = config.HF_MIN_UPVOTES) -> list[Item]:
    since = datetime.now(timezone.utc) - timedelta(hours=window_hours)
    items = []
    for entry in net.get(config.HF_PAPERS_API).json():
        paper = entry.get("paper") or {}
        aid, upvotes = str(paper.get("id", "")), int(paper.get("upvotes") or 0)
        when = _iso(paper.get("submittedOnDailyAt") or entry.get("publishedAt") or "")
        if not re.fullmatch(r"\d{4}\.\d{4,5}", aid) or upvotes < min_upvotes or not when or when < since:
            continue
        page = f"https://huggingface.co/papers/{aid}"
        item = Item(
            id=f"hf:{aid}",
            source="hf",
            title=tidy(strip_html(entry.get("title") or paper.get("title") or "")),
            url=page,
            summary=tidy(strip_html(paper.get("summary") or entry.get("summary") or ""))[:1500],
            authors=[a.get("name", "") for a in paper.get("authors", []) if a.get("name")],
            published=when,
            group="hf",
            arxiv_ids=[aid],
            signals={"upvotes": upvotes},
            topics=["ai"],
        )
        item.add_primary(f"https://arxiv.org/abs/{aid}")
        item.links["Hugging Face"] = page
        items.append(item)
    return items
