"""Entry point.

    python -m newsbot digest            # the 07:00 digest (skips itself if too early or already sent)
    python -m newsbot alert             # breaking-news check (runs every 30 minutes)

Results go to data/ as JSON (see publish.py); the workflows commit them and redeploy the
website. Options: --dry-run prints the stories and saves nothing; --no-llm uses the free
rules-only version; --force ignores the time-of-day and once-a-day checks.
"""
from __future__ import annotations

import argparse
import logging
import sys
import traceback
from datetime import datetime
from zoneinfo import ZoneInfo

from . import config, enrich, flags, llm, publish, rank, sources
from .net import link_works
from .models import Item, Story
from .state import State

log = logging.getLogger("newsbot")


class Run:
    def __init__(self, dry_run: bool, no_llm: bool):
        self.dry_run = dry_run
        self.use_llm = not no_llm and llm.available()
        self.llm_problem = "" if self.use_llm else ("turned off (--no-llm)" if no_llm else "no API key")
        self.counts: dict[str, int] = {}
        self.down: list[str] = []

    def fetch(self, name: str, fn, quiet: bool = False) -> list[Item]:
        try:
            items = fn()
            self.counts[name] = len(items)
            return items
        except Exception as exc:  # noqa: BLE001 - one broken source must not stop the digest
            log.warning("%s failed: %s", name, exc)
            if not quiet:
                self.down.append(name)
            return []

    def score_relevance(self, items: list[Item], groups: dict[str, int]) -> None:
        """Pre-filter with Haiku per group; fall back to keyword rules if the model fails."""
        for group, keep in groups.items():
            pool = [i for i in items if i.group == group]
            if self.use_llm:
                try:
                    llm.prefilter(pool, group, keep)
                    continue
                except llm.LLMUnavailable as exc:
                    log.warning("pre-filter fell back to rules: %s", exc)
                    self.use_llm, self.llm_problem = False, str(exc)
            for it in pool:
                it.relevance = rank.heuristic_relevance(it) or None
                if not it.topics:
                    it.add_topics(rank.heuristic_topics(it))
            ranked = sorted((i for i in pool if i.relevance), key=lambda i: i.relevance, reverse=True)
            for it in ranked[keep:]:
                it.relevance = None

    def write(self, items: list[Item], n: int) -> list[Story]:
        for it in items:
            it.flags = flags.rule_flags(it)
        stories = None
        if self.use_llm:
            try:
                stories = llm.write(items, n)
            except llm.LLMUnavailable as exc:
                log.warning("writer fell back to rules: %s", exc)
                self.use_llm, self.llm_problem = False, str(exc)
        if stories is None:
            stories = llm.write_without_model(items, n)
        for s in stories:
            if not link_works(s.primary_url):
                s.flags.insert(0, "The primary link did not load when checked")
        return stories

    def meta(self) -> dict:
        """What the page shows under each digest or alert."""
        return {
            "scanned": self.counts,
            "unavailable": self.down,
            "model_problem": self.llm_problem,
            "cost_usd": round(llm.spent_usd, 4),
        }

    def footer(self) -> str:
        scanned = " · ".join(f"{k} {v}" for k, v in self.counts.items())
        parts = [f"Scanned {sum(self.counts.values()):,} items ({scanned})."]
        if self.down:
            parts.append(f"Unavailable today: {', '.join(self.down)}.")
        if self.llm_problem:
            parts.append(f"No model used ({self.llm_problem}): rules-only version, hooks are placeholders.")
        elif llm.spent_usd:
            parts.append(f"Model cost ~${llm.spent_usd:.3f}.")
        return " ".join(parts)


def run_digest(args, now: datetime, state: State, store: publish.Store) -> None:
    today = now.date()
    if not args.force:
        if now.hour < config.DIGEST_EARLIEST_HOUR:
            log.info("too early for the digest (%s), skipping", now.strftime("%H:%M"))
            return
        if state.digest_sent_on(today):
            log.info("digest already sent today, skipping")
            return
    run = Run(args.dry_run, args.no_llm)
    items = (
        run.fetch("arXiv", sources.fetch_arxiv)
        + run.fetch("Quanta", sources.fetch_quanta)
        + run.fetch("Hacker News", lambda: sources.fetch_hn(config.HN_DIGEST_WINDOW_HOURS, config.HN_DIGEST_MIN_POINTS))
        + run.fetch("r/math", sources.fetch_reddit, quiet=True)
        + run.fetch("Hugging Face", sources.fetch_hf)
        + [it for lab in config.LABS
           for it in run.fetch(lab, lambda lab=lab: sources.fetch_lab(lab, config.LAB_WINDOW_HOURS, state.pages))]
    )
    if {"arXiv", "Quanta", "Hacker News"} <= set(run.down):
        raise RuntimeError(f"every source failed: {', '.join(run.down)}")

    items = [i for i in items if not state.already_sent([i.id])]
    for it in items:
        if it.source == "quanta":
            enrich.enrich(it)     # few items; finds the paper behind the article
    items = rank.merge(items)
    items = [i for i in items if not state.already_sent(i.all_ids)]

    run.score_relevance(items, config.PREFILTER_KEEP)
    finalists = rank.finalists(items)
    for it in finalists:
        if it.source == "hn":
            enrich.enrich(it)
    items = rank.merge(items)     # an HN link may turn out to be about today's arXiv paper
    finalists = rank.finalists(items)
    log.info("%d finalists:", len(finalists))
    for it in finalists:
        log.info("  %5.2f  %-6s %s", it.score, "+".join(it.sources), it.title[:90])

    ranked = run.write(finalists, config.WRITER_PICKS) if finalists else []
    stories = rank.choose_mix(ranked, config.DIGEST_STORIES, config.DIGEST_MIN_PER_TOPIC)
    log.info("digest: %d stories. %s", len(stories), run.footer())
    if args.dry_run:
        print(f"Math & AI digest · {now.strftime('%a %d %b')}\n{run.footer()}")
        print("\n".join(publish.as_text(s, n) for n, s in enumerate(stories, 1)) or "Quiet day.", flush=True)
        return
    store.add_digest(now, stories, run.meta())
    state.record("digest", today, [i for s in stories for i in s.item.all_ids])
    state.save(today)


def is_big(it: Item) -> bool:
    if it.source in ("quanta", "lab"):
        return True  # screened by the model below, with a higher bar
    pts, vel, age = (it.signals.get(k, 0) for k in ("points", "velocity", "age_hours"))
    return pts >= config.ALERT_HN_MIN_POINTS or (vel >= config.ALERT_HN_MIN_VELOCITY and age >= 0.5)


def alert_worthy(it: Item) -> bool:
    """Same bar as before for math and HN; AI lab posts must also be marked big by the model."""
    if not rank.big_enough(it):
        return False
    if it.source == "quanta":
        return (it.relevance or 0) >= config.ALERT_QUANTA_MIN_RELEVANCE
    if it.source == "lab":
        return (it.relevance or 0) >= config.ALERT_MIN_RELEVANCE and it.big
    return (it.relevance or 0) >= config.ALERT_MIN_RELEVANCE


def run_alert(args, now: datetime, state: State, store: publish.Store) -> None:
    today = now.date()
    start, end = config.QUIET_HOURS
    if not args.force:
        if now.hour >= start or now.hour < end:
            log.info("quiet hours, skipping")
            return
        if state.alerts_on(today) >= config.MAX_ALERTS_PER_DAY:
            log.info("daily alert limit reached, skipping")
            return
    run = Run(args.dry_run, args.no_llm)
    items = (
        run.fetch("Hacker News", lambda: sources.fetch_hn(12, 100))
        + run.fetch("Quanta", lambda: sources.fetch_quanta(window_days=0.5))
        + [it for lab, cfg in config.LABS.items() if cfg.get("alerts", True)
           for it in run.fetch(lab, lambda lab=lab: sources.fetch_lab(lab, config.ALERT_LAB_WINDOW_HOURS, state.pages))]
    )
    items = [i for i in items if is_big(i) and not state.already_sent([i.id])]
    if not items:
        log.info("nothing big right now")
        return
    for it in items:
        if it.source != "lab":   # lab posts are their own primary source
            enrich.enrich(it)
    items = [i for i in rank.merge(items) if not state.already_sent(i.all_ids)]
    run.score_relevance(items, {"news": len(items), "labs": len(items)})
    big = [i for i in items if alert_worthy(i)]
    if not big:
        log.info("%d big stories, none relevant enough to alert", len(items))
        return
    best = max(big, key=rank.score)
    story = run.write([best], 1)[0]
    log.info("alert: %s. %s", best.title, run.footer())
    if args.dry_run:
        print(f"Breaking · {now.strftime('%H:%M')}\n{run.footer()}{publish.as_text(story, 1)}", flush=True)
        return
    store.add_alert(now, story, run.meta())
    state.record("alert", today, best.all_ids)
    state.save(today)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="newsbot")
    p.add_argument("mode", choices=["digest", "alert"])
    p.add_argument("--dry-run", action="store_true", help="print the stories; save nothing")
    p.add_argument("--no-llm", action="store_true", help="free rules-only version")
    p.add_argument("--force", action="store_true", help="ignore time-of-day and once-a-day checks")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    now = datetime.now(ZoneInfo(config.TIMEZONE))
    state, store = State(), publish.Store()
    try:
        (run_digest if args.mode == "digest" else run_alert)(args, now, state, store)
        if not args.dry_run:
            if state.pages_changed:   # a new lab page appeared: remember when, even if nothing was sent
                state.save(now.date())
            store.clear_problem(args.mode)
        return 0
    except Exception as exc:  # noqa: BLE001 - show every crash on the page, then fail the run
        traceback.print_exc()
        if not args.dry_run:
            # The site is public: the exception type and a short message only, never the environment.
            store.set_problem(args.mode, now, f"{type(exc).__name__}: {str(exc)[:200]}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
