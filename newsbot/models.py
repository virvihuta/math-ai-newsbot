from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

ARXIV_ID_RE = re.compile(r"arxiv\.org/(?:abs|pdf|html)/(\d{4}\.\d{4,5})(?:v\d+)?", re.I)


def arxiv_ids_in(text: str) -> list[str]:
    """All arXiv ids linked in a piece of text/HTML, in order, without duplicates."""
    seen: dict[str, None] = {}
    for m in ARXIV_ID_RE.finditer(text or ""):
        seen.setdefault(m.group(1), None)
    return list(seen)


@dataclass
class Item:
    id: str                      # "arxiv:2612.29452", "hn:50990681", "quanta:<slug>", ...
    source: str                  # arxiv | hn | quanta | reddit
    title: str
    url: str                     # where we found it
    summary: str = ""
    authors: list[str] = field(default_factory=list)
    categories: list[str] = field(default_factory=list)
    published: datetime | None = None
    group: str = "news"          # arxiv_math | arxiv_ai | news | labs | hf  (for pre-filtering)
    # Links that can count as the primary source (paper, official post). The
    # writer model may only choose from these; it never writes URLs itself.
    primary_candidates: list[str] = field(default_factory=list)
    arxiv_ids: list[str] = field(default_factory=list)
    signals: dict = field(default_factory=dict)   # points, comments, age_hours, velocity...
    # Every source this story was seen in (grows when stories are merged), and
    # display links such as {"HN discussion": url, "Quanta article": url}.
    sources: list[str] = field(default_factory=list)
    links: dict[str, str] = field(default_factory=dict)
    merged_ids: list[str] = field(default_factory=list)
    relevance: float | None = None   # pre-filter score, 1-10
    relevance_why: str = ""
    score: float = 0.0
    flags: list[str] = field(default_factory=list)
    topics: list[str] = field(default_factory=list)  # "math", "ai" or both; set by source or model
    big: bool = False            # the pre-filter thinks this is top-tier news
    math_related: bool = False   # an AI story with a math angle (proofs, Lean, math benchmarks)

    def __post_init__(self) -> None:
        if self.source not in self.sources:
            self.sources.insert(0, self.source)

    @property
    def all_ids(self) -> list[str]:
        return [self.id, *self.merged_ids]

    def allowed_links(self) -> list[str]:
        """Links a story may point to: primary candidates first, then the page we found."""
        return self.primary_candidates + ([self.url] if self.url not in self.primary_candidates else [])

    def add_primary(self, url: str) -> None:
        if url and url not in self.primary_candidates:
            self.primary_candidates.append(url)

    def add_topics(self, topics) -> None:
        for t in ("math", "ai"):
            if t in topics and t not in self.topics:
                self.topics.append(t)
        self.topics.sort(key=("math", "ai").index)

    def add_flag(self, text: str) -> None:
        if text not in self.flags:
            self.flags.append(text)


VERIFICATION_LABELS = {
    "peer_reviewed": "Published / peer reviewed",
    "preprint": "Preprint (not peer reviewed)",
    "company_claim": "Company or lab claim",
    "news_coverage_only": "News coverage only",
    "community_discussion": "Community discussion",
}


@dataclass
class Story:
    item: Item
    primary_url: str
    one_liner: str
    why_it_matters: str
    hook: str
    crazy_part: str
    verification: str        # a key of VERIFICATION_LABELS
    hype_risk: str           # low | medium | high
    flags: list[str]
    written_by: str          # the model id, or "rules" when no model was used
    headline: str = ""       # about 10 plain words saying what the thing is
