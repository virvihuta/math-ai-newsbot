"""Merging duplicates across sources, and the code half of the ranking."""
from __future__ import annotations

import math
import re
from urllib.parse import urlparse

from . import config
from .models import Item

SOURCE_ORDER = {"arxiv": 0, "lab": 1, "hf": 2, "quanta": 3, "hn": 4, "reddit": 5}
LINK_LABELS = {"hn": "HN discussion", "quanta": "Quanta article", "reddit": "r/math thread",
               "hf": "Hugging Face", "lab": "Lab post"}


def _url_key(url: str) -> str:
    u = urlparse(url)
    return "url:" + u.netloc.lower().removeprefix("www.") + u.path.rstrip("/").lower()


def _keys(item: Item) -> list[str]:
    """What makes two items the same story: an arXiv id, or the same page."""
    return [f"arxiv:{a}" for a in item.arxiv_ids] + [_url_key(u) for u in [item.url, *item.primary_candidates]]


def merge(items: list[Item]) -> list[Item]:
    """Fold items about the same paper or page into one, keeping every source and link.

    The most primary entry wins (arXiv paper, then the lab's own post, ...), so it stays
    the primary link and the HN thread / Quanta article become supporting links and
    ranking signals.
    """
    owner_of: dict[str, Item] = {}
    kept: list[Item] = []
    for item in sorted(items, key=lambda i: SOURCE_ORDER.get(i.source, 9)):
        owner = next((owner_of[k] for k in _keys(item) if k in owner_of), None)
        if owner is None or owner is item:
            kept.append(item)
            for k in _keys(item):
                owner_of.setdefault(k, item)
            continue
        owner.merged_ids.append(item.id)
        for s in item.sources:
            if s not in owner.sources:
                owner.sources.append(s)
        owner.links.setdefault(LINK_LABELS.get(item.source, item.source), item.url)
        for label, url in item.links.items():
            owner.links.setdefault(label, url)
        for url in item.primary_candidates:
            owner.add_primary(url)
        for k, v in item.signals.items():
            owner.signals.setdefault(k, v)
        owner.add_topics(item.topics)
        owner.big = owner.big or item.big
        owner.math_related = owner.math_related or item.math_related
        if (item.relevance or 0) > (owner.relevance or 0):
            owner.relevance, owner.relevance_why = item.relevance, item.relevance_why
        if owner.source == "arxiv" and not owner.summary and item.summary:
            owner.summary = item.summary
    return kept


def area_weight(item: Item) -> float:
    if item.source == "arxiv":
        weights = [
            config.AREA_WEIGHTS.get(c, config.DEFAULT_MATH_WEIGHT if c.startswith("math.") else 0.9)
            for c in item.categories
        ]
        return max(weights, default=1.0)
    if item.source == "quanta":
        return max((config.QUANTA_TOPIC_WEIGHTS.get(c, config.QUANTA_OTHER_WEIGHT) for c in item.categories),
                   default=config.QUANTA_OTHER_WEIGHT)
    return 1.0


def score(item: Item) -> float:
    """Relevance (from the pre-filter) times area weight, plus hard signals."""
    s = (item.relevance or 0) * area_weight(item)
    points = item.signals.get("points") or 0
    if points:
        s += min(3.0, math.log10(points) * 1.2)       # 100 pts -> +2.4, 1000 -> +3
    upvotes = item.signals.get("upvotes") or 0
    if upvotes:
        s += min(2.0, math.log10(upvotes))            # Hugging Face: 100 upvotes -> +2
    if "quanta" in item.sources:
        s += 1.5                                      # a science newsroom picked it
    s += 1.5 * (len(set(item.sources)) - 1)           # seen in more than one place
    if "ai" in item.topics and item.math_related:
        s += config.AI_MATH_BONUS                     # AI doing math is the account's sweet spot
    item.score = round(s, 2)
    return item.score


def big_enough(item: Item) -> bool:
    """AI news must be big. Anything tagged Math keeps the math ranking as it was."""
    if "ai" in item.topics and "math" not in item.topics and not item.math_related:
        return (item.relevance or 0) >= config.AI_MIN_RELEVANCE
    return True


def finalists(items: list[Item]) -> list[Item]:
    """The best few per group, so math papers aren't crowded out by AI news or vice versa."""
    for it in items:
        score(it)
    picked: list[Item] = []
    for group, n in config.FINALISTS.items():
        pool = [i for i in items if i.group == group and i.relevance and big_enough(i)]
        picked += sorted(pool, key=lambda i: i.score, reverse=True)[:n]
    return sorted(picked, key=lambda i: i.score, reverse=True)


def choose_mix(ranked: list, n: int, min_each: int, topics_of=lambda s: s.item.topics) -> list:
    """The best n, but with at least `min_each` Math and `min_each` AI stories when the
    ranked list has them. A story tagged both counts for both. Keeps the ranked order."""
    chosen: list = []
    for topic in ("math", "ai"):
        have = sum(topic in topics_of(s) for s in chosen)
        for s in ranked:
            if have >= min_each or len(chosen) >= n:
                break
            if s not in chosen and topic in topics_of(s):
                chosen.append(s)
                have += 1
    for s in ranked:
        if len(chosen) >= n:
            break
        if s not in chosen:
            chosen.append(s)
    return sorted(chosen, key=ranked.index)


# --- Heuristic relevance, used only when the language model is unavailable ---------

_MATH_TERMS = re.compile(
    r"\b(?:conjecture|theorem|proof|prove[sd]?|counterexample|bound|optimal|sharp|resolv\w*|"
    r"prime|primes|sieve|ramsey|graph|inequalit\w*|operator|hilbert|banach|spectral|matri\w+|"
    r"eigenvalue|additive|zeta|modular|elliptic|set theory|forcing|decidab\w*|computab\w*|"
    r"formaliz\w*|lean)\b", re.I)
_AI_TERMS = re.compile(
    r"\b(?:reasoning|theorem prov\w*|formal\w*|lean|mathemat\w*|olympiad|imo|frontiermath|"
    r"benchmark|scaling|llm|language model|transformer|agent\w*|interpretab\w*|alignment|"
    r"openai|anthropic|deepmind|gemini|claude|gpt|model)\b", re.I)


_AI_RELEASE = re.compile(r"\b(?:introduc\w*|launch\w*|releas\w*|announc\w*|new model|frontier)\b", re.I)


def heuristic_topics(item: Item) -> list[str]:
    """Math/AI tags from keywords, for news items when the model is unavailable."""
    text = f"{item.title} {item.summary[:400]}"
    topics = []
    if re.search(r"\bmath\w*|theorem|conjecture|\bproof|prime", text, re.I):
        topics.append("math")
    if re.search(r"\bAI\b|\bLLM|language model|neural|machine learning|openai|anthropic|deepmind|"
                 r"gemini|claude|gpt|model", text, re.I):
        topics.append("ai")
    return topics


def heuristic_relevance(item: Item) -> float:
    """Keyword score, 1-9. Title words count fully, abstract words a little."""
    title, body = item.title, item.summary[:400]
    if item.group == "labs":   # a lab's own post: releases and announcements count most
        return 7.0 if _AI_RELEASE.search(title) else 4.0
    if item.group == "hf":
        return round(min(8.0, 4 + 2 * math.log10(max(item.signals.get("upvotes", 1), 1))), 2)
    math_hits = len(_MATH_TERMS.findall(title)) + 0.3 * len(_MATH_TERMS.findall(body))
    ai_hits = len(_AI_TERMS.findall(title)) + 0.3 * len(_AI_TERMS.findall(body))
    if item.group == "news" and not (math_hits or ai_hits):
        return 0
    base = 2 + 1.3 * math_hits + 0.9 * ai_hits
    if re.search(r"\bmath", f"{title} {body}", re.I) and ai_hits:
        base += 2  # "the math behind AI" / AI doing math is the account's sweet spot
    return round(min(9.0, base), 2)
