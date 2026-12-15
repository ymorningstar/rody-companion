"""Adaptive co-evolution with a zero-annoyance backoff.

Rody mirrors the user's vocabulary and Arabic/English mix *slowly*, and every
dismissed nudge doubles the quiet period before the next one. A purge command
removes the fact from SQLite, the twin and the Markdown mirror in one call.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from .extractor import MemoryExtractor

ARABIC = re.compile(r"[؀-ۿ]")
LATIN = re.compile(r"[A-Za-z]")
WORDS = re.compile(r"[\w']+", re.UNICODE)

BASE_COOLDOWN_MIN = 10
MAX_COOLDOWN_MIN = 240


@dataclass
class CoEvolution:
    extractor: MemoryExtractor
    backoff_level: int = 0
    history: list[tuple[str, int]] = field(default_factory=list)

    # ── zero-annoyance backoff ─────────────────────────────────────────────
    def record_nudge(self, outcome: str) -> int:
        if outcome == "accepted":
            self.backoff_level = 0
        elif outcome in {"dismissed", "snoozed"}:
            self.backoff_level = min(self.backoff_level + 1, 5)
        else:
            return self.backoff_level
        self.history.append((outcome, self.backoff_level))
        return self.backoff_level

    def nudge_cooldown_minutes(self) -> int:
        return min(BASE_COOLDOWN_MIN * (2 ** self.backoff_level), MAX_COOLDOWN_MIN)

    def relax(self) -> int:
        """Called after a long calm period; never forgets entirely."""
        if self.backoff_level > 0:
            self.backoff_level -= 1
        return self.backoff_level

    # ── style mirroring ────────────────────────────────────────────────────
    def measure_style(self, text: str) -> dict[str, object]:
        text = unicodedata.normalize("NFKC", text or "")
        words = WORDS.findall(text)
        arabic = len(ARABIC.findall(text))
        latin = len(LATIN.findall(text))
        total = max(1, arabic + latin)
        emoji = sum(1 for ch in text if ord(ch) > 0x1F000)
        avg_len = round(sum(len(w) for w in words) / len(words), 1) if words else 0.0
        return {
            "arabic_ratio": round(arabic / total, 2),
            "latin_ratio": round(latin / total, 2),
            "emoji": emoji,
            "avg_word_len": avg_len,
            "words": len(words),
        }

    def mirror_style(self, text: str) -> str:
        """Update the twin's communication style from observed speech."""
        stats = self.measure_style(text)
        if stats["words"] < 4:  # type: ignore[operator]
            return str(self.extractor.twin.data.get("communication_style", ""))
        ratio = float(stats["arabic_ratio"])  # type: ignore[arg-type]
        if ratio > 0.6:
            register = "Egyptian Arabic first"
        elif ratio < 0.25:
            register = "English first"
        else:
            register = "code-switching Arabic/English"
        emoji_note = "uses light emoji" if stats["emoji"] > 0 else "no emoji"  # type: ignore[operator]
        style = f"{register}, {emoji_note}, {'short' if stats['avg_word_len'] < 5 else 'detailed'} phrasing"  # type: ignore[operator]
        return str(self.extractor.twin.update("communication_style", style))

    # ── forgetting ────────────────────────────────────────────────────────
    def purge(self, needle: str) -> int:
        return self.extractor.forget_matching(needle)

    def forget_last(self, count: int = 1) -> int:
        return self.extractor.forget_last(count)
