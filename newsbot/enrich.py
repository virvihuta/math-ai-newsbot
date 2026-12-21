"""Find the primary source behind a story (the paper or official post, not the coverage)."""
from __future__ import annotations

import logging
import re
from urllib.parse import urlparse

from . import net
from .models import Item, arxiv_ids_in

log = logging.getLogger(__name__)

# A link to one of these already *is* a primary source.
PRIMARY_DOMAINS = (
    "arxiv.org", "openreview.net", "github.com", "doi.org", "nature.com", "science.org",
    "pnas.org", "annals.math.princeton.edu", "projecteuclid.org", "link.springer.com",
    "sciencedirect.com", "ams.org", "journals.aps.org", "proceedings.mlr.press",
    "neurips.cc", "aclanthology.org", "jmlr.org", "cambridge.org", "wiley.com",
    # labs and researchers' own pages
    "openai.com", "anthropic.com", "deepmind.google", "deepmind.com", "research.google",
    "blog.google", "ai.meta.com", "mistral.ai", "huggingface.co", "x.ai",
    "terrytao.wordpress.com", "mathstodon.xyz",
)

_END = r"[^\s\"'<>)\]]+"
PAPER_LINK_RE = re.compile(
    r"https?://(?:www\.)?(?:"
    r"arxiv\.org/(?:abs|pdf)/\d{4}\.\d{4,5}(?:v\d+)?"
    rf"|doi\.org/10\.{_END}"
    r"|nature\.com/articles/[A-Za-z0-9.\-]+"
    r"|science\.org/doi/(?:abs/|full/)?10\.[0-9.]+/[A-Za-z0-9.\-]+"
    r"|pnas\.org/doi/(?:abs/|full/)?10\.[0-9.]+/[A-Za-z0-9.\-]+"
    r"|openreview\.net/forum\?id=[A-Za-z0-9_\-]+"
    r")",
    re.I,
)
MAX_PAGE_BYTES = 3_000_000


def is_primary_domain(url: str) -> bool:
    host = urlparse(url).netloc.lower().removeprefix("www.")
    return any(host == d or host.endswith("." + d) for d in PRIMARY_DOMAINS)


def paper_links_in(html_text: str, limit: int = 4) -> list[str]:
    found: dict[str, None] = {}
    for m in PAPER_LINK_RE.finditer(html_text or ""):
        url = m.group(0).rstrip(".,;")
        ids = arxiv_ids_in(url)
        if ids:  # normalise every arXiv form to the abstract page
            url = f"https://arxiv.org/abs/{ids[0]}"
        found.setdefault(url, None)
        if len(found) >= limit:
            break
    return list(found)


def enrich(item: Item) -> None:
    """Fill item.primary_candidates. Never raises: a failed lookup just leaves it empty."""
    if item.source == "arxiv":
        return
    if item.source == "hn" and is_primary_domain(item.url):
        item.add_primary(item.url)
        if not arxiv_ids_in(item.url):
            return  # a lab post or repo: the page itself is the source
    if item.url.startswith("https://news.ycombinator.com/"):
        return  # Ask HN / text post: nothing to follow
    try:
        resp = net.get(item.url, stream=True)
        if "html" not in resp.headers.get("Content-Type", "html"):
            resp.close()
            return
        body = resp.raw.read(MAX_PAGE_BYTES, decode_content=True).decode(resp.encoding or "utf-8", "replace")
    except Exception as exc:  # noqa: BLE001 - any failure just means "no primary found"
        log.info("could not open %s: %s", item.url, exc)
        return
    for url in paper_links_in(body):
        item.add_primary(url)
    for aid in arxiv_ids_in(" ".join(item.primary_candidates)):
        if aid not in item.arxiv_ids:
            item.arxiv_ids.append(aid)
