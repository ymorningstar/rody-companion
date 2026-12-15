"""Zero-waste proactive engine.

Local signals are evaluated first; a model is only consulted after a nudge
survives every gate: cooldown, Do-Not-Disturb, calls, media, snooze, power
state and the zero-annoyance backoff.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from ..i18n import translate
from ..listening import ListeningController
from ..power import PowerController

NUDGE_COOLDOWN_MIN = 10
ERROR_PERSIST_S = 120
ERROR_REPEATS = 3
FOCUS_SHIFT_S = 25 * 60
IDLE_BREAK_S = 75 * 60


@dataclass(frozen=True, slots=True)
class Signal:
    focus_app: str = ""
    focus_s: int = 0
    idle_s: int = 0
    error_signature: str = ""
    error_age_s: int = 0
    error_repeats: int = 0
    call_active: bool = False
    media_playing: bool = False
    now_ms: int = 0


@dataclass(frozen=True, slots=True)
class Nudge:
    nudge_id: str
    title: str
    body: str
    source: str
    confidence: float

    def as_event(self) -> dict[str, object]:
        return {
            "nudge_id": self.nudge_id,
            "title": self.title,
            "body": self.body,
            "source": self.source,
            "confidence": self.confidence,
        }


class ProactiveEngine:
    def __init__(
        self,
        *,
        enabled: bool = True,
        dnd: bool = False,
        cooldown_min: int = NUDGE_COOLDOWN_MIN,
        cooldown_fn: Callable[[], int] | None = None,
        power: PowerController | None = None,
        listening: ListeningController | None = None,
        language: str = "en",
    ) -> None:
        self.enabled = enabled
        self.dnd = dnd
        self.language = language
        self.cooldown_min = cooldown_min
        self.cooldown_fn = cooldown_fn
        self.power = power
        self.listening = listening
        self.last_nudge_ms = 0
        self.issued = 0

    def _cooldown_minutes(self) -> int:
        if self.cooldown_fn is not None:
            return max(self.cooldown_min, int(self.cooldown_fn()))
        return self.cooldown_min

    def _suppressed(self, signal: Signal, now_ms: int) -> str | None:
        if not self.enabled:
            return "disabled"
        if self.dnd or signal.call_active:
            return "dnd_or_call"
        if signal.media_playing:
            return "media"
        if self.power is not None and not self.power.allows("proactive"):
            return f"power:{self.power.state}"
        if self.listening is not None and self.listening.is_snoozed(now_ms):
            return "snoozed"
        if self.last_nudge_ms and now_ms - self.last_nudge_ms < self._cooldown_minutes() * 60_000:
            return "cooldown"
        return None

    def evaluate(self, signal: Signal) -> Nudge | None:
        now_ms = signal.now_ms or int(time.time() * 1000)
        if self._suppressed(signal, now_ms):
            return None

        t = lambda key, **params: translate(self.language, key, **params)  # noqa: E731
        candidate: tuple[str, str, str, float] | None = None
        if signal.error_signature and (
            signal.error_age_s >= ERROR_PERSIST_S or signal.error_repeats >= ERROR_REPEATS
        ):
            candidate = (
                t("nudge.repeated_error.title"),
                t("nudge.repeated_error.body", fingerprint=signal.error_signature[:70]),
                "repeated_error",
                0.72,
            )
        elif signal.idle_s >= IDLE_BREAK_S:
            candidate = (
                t("nudge.idle_break.title"),
                t("nudge.idle_break.body"),
                "idle_break",
                0.61,
            )
        elif signal.focus_s >= FOCUS_SHIFT_S and signal.focus_app:
            candidate = (
                t("nudge.focus_shift.title"),
                t("nudge.focus_shift.body", app=signal.focus_app),
                "focus_shift",
                0.55,
            )
        if candidate is None:
            return None

        title, body, source, confidence = candidate
        self.last_nudge_ms = now_ms
        self.issued += 1
        return Nudge(f"nudge-{uuid.uuid4().hex[:6]}", title, body, source, confidence)
