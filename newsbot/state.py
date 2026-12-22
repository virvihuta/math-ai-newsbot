"""What has already been sent. Stored as a small JSON file that the workflow commits back."""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

from . import config


class State:
    def __init__(self, path: str = config.STATE_PATH):
        self.path = Path(path)
        data = json.loads(self.path.read_text()) if self.path.exists() else {}
        self.sent: dict[str, str] = data.get("sent", {})          # story id -> date sent
        self.digests: dict[str, list[str]] = data.get("digests", {})
        self.alerts: dict[str, list[str]] = data.get("alerts", {})
        # Lab pages without a date of their own: url -> when the bot first saw it.
        self.pages: dict[str, str] = data.get("pages", {})
        self._pages_at_load = dict(self.pages)

    @property
    def pages_changed(self) -> bool:
        return self.pages != self._pages_at_load

    def already_sent(self, ids: list[str]) -> bool:
        return any(i in self.sent for i in ids)

    def digest_sent_on(self, day: date) -> bool:
        return day.isoformat() in self.digests

    def alerts_on(self, day: date) -> int:
        return len(self.alerts.get(day.isoformat(), []))

    def record(self, kind: str, day: date, ids: list[str]) -> None:
        log = self.digests if kind == "digest" else self.alerts
        log.setdefault(day.isoformat(), []).extend(ids)
        for i in ids:
            self.sent[i] = day.isoformat()

    def save(self, today: date) -> None:
        cutoff = (today - timedelta(days=config.STATE_KEEP_DAYS)).isoformat()
        data = {
            "sent": {k: v for k, v in sorted(self.sent.items()) if v >= cutoff},
            "digests": {k: v for k, v in sorted(self.digests.items()) if k >= cutoff},
            "alerts": {k: v for k, v in sorted(self.alerts.items()) if k >= cutoff},
            "pages": dict(sorted(self.pages.items())),
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, indent=1) + "\n")
        self._pages_at_load = dict(self.pages)
