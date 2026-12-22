"""Rule-based red flags. These run on every story, with or without the language model."""
from __future__ import annotations

import re

from .models import Item

FAMOUS_PROBLEMS = re.compile(
    r"riemann hypothesis|twin prime|goldbach|collatz|3x\s*\+\s*1|p\s*(?:vs\.?|versus|=|≠|!=)\s*np"
    r"|navier[- –]stokes|yang[- –]mills|hodge conjecture|birch|swinnerton|abc conjecture"
    r"|poincar[eé] conjecture|millennium prize|hadwiger[- –]nelson|jacobian conjecture"
    r"|invariant subspace problem|lonely runner|union[- ]closed|sunflower conjecture"
    r"|erd[oő]s|legendre'?s conjecture|perfect cuboid|odd perfect number",
    re.I,
)
CLAIM_WORDS = re.compile(r"\b(?:we prove|proof of|a proof|resolv(?:e|es|ing)|solv(?:e|es|ed|ing)|settl(?:e|es|ed)|disprove)\b", re.I)
HYPE_WORDS = re.compile(r"\b(?:breakthrough|revolutionar\w*|game[- ]chang\w*|shatter\w*|stunning|mind[- ]blowing|agi|superintelligen\w*|solves math)\b", re.I)
BENCHMARK_WORDS = re.compile(r"\b(?:state[- ]of[- ]the[- ]art|sota|outperform\w*|surpass\w*|beats?|new record)\b", re.I)
COMPANY_DOMAINS = ("openai.com", "anthropic.com", "deepmind.google", "deepmind.com", "blog.google",
                   "research.google", "ai.meta.com", "mistral.ai", "x.ai")


def rule_flags(item: Item) -> list[str]:
    flags: list[str] = []
    text = f"{item.title} {item.summary}"
    primary = item.primary_candidates
    has_arxiv_primary = any("arxiv.org/abs/" in u for u in primary)

    if item.source == "arxiv" or (has_arxiv_primary and len(primary) == 1):
        flags.append("Preprint: not peer reviewed yet")
    if "math.GM" in item.categories:
        flags.append("Cross-listed in math.GM, where unvetted claims often land")
    if FAMOUS_PROBLEMS.search(text) and CLAIM_WORDS.search(text):
        who = " by a single author" if len(item.authors) == 1 else ""
        flags.append(f"Claims progress on a famous open problem{who}: wait for expert reaction")
    if HYPE_WORDS.search(item.title):
        flags.append("Hype wording in the headline")
    if BENCHMARK_WORDS.search(text) and (
        "ai" in item.topics or "cs.AI" in item.categories or "cs.LG" in item.categories
        or any(d in u for u in primary for d in COMPANY_DOMAINS)
    ):
        flags.append("Benchmark numbers are self-reported by the authors")
    if item.source in ("hn", "reddit", "quanta") and not primary:
        flags.append("No primary source found: the link is coverage, not the paper")
    if len(set(item.sources)) == 1 and item.source in ("hn", "reddit"):
        flags.append("Only one source so far")
    return flags


# Model concerns that say the same thing as a rule flag, in other words.
_TOPICS = {
    "preprint": re.compile(r"preprint|peer[- ]?review|not (?:yet )?(?:been )?(?:refereed|reviewed|published)"),
    "primary": re.compile(r"no primary|primary source|coverage,? not the paper|links? to coverage"),
    "benchmark": re.compile(r"self[- ]reported|benchmark"),
    "one_source": re.compile(r"only one (?:source|outlet)|single (?:source|outlet)"),
    "hype": re.compile(r"hype|sensational"),
}
_WORD = re.compile(r"[a-z0-9]+")
_STOP = {"the", "a", "an", "of", "and", "or", "is", "are", "be", "to", "in", "on", "for", "not", "yet", "it", "this", "that", "by", "so", "far", "check"}


def is_repeat(new: str, existing: list[str]) -> bool:
    """True when a model concern only restates a flag the story already has."""
    low = new.lower()
    for pattern in _TOPICS.values():
        if pattern.search(low) and any(pattern.search(f.lower()) for f in existing):
            return True
    words = set(_WORD.findall(low)) - _STOP
    for f in existing:
        other = set(_WORD.findall(f.lower())) - _STOP
        if words and len(words & other) / len(words) >= 0.6:
            return True
    return False
