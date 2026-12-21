"""Formatting stories as Discord embeds and posting them to a webhook."""
from __future__ import annotations

import logging
import os
import time

import requests

from .models import VERIFICATION_LABELS, Story

log = logging.getLogger(__name__)

COLORS = {"low": 0x2ECC71, "medium": 0xF1C40F, "high": 0xE74C3C}
RISK_LABELS = {"low": "low", "medium": "medium: double-check", "high": "HIGH: verify before posting"}


def _cut(text: str, limit: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def story_embed(n: int, s: Story) -> dict:
    it = s.item
    hook = f"🎣 {s.hook}"
    if s.crazy_part:
        hook += f"\n**Here's the crazy part.** {s.crazy_part}"
    is_primary = s.primary_url in it.primary_candidates
    links = [f"**Primary:** {s.primary_url}" if is_primary else f"**Coverage (no paper found):** {s.primary_url}"]
    if it.url != s.primary_url:
        links.append(f"Found via: {it.url}")
    links += [f"{label}: {url}" for label, url in it.links.items() if url not in (s.primary_url, it.url)]
    checks = "\n".join(f"⚠️ {f}" for f in s.flags) or "No automatic red flags (still read the source)"
    meta = [VERIFICATION_LABELS.get(s.verification, s.verification), f"hype risk {RISK_LABELS[s.hype_risk]}"]
    return {
        "title": _cut(f"{n}. {it.title}", 256),
        "url": s.primary_url,
        "description": _cut(s.one_liner, 1000),
        "color": COLORS.get(s.hype_risk, 0x95A5A6),
        "fields": [
            {"name": "Why it matters", "value": _cut(s.why_it_matters, 1024)},
            {"name": "Reel hook", "value": _cut(hook, 1024)},
            {"name": "Check before posting", "value": _cut(" · ".join(meta) + "\n" + checks, 1024)},
            {"name": "Links", "value": _cut("\n".join(links), 1024)},
        ],
        "footer": {"text": _cut(f"{' + '.join(it.sources)} · score {it.score} · written by {s.written_by}", 2048)},
    }


def as_text(content: str, embeds: list[dict]) -> str:
    """Readable rendering for --dry-run."""
    out = [content]
    for e in embeds:
        out.append(f"\n── {e['title']}\n   {e['description']}")
        for f in e.get("fields", []):
            body = f["value"].replace("\n", "\n      ")
            out.append(f"   {f['name']}:\n      {body}")
        if "footer" in e:
            out.append(f"   ({e['footer']['text']})")
    return "\n".join(out)


def post(content: str, embeds: list[dict] | None = None, dry_run: bool = False) -> None:
    """Send one message. A story per message keeps each one under Discord's 6,000-char cap."""
    if dry_run:
        print(as_text(content, embeds or []), flush=True)
        return
    url = os.environ.get("DISCORD_WEBHOOK_URL")
    if not url:
        raise RuntimeError("DISCORD_WEBHOOK_URL is not set")
    payload = {"content": _cut(content, 2000), "embeds": embeds or [], "allowed_mentions": {"parse": []}}
    for attempt in range(4):
        r = requests.post(url, params={"wait": "true"}, json=payload, timeout=20)
        if r.status_code == 429:
            time.sleep(float(r.json().get("retry_after", 2)) + 0.5)
            continue
        if r.status_code >= 400:
            raise RuntimeError(f"Discord rejected the message: {r.status_code} {r.text[:300]}")
        time.sleep(0.6)  # stay well under the webhook rate limit
        return
    raise RuntimeError("Discord kept rate-limiting the webhook")
