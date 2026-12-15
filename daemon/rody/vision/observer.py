"""Continuous screen awareness with zero-waste gating.

The Rust shell computes a 64-bit pHash every couple of seconds; this module
decides what deserves attention. A frame reaches a vision model only when the
screen changed meaningfully, the user asked, or the same error has persisted on
screen for 90 s. Blindfold and hibernate switch everything off.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

ERROR_PERSIST_MS = 90_000

_DIGITS = re.compile(r"\d+")
_PATHS = re.compile(r"[\w./\\-]{6,}")
_SPACES = re.compile(r"\s+")
_PUNCT = re.compile(r"[:;=]+")


def normalize_error(text: str) -> str:
    """A stable signature for 'is this still the same error?'."""
    if not text:
        return ""
    lowered = text.lower()
    lowered = _PATHS.sub(" <path> ", lowered)
    lowered = _DIGITS.sub("#", lowered)
    lowered = _PUNCT.sub(" ", lowered)
    return _SPACES.sub(" ", lowered).strip()[:160]


def hamming(a: int, b: int) -> int:
    return (a ^ b).bit_count()


@dataclass(frozen=True, slots=True)
class Observation:
    summary: str
    changed: bool
    distance: int
    error_signature: str | None
    should_capture: bool
    proactive_candidate: bool
    reason: str


class ScreenObserver:
    def __init__(
        self,
        *,
        threshold: int = 6,
        min_interval_ms: int = 1000,
        error_persist_ms: int = ERROR_PERSIST_MS,
    ) -> None:
        self.threshold = threshold
        self.min_interval_ms = min_interval_ms
        self.error_persist_ms = error_persist_ms
        self.last_hash: int | None = None
        self.last_upload_ms = 0
        self.error_signature: str | None = None
        self.error_since_ms = 0
        self.last_distance = 0

    def observe(
        self,
        phash: int,
        now_ms: int,
        *,
        error_text: str | None = None,
        forced: bool = False,
        blindfolded: bool = False,
        hibernating: bool = False,
    ) -> Observation:
        if blindfolded or hibernating:
            self.error_signature = None
            return Observation(
                summary="مفيش مراقبة للشاشة (خصوصية أو سبات)",
                changed=False,
                distance=0,
                error_signature=None,
                should_capture=False,
                proactive_candidate=False,
                reason="blindfolded" if blindfolded else "hibernating",
            )

        distance = 64 if self.last_hash is None else hamming(self.last_hash, phash)
        first = self.last_hash is None
        interval_ok = now_ms - self.last_upload_ms >= self.min_interval_ms
        changed = distance > self.threshold
        should_capture = bool(forced or first or (changed and interval_ok))
        if should_capture:
            self.last_hash = phash
            self.last_upload_ms = now_ms
            self.last_distance = distance

        signature = normalize_error(error_text) if error_text else None
        proactive_candidate = False
        if signature:
            if signature == self.error_signature:
                if now_ms - self.error_since_ms >= self.error_persist_ms:
                    proactive_candidate = True
            else:
                self.error_signature = signature
                self.error_since_ms = now_ms
        else:
            self.error_signature = None

        if should_capture:
            summary = "الشاشة اتغيرت تغيير واضح" if changed else "الشاشة ثابتة"
        else:
            summary = "الشاشة ثابتة"
        if proactive_candidate and self.error_signature:
            summary = f"نفس الخطأ ثابت على الشاشة: {self.error_signature[:60]}"

        reason = "forced" if forced else ("first" if first else ("changed" if changed else "stable"))
        return Observation(
            summary=summary,
            changed=changed,
            distance=distance,
            error_signature=self.error_signature,
            should_capture=should_capture,
            proactive_candidate=proactive_candidate,
            reason=reason,
        )
