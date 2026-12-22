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
        ))
    return items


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
        ))
    return items
