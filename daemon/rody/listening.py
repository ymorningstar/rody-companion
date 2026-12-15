"""Three listening modes and the ambient tact gate.

- ``wake_word``: ignore everything until "Rody"/"رودي" or the hotkey.
- ``ambient``: transcribe complete utterances and intervene only when the tact
  gate is confident the human wants help — and never during calls, media, DND
  or a snooze.
- ``hibernate``: microphone off entirely (power state handles the rest).
"""

from __future__ import annotations

from dataclasses import dataclass

from .i18n import translate

MODES = ("ambient", "wake_word", "hibernate")
INTERVENE_THRESHOLD = 0.60


@dataclass(frozen=True, slots=True)
class AmbientSignal:
    utterance: str
    is_question: bool = False
    is_frustrated: bool = False
    is_actionable: bool = False
    screen_error: bool = False
    focused_on_call: bool = False
    media_playing: bool = False
    dnd: bool = False


@dataclass(frozen=True, slots=True)
class GateDecision:
    intervene: bool
    confidence: float
    reason: str
    prompt: str = ""

    def __bool__(self) -> bool:
        return self.intervene


class ListeningController:
    def __init__(self, mode: str = "wake_word") -> None:
        self.mode = mode if mode in MODES else "wake_word"
        self.snoozed_until_ms: int = 0
        self.mode_history: list[tuple[str, str, int]] = []

    # ── mode & snooze ──────────────────────────────────────────────────────
    def set_mode(self, mode: str, by: str = "voice", now_ms: int = 0) -> str:
        if mode not in MODES:
            raise ValueError(f"unknown listening mode {mode!r}")
        if mode != self.mode:
            self.mode = mode
            self.mode_history.append((mode, by, now_ms))
        return self.mode

    def snooze(self, minutes: int, now_ms: int) -> int:
        self.snoozed_until_ms = now_ms + max(1, minutes) * 60_000
        return self.snoozed_until_ms

    def clear_snooze(self) -> None:
        self.snoozed_until_ms = 0

    def is_snoozed(self, now_ms: int) -> bool:
        return now_ms < self.snoozed_until_ms

    # ── microphone decisions ──────────────────────────────────────────────
    @property
    def microphone_on(self) -> bool:
        return self.mode != "hibernate"

    def should_transcribe(self, *, has_wake: bool) -> bool:
        if not self.microphone_on:
            return False
        if self.mode == "ambient":
            return True
        return has_wake

    def should_accept_direct_command(self, *, has_wake: bool, now_ms: int) -> bool:
        """Snooze silences proactive nudges, never a direct wake-word."""
        if not self.microphone_on:
            return False
        if self.mode == "wake_word":
            return has_wake
        return has_wake or not self.is_snoozed(now_ms)

    def tact_gate(self, signal: AmbientSignal, *, now_ms: int = 0, language: str = "en") -> GateDecision:
        if self.mode != "ambient":
            return GateDecision(False, 0.0, "not_ambient")
        if signal.focused_on_call:
            return GateDecision(False, 0.0, "call_in_progress")
        if signal.media_playing:
            return GateDecision(False, 0.0, "media_playing")
        if signal.dnd:
            return GateDecision(False, 0.0, "do_not_disturb")
        if self.is_snoozed(now_ms):
            return GateDecision(False, 0.0, "snoozed")

        confidence = 0.22
        if signal.is_question:
            confidence += 0.40
        if signal.is_actionable:
            confidence += 0.38
        if signal.is_frustrated:
            confidence += 0.40
        if signal.screen_error:
            confidence += 0.16
        # An utterance with no verb/question is just thinking out loud.
        if not (signal.is_question or signal.is_actionable or signal.is_frustrated):
            confidence = min(confidence, 0.30)
        confidence = round(min(confidence, 0.98), 2)

        if confidence < INTERVENE_THRESHOLD:
            return GateDecision(False, confidence, "low_confidence")
        prompt = self._gentle_prompt(signal, language)
        return GateDecision(True, confidence, "high_confidence", prompt)

    @staticmethod
    def _gentle_prompt(signal: AmbientSignal, language: str = "en") -> str:
        if signal.screen_error:
            return translate(language, "listening.ask_error")
        if signal.is_frustrated:
            return translate(language, "listening.ask_frustrated")
        if signal.is_actionable:
            return translate(language, "listening.ask_actionable")
        return translate(language, "listening.ask_think")
