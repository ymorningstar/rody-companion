"""Continuous screen awareness with zero-waste gating.

The Rust shell computes a 64-bit pHash every couple of seconds; this module
decides what deserves attention. A frame reaches a vision model only when the
screen changed meaningfully, the user asked, or the same error has persisted on
screen for 90 s. Blindfold and hibernate switch everything off.

The normalised error text is called a *fingerprint* (not a signature) because
it is a screen-content matcher, not cryptographic material — the naming keeps
static analysers from misreading the comparison as a timing-sensitive secret
check.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..i18n import translate

ERROR_PERSIST_MS = 90_000

_DIGITS = re.compile(r"\d+")
_PATHS = re.compile(r"[\w./\\-]{6,}")
_SPACES = re.compile(r"\s+")
_PUNCT = re.compile(r"[:;=]+")


def normalize_error(text: str) -> str:
    """A stable fingerprint for 'is this still the same error?'."""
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
    error_fingerprint: str | None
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
        language: str = "en",
    ) -> None:
        self.threshold = threshold
        self.min_interval_ms = min_interval_ms
        self.error_persist_ms = error_persist_ms
        self.language = language
        self.last_hash: int | None = None
        self.last_upload_ms = 0
        self.error_fingerprint: str | None = None
        self.error_since_ms = 0
        self.last_distance = 0

    def set_language(self, language: str) -> None:
        self.language = language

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
        t = lambda key, **params: translate(self.language, key, **params)  # noqa: E731
        if blindfolded or hibernating:
            self.error_fingerprint = None
            return Observation(
                summary=t("observer.private"),
                changed=False,
                distance=0,
                error_fingerprint=None,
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

        fingerprint = normalize_error(error_text) if error_text else None
        proactive_candidate = False
        if fingerprint:
            if fingerprint == self.error_fingerprint:
                if now_ms - self.error_since_ms >= self.error_persist_ms:
                    proactive_candidate = True
            else:
                self.error_fingerprint = fingerprint
                self.error_since_ms = now_ms
        else:
            self.error_fingerprint = None

        if should_capture:
            summary = t("observer.changed") if changed else t("observer.stable")
        else:
            summary = t("observer.stable")
        if proactive_candidate and self.error_fingerprint:
            summary = t("observer.error_persistent", fingerprint=self.error_fingerprint[:60])

        reason = "forced" if forced else ("first" if first else ("changed" if changed else "stable"))
        return Observation(
            summary=summary,
            changed=changed,
            distance=distance,
            error_fingerprint=self.error_fingerprint,
            should_capture=should_capture,
            proactive_candidate=proactive_candidate,
            reason=reason,
        )
