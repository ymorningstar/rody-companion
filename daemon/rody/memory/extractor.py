"""Continuous memory extraction with instant forget and incognito turns.

After every turn (and every automation run) cheap rules pull durable facts —
stack, likes, dislikes, goals, habits — and write them to SQLite, the twin and
USER_MEMORY.md. Incognito turns write nothing; "forget" hard-deletes from all
three stores in the same call.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ..redact import Redactor
from .store import MemoryStore
from .twin import Twin

#: (pattern, kind, capture group). Order matters: more specific first.
RULES: tuple[tuple[re.Pattern[str], str, int], ...] = (
    (re.compile(r"(?:بستخدم|بشتغل على|الستاك بتاعي)\s+(.+)", re.IGNORECASE), "stack", 1),
    (re.compile(r"(?:i use|my stack is|i work with)\s+(.+)", re.IGNORECASE), "stack", 1),
    # Negations first: "مش بحب" must not match the positive "بحب" rule.
    (re.compile(r"(?:بكره|مش بحب|بتضايقني)\s+(.+)", re.IGNORECASE), "pet_peeve", 1),
    (re.compile(r"(?:i hate|i cant stand|it annoys me when)\s+(.+)", re.IGNORECASE), "pet_peeve", 1),
    (re.compile(r"(?:أنا بحب|بحب|بحب جدا)\s+(.+)", re.IGNORECASE), "like", 1),
    (re.compile(r"(?:i like|i love|i prefer)\s+(.+)", re.IGNORECASE), "like", 1),
    (re.compile(r"(?:عايز|عاوز|نفسي|أريد|ناوي)\s+(.+)", re.IGNORECASE), "goal", 1),
    (re.compile(r"(?:i want to|im planning to|my goal is to)\s+(.+)", re.IGNORECASE), "goal", 1),
    (re.compile(r"(?:اسمي|أنا اسمي|my name is)\s+(.+)", re.IGNORECASE), "identity", 1),
)

_TRAILING = re.compile(r"[.!?؟،,;]+$")
_CONJ = re.compile(r"\s+و(?:بحب|بستخدم|بشتغل|عايز|عاوز|ناوي|أريد|مش|اسمي|أنا)\b.*$")
_SENTENCE = re.compile(r"[.!?؟\n،;؛]+")
_NEGATIVE = ("مش بحب", "بكره", "بتضايقني", "i hate", "i cant stand", "it annoys me")


@dataclass(frozen=True, slots=True)
class Fact:
    text: str
    kind: str
    confidence: float = 0.8


def _clean(value: str) -> str:
    value = _CONJ.sub("", value)
    value = _TRAILING.sub("", value.strip())
    value = re.sub(r"\s+", " ", value)
    # A fact is a short statement; a paragraph is not a memory.
    if len(value) > 160 or len(value) < 2:
        return ""
    return value


def extract(text: str) -> list[Fact]:
    facts: list[Fact] = []
    seen: set[str] = set()
    for sentence in _SENTENCE.split(text or ""):
        sentence = sentence.strip()
        if not sentence:
            continue
        negative = any(marker in sentence.lower() for marker in _NEGATIVE)
        for pattern, kind, group in RULES:
            if kind == "like" and negative:
                continue
            match = pattern.search(sentence)
            if not match:
                continue
            value = _clean(match.group(group))
            if not value:
                continue
            key = value.lower()
            if key in seen:
                continue
            seen.add(key)
            facts.append(Fact(value, kind))
    return facts


class MemoryExtractor:
    def __init__(self, store: MemoryStore, twin: Twin, *, redactor: Redactor | None = None, memory_md: Path | None = None) -> None:
        self.store = store
        self.twin = twin
        self.redactor = redactor or Redactor()
        self.memory_md = memory_md
        self.incognito = False
        self.last_written: list[int] = []

    def set_incognito(self, on: bool) -> bool:
        self.incognito = bool(on)
        return self.incognito

    def absorb(self, text: str, *, source: str = "turn") -> list[Fact]:
        """Extract and persist durable facts. Incognito turns return nothing."""
        if self.incognito or not text:
            return []
        written: list[Fact] = []
        for fact in extract(text):
            if self.redactor.is_secret_line(fact.text):
                continue
            tags = "auto"
            self.last_written.append(self.store.add(fact.text, kind=fact.kind, tags=tags, source=source))
            if fact.kind == "identity":
                name = fact.text.strip()
                if name and not self.twin.data.get("name"):
                    self.twin.update("name", name)
            else:
                self.twin.observe(fact.kind, fact.text)
            written.append(fact)
        if written:
            self._rewrite_mirror()
        return written

    def _rewrite_mirror(self) -> None:
        if self.memory_md is not None:
            self.store.export_markdown(self.memory_md, self.redactor)

    def forget_last(self, count: int = 1) -> int:
        removed = self.store.forget_last(count)
        self._rewrite_mirror()
        return removed

    def forget_matching(self, needle: str) -> int:
        removed = self.store.purge_matching(needle)
        removed += self.twin.forget(needle)
        self._rewrite_mirror()
        return removed

    def render_twin_markdown(self, path: Path | str) -> str:
        markdown = self.twin.render_markdown()
        if self.memory_md is not None:
            try:
                memory = Path(self.memory_md).read_text(encoding="utf-8")
                markdown = markdown + "\n" + memory
            except OSError:
                pass
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(markdown, encoding="utf-8")
        return markdown
