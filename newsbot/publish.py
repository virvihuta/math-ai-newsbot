"""Saving each run's results as JSON for the website in site/.

    data/days/2026-12-22.json   everything from one day (Rome time): digest runs and alerts
    data/index.json             the list of days, newest first, for the page to load
    data/status.json            the last crash of each workflow, cleared by its next good run

The workflows commit data/ and copy it next to site/ when they deploy GitHub Pages.
"""
from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

from . import config
from .models import VERIFICATION_LABELS, Story


SOURCE_NAMES = {"arxiv": "arXiv", "hn": "Hacker News", "quanta": "Quanta", "reddit": "r/math",
                "hf": "Hugging Face"}
# Rule flags serious enough to mark a story "unverified" on its card.
SERIOUS_FLAGS = ("famous open problem", "No primary source", "self-reported", "did not load",
                 "Linked to coverage", "math.GM")


def badges(s: Story) -> list[str]:
    it = s.item
    out = []
    if it.big or (it.signals.get("points") or 0) >= config.ALERT_HN_MIN_POINTS:
        out.append("big")
    if "ai" in it.topics and "math" not in it.topics and it.math_related:
        out.append("math related")
    if (s.hype_risk == "high" or s.verification in ("news_coverage_only", "community_discussion")
            or any(k.lower() in f.lower() for f in s.flags for k in SERIOUS_FLAGS)):
        out.append("unverified")
    return out


def story_json(s: Story) -> dict:
    it = s.item
    other = [it.url] if it.url != s.primary_url else []
    links = [{"label": "Found via", "url": u} for u in other]
    links += [{"label": label, "url": url} for label, url in it.links.items() if url not in (s.primary_url, it.url)]
    areas = list(dict.fromkeys(config.AREA_NAMES[c] for c in it.categories if c in config.AREA_NAMES))
    return {
        "id": it.id,
        "headline": s.headline or it.title,
        "topics": it.topics,
        "badges": badges(s),
        "title": it.title,
        "published": it.published.isoformat() if it.published else None,
        "one_liner": s.one_liner,
        "why_it_matters": s.why_it_matters,
        "primary": {"url": s.primary_url, "is_paper": s.primary_url in it.primary_candidates},
        "hook": s.hook,
        "crazy_part": s.crazy_part,
        "flags": s.flags,
        "verification": s.verification,
        "verification_label": VERIFICATION_LABELS.get(s.verification, s.verification),
        "hype_risk": s.hype_risk,
        "links": links,
        "sources": [it.signals.get("lab", "Lab") if x == "lab" else SOURCE_NAMES.get(x, x) for x in it.sources],
        "areas": areas,
        "authors": it.authors[:6],
        "score": round(it.score, 2),
        "written_by": s.written_by,
    }


class Store:
    def __init__(self, root: str = config.DATA_DIR):
        self.root = Path(root)

    # --- reading and writing ---------------------------------------------------
    def _read(self, path: Path, default):
        return json.loads(path.read_text()) if path.exists() else default

    def _write(self, path: Path, data) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")

    def day_path(self, day: date) -> Path:
        return self.root / "days" / f"{day.isoformat()}.json"

    def day(self, day: date) -> dict:
        return self._read(self.day_path(day), {"date": day.isoformat(), "digests": [], "alerts": []})

    # --- what the runs call --------------------------------------------------------
    def add_digest(self, now: datetime, stories: list[Story], meta: dict) -> None:
        d = self.day(now.date())
        d["digests"].append({"at": now.isoformat(timespec="seconds"), "meta": meta,
                             "stories": [story_json(s) for s in stories]})
        self._save_day(now, d)

    def add_alert(self, now: datetime, story: Story, meta: dict) -> None:
        d = self.day(now.date())
        d["alerts"].append({"at": now.isoformat(timespec="seconds"), "meta": meta, "story": story_json(story)})
        self._save_day(now, d)

    def _save_day(self, now: datetime, d: dict) -> None:
        self._write(self.day_path(now.date()), d)
        self.rebuild_index(now)

    def rebuild_index(self, now: datetime) -> None:
        days = []
        for path in sorted((self.root / "days").glob("*.json"), reverse=True):
            d = json.loads(path.read_text())
            latest = d["digests"][-1] if d["digests"] else None
            days.append({"date": d["date"],
                         "stories": len(latest["stories"]) if latest else 0,
                         "has_digest": latest is not None,
                         "alerts": len(d["alerts"])})
        self._write(self.root / "index.json", {"updated": now.isoformat(timespec="seconds"), "days": days})

    # --- crash reports shown on the page ---------------------------------------
    def set_problem(self, mode: str, now: datetime, message: str) -> None:
        status = self._read(self.root / "status.json", {"problems": {}})
        status["problems"][mode] = {"at": now.isoformat(timespec="seconds"), "message": message}
        self._write(self.root / "status.json", status)

    def clear_problem(self, mode: str) -> None:
        """Called after a good run. Writes only if there was a problem, so quiet runs commit nothing."""
        path = self.root / "status.json"
        status = self._read(path, {"problems": {}})
        if status["problems"].pop(mode, None) is not None:
            self._write(path, status)


def as_text(s: Story, n: int) -> str:
    """Readable rendering for --dry-run."""
    j = story_json(s)
    kind = "Primary" if j["primary"]["is_paper"] else "Coverage (no paper found)"
    lines = [f"\n── {n}. {j['title']}", f"   {j['one_liner']}",
             f"   Why it matters: {j['why_it_matters']}",
             f"   {kind}: {j['primary']['url']}",
             f"   Hook: {j['hook']}"]
    if j["crazy_part"]:
        lines.append(f"   Here's the crazy part. {j['crazy_part']}")
    lines.append(f"   {j['verification_label']} · hype risk {j['hype_risk']}")
    lines += [f"   ⚠️ {f}" for f in j["flags"]] or ["   No automatic red flags"]
    lines += [f"   {link['label']}: {link['url']}" for link in j["links"]]
    lines.append(f"   ({' + '.join(j['sources'])} · score {j['score']} · written by {j['written_by']})")
    return "\n".join(lines)
