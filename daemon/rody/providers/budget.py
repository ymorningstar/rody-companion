"""Daily request/token budget guard.

The record is keyed by local date and rewritten atomically, so a crash never
produces a half-file. A configured limit of 0 means unlimited.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from ..errors import BudgetExhausted


@dataclass
class DailyBudget:
    path: Path
    max_requests: int = 0
    max_tokens: int = 0
    today: Callable[[], date] = date.today
    requests: int = field(default=0, init=False)
    tokens: int = field(default=0, init=False)
    _loaded_day: str = field(default="", init=False)

    def __post_init__(self) -> None:
        self._roll()

    def _roll(self) -> None:
        day = self.today().isoformat()
        if day == self._loaded_day:
            return
        self._loaded_day = day
        self.requests = 0
        self.tokens = 0
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                data = {}
            if data.get("date") == day:
                self.requests = int(data.get("requests", 0))
                self.tokens = int(data.get("tokens", 0))

    def _persist(self) -> None:
        payload = {
            "date": self._loaded_day,
            "requests": self.requests,
            "tokens": self.tokens,
            "updated": datetime.now().isoformat(timespec="seconds"),
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def check(self) -> None:
        self._roll()
        if self.max_requests and self.requests >= self.max_requests:
            raise BudgetExhausted(f"daily request budget reached ({self.max_requests})")
        if self.max_tokens and self.tokens >= self.max_tokens:
            raise BudgetExhausted(f"daily token budget reached ({self.max_tokens})")

    def record(self, requests: int = 1, tokens: int = 0) -> None:
        self._roll()
        self.requests += requests
        self.tokens += max(0, tokens)
        self._persist()

    def snapshot(self) -> dict[str, object]:
        self._roll()
        return {
            "date": self._loaded_day,
            "requests": self.requests,
            "tokens": self.tokens,
            "max_requests": self.max_requests,
            "max_tokens": self.max_tokens,
        }
