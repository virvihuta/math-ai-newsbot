"""The two model calls: a cheap pre-filter over titles, and the writer for the final stories.

Both return structured JSON (enforced by the API's json_schema output format). The model
refers to stories and links by number only, so it can never invent a URL.
"""
from __future__ import annotations

import json
import logging
import os
import re

import anthropic

from . import config, prompts
from . import flags as rules
from .models import VERIFICATION_LABELS, Item, Story

log = logging.getLogger(__name__)

# USD per million tokens (Anthropic price list, Nov 2026), for the cost line in the logs.
PRICES = {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-5": (2.00, 10.00)}
spent_usd = 0.0


class LLMUnavailable(Exception):
    """No key, API error, refusal or unusable output. Callers fall back to the rules."""


_client: anthropic.Anthropic | None = None


def available() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def _get_client() -> anthropic.Anthropic:
    global _client
    if not available():
        raise LLMUnavailable("ANTHROPIC_API_KEY is not set")
    if _client is None:
        _client = anthropic.Anthropic(max_retries=3)
    return _client


def _json_call(model: str, system: str, user: str, schema: dict, effort: str,
               max_tokens: int, with_fallbacks: bool = False) -> dict:
    global spent_usd
    kwargs = dict(
        model=model,
        max_tokens=max_tokens,
        system=system,
        messages=[{"role": "user", "content": user}],
        output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}},
    )
    client = _get_client()
    try:
        if with_fallbacks:
            # If the model declines (safety classifier false positive), the API retries
            # the same request on a fallback model inside the same call.
            resp = client.beta.messages.create(
                **kwargs, betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            )
        else:
            resp = client.messages.create(**kwargs)
    except anthropic.APIError as exc:
        raise LLMUnavailable(f"{model}: {type(exc).__name__}: {exc}") from exc

    inp, out = PRICES.get(model, (0, 0))
    cost = (resp.usage.input_tokens * inp + resp.usage.output_tokens * out) / 1e6
    spent_usd += cost
    log.info("%s: %d in / %d out tokens, ~$%.4f (%s)", resp.model, resp.usage.input_tokens,
             resp.usage.output_tokens, cost, resp._request_id)

    if resp.stop_reason == "refusal":
        raise LLMUnavailable(f"{model} declined the request")
    if resp.stop_reason == "max_tokens":
        raise LLMUnavailable(f"{model} ran out of output tokens")
    text = next((b.text for b in resp.content if b.type == "text"), "")
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        raise LLMUnavailable(f"{model} returned invalid JSON") from exc


# --- Pre-filter --------------------------------------------------------------

PREFILTER_SCHEMA = {
    "type": "object",
    "properties": {
        "picks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "ref": {"type": "integer"},
                    "score": {"type": "integer"},
                    "topics": {"type": "array", "items": {"type": "string", "enum": ["math", "ai"]}},
                    "big": {"type": "boolean"},
                    "math_related": {"type": "boolean"},
                    "why": {"type": "string"},
                },
                "required": ["ref", "score", "topics", "big", "math_related", "why"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["picks"],
    "additionalProperties": False,
}


def _prefilter_line(ref: int, it: Item) -> str:
    if it.source == "arxiv":
        return f"{ref}. {it.title} [{', '.join(it.categories[:3])}]"
    bits = [it.signals.get("lab") or it.source]
    if it.signals.get("points"):
        bits.append(f"{it.signals['points']} pts")
    if it.signals.get("upvotes"):
        bits.append(f"{it.signals['upvotes']} upvotes")
    if it.signals.get("domain"):
        bits.append(it.signals["domain"])
    if it.categories:
        bits.append("/".join(it.categories[:2]))
    snippet = f" | {it.summary[:160]}" if it.summary else ""
    return f"{ref}. [{', '.join(bits)}] {it.title}{snippet}"


def prefilter(items: list[Item], group: str, keep: int) -> None:
    """Set .relevance on the best `keep` items of one group (others stay None)."""
    if not items:
        return
    lines = "\n".join(_prefilter_line(i, it) for i, it in enumerate(items, 1))
    labels = {"arxiv_math": "new arXiv math papers", "arxiv_ai": "new arXiv AI/ML papers",
              "news": "news links (Hacker News, Quanta Magazine, r/math)",
              "labs": "new posts on AI lab blogs (Anthropic, OpenAI, Google DeepMind, Meta AI, Mistral)",
              "hf": "AI papers trending on Hugging Face Daily Papers"}
    user = f"Candidates: {labels.get(group, group)}. Return at most {keep} picks.\n\n{lines}"
    data = _json_call(config.PREFILTER_MODEL, prompts.PREFILTER_SYSTEM, user,
                      PREFILTER_SCHEMA, effort="low", max_tokens=8000)
    for pick in data["picks"][:keep]:
        ref = pick.get("ref")
        if isinstance(ref, int) and 1 <= ref <= len(items):
            it = items[ref - 1]
            it.relevance = float(max(1, min(10, pick.get("score", 0))))
            it.relevance_why = str(pick.get("why", ""))[:120]
            it.big = bool(pick.get("big"))
            it.math_related = bool(pick.get("math_related"))
            if not it.topics:   # news links have no tag from their source; arXiv, labs etc. keep theirs
                it.add_topics(pick.get("topics") or [])


# --- Writer ------------------------------------------------------------------

WRITER_SCHEMA = {
    "type": "object",
    "properties": {
        "stories": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "ref": {"type": "integer"},
                    "primary_link": {"type": "integer"},
                    "headline": {"type": "string"},
                    "one_liner": {"type": "string"},
                    "why_it_matters": {"type": "string"},
                    "hook": {"type": "string"},
                    "crazy_part": {"type": "string"},
                    "verification": {"type": "string", "enum": list(VERIFICATION_LABELS)},
                    "hype_risk": {"type": "string", "enum": ["low", "medium", "high"]},
                    "concerns": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["ref", "primary_link", "headline", "one_liner", "why_it_matters", "hook",
                             "crazy_part", "verification", "hype_risk", "concerns"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["stories"],
    "additionalProperties": False,
}


def _authors(it: Item) -> str:
    if not it.authors:
        return "unknown"
    extra = f" (+{len(it.authors) - 5} more)" if len(it.authors) > 5 else ""
    return ", ".join(it.authors[:5]) + extra


def _signals(it: Item) -> str:
    s = it.signals
    parts = []
    if s.get("points"):
        parts.append(f"Hacker News: {s['points']} points, {s.get('comments', 0)} comments, "
                     f"{s.get('age_hours')}h old")
    if s.get("upvotes"):
        parts.append(f"Hugging Face Daily Papers: {s['upvotes']} upvotes")
    if s.get("lab"):
        parts.append(f"official post on the {s['lab']} blog")
    if "quanta" in it.sources:
        parts.append("covered by Quanta Magazine")
    return "; ".join(parts) or "none"


def tags_line(it: Item) -> str:
    tags = " + ".join(t.capitalize() if t == "math" else "AI" for t in it.topics) or "untagged"
    extra = [w for w, on in (("big news", it.big), ("AI with a math angle", it.math_related)) if on]
    return tags + (f" ({', '.join(extra)})" if extra else "")


def candidates_block(items: list[Item]) -> str:
    out = []
    for ref, it in enumerate(items, 1):
        links = "\n".join(
            f"  [{n}] {u}{'' if u in it.primary_candidates else '  (coverage, not primary)'}"
            for n, u in enumerate(it.allowed_links(), 1)
        )
        out.append(
            f'<candidate ref="{ref}">\n'
            f"title: {it.title}\n"
            f"tags: {tags_line(it)}\n"
            f"found in: {', '.join(it.sources)}\n"
            f"authors: {_authors(it)}\n"
            f"categories: {', '.join(it.categories) or '-'}\n"
            f"signals: {_signals(it)}\n"
            f"automatic flags: {'; '.join(it.flags) or 'none'}\n"
            f"text: {it.summary[:1500] or '(no text, title only)'}\n"
            f"allowed links:\n{links}\n"
            f"</candidate>"
        )
    return "\n\n".join(out)


def _short(text: str, max_words: int = 10) -> str:
    words = text.split()
    return " ".join(words[:max_words]) + ("…" if len(words) > max_words else "")


def write(items: list[Item], n: int) -> list[Story]:
    """Up to n stories, best first. The digest asks for a few more than it shows and
    picks the final 5 with the Math/AI mix (rank.choose_mix)."""
    user = prompts.writer_request(n, candidates_block(items))
    data = _json_call(config.WRITER_MODEL, prompts.WRITER_SYSTEM, user, WRITER_SCHEMA,
                      effort="medium", max_tokens=16000, with_fallbacks=True)
    stories, used = [], set()
    for s in data["stories"]:
        ref = s.get("ref")
        if not isinstance(ref, int) or not 1 <= ref <= len(items) or ref in used:
            log.warning("writer returned unknown or repeated ref %r, skipped", ref)
            continue
        used.add(ref)
        it = items[ref - 1]
        allowed = it.allowed_links()
        k = s.get("primary_link")
        url = allowed[k - 1] if isinstance(k, int) and 1 <= k <= len(allowed) else allowed[0]
        flags = list(it.flags)
        if it.primary_candidates and url not in it.primary_candidates:
            flags.append("Linked to coverage, not the paper: check the article for the source")
        new = [c for c in s.get("concerns", []) if c and c.strip() and not rules.is_repeat(c, flags)]
        flags.extend(new[:3])
        stories.append(Story(
            item=it, primary_url=url, one_liner=s["one_liner"], why_it_matters=s["why_it_matters"],
            hook=s["hook"], crazy_part=s["crazy_part"], verification=s["verification"],
            hype_risk=s["hype_risk"], flags=flags, written_by=config.WRITER_MODEL,
            headline=_short(s.get("headline", "").strip(), 16) or _short(it.title),
        ))
        if len(stories) == n:
            break
    if not stories:
        raise LLMUnavailable("writer returned no usable stories")
    return stories


# --- No-model fallback -------------------------------------------------------

def _first_sentence(text: str, max_words: int = 30) -> str:
    sentence = re.split(r"(?<=[.!?])\s+", text.strip(), maxsplit=1)[0]
    words = sentence.split()
    return " ".join(words[:max_words]) + ("..." if len(words) > max_words else "")


def _round_robin(items: list[Item]) -> list[Item]:
    """Alternate between groups (best first) so the free version isn't all one kind."""
    queues: dict[str, list[Item]] = {}
    for it in items:
        queues.setdefault(it.group, []).append(it)
    order = sorted(queues.values(), key=lambda q: q[0].score, reverse=True)
    out = []
    while any(order):
        for q in order:
            if q:
                out.append(q.pop(0))
    return out


def _why_without_model(it: Item) -> str:
    signals = _signals(it)
    if signals != "none":
        return signals[0].upper() + signals[1:] + "."
    area = next((config.AREA_NAMES[c] for c in it.categories if c in config.AREA_NAMES), None)
    n = len(it.authors)
    who = f"{n} author{'s' if n != 1 else ''}" if n else "unknown authors"
    kind = area or ("AI" if it.topics == ["ai"] else "math")
    return f"New {kind} preprint, {who}. No outside coverage yet."


def write_without_model(items: list[Item], n: int) -> list[Story]:
    """The free version: everything comes straight from the source text and the rules."""
    stories = []
    for it in _round_robin(items)[:n]:
        area = next((config.AREA_NAMES[c] for c in it.categories if c in config.AREA_NAMES), None)
        if it.source in ("arxiv", "hf"):
            verification = "preprint"
        elif it.source == "lab":
            verification = "company_claim"
        elif "quanta" in it.sources:
            verification = "news_coverage_only"
        else:
            verification = "community_discussion"
        stories.append(Story(
            item=it,
            primary_url=it.allowed_links()[0],
            one_liner=_first_sentence(it.summary) if it.summary else it.title,
            why_it_matters=_why_without_model(it),
            hook=f"Is this the biggest {area} result this week?" if area else f"Did you see this? {it.title}",
            headline=_short(it.title),
            crazy_part="",
            verification=verification,
            hype_risk="high" if len(it.flags) >= 3 else "medium" if len(it.flags) == 2 else "low",
            flags=list(it.flags),
            written_by="rules",
        ))
    return stories
