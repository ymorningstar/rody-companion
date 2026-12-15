"""Acoustic echo guard: Rody must never answer its own voice.

While TTS plays through speakers, the microphone hears Rody. Rather than
ducking the output, the guard raises the barge-in bar for the duration of
playback plus a 250 ms tail: plain ambient energy can no longer interrupt, but
an explicit wake-word or a strong near-field spike still can.
"""

from __future__ import annotations

from dataclasses import dataclass, field

OUTPUT_MODES = ("headphones", "speakers")


@dataclass
class EchoGuard:
    output_mode: str = "headphones"
    margin: float = 1.6
    floor: float = 0.02
    tail_ms: int = 250
    playing: bool = False
    playback_rms: float = 0.0
    started_ms: int = 0
    ended_ms: int = 0
    _history: list[tuple[str, int]] = field(default_factory=list, repr=False)

    def __post_init__(self) -> None:
        if self.output_mode not in OUTPUT_MODES:
            self.output_mode = "headphones"

    def set_mode(self, mode: str) -> None:
        if mode in OUTPUT_MODES:
            self.output_mode = mode

    def speak_start(self, now_ms: int, envelope_rms: float = 0.0) -> None:
        self.playing = True
        self.started_ms = now_ms
        self.playback_rms = max(0.0, envelope_rms)
        self._history.append(("start", now_ms))

    def speak_end(self, now_ms: int) -> None:
        self.playing = False
        self.ended_ms = now_ms
        self.playback_rms = 0.0
        self._history.append(("end", now_ms))

    def in_playback_window(self, now_ms: int) -> bool:
        if self.playing:
            return True
        return self.ended_ms > 0 and now_ms - self.ended_ms <= self.tail_ms

    def barge_threshold(self, now_ms: int) -> float:
        if self.output_mode == "headphones" or not self.in_playback_window(now_ms):
            return self.floor
        # Speakers: require energy well above our own output.
        return max(self.floor, self.playback_rms * self.margin)

    def may_barge_in(self, now_ms: int, input_rms: float, *, explicit_wake: bool = False) -> bool:
        if explicit_wake:
            return True
        if self.output_mode == "headphones" or not self.in_playback_window(now_ms):
            return input_rms >= self.floor
        # Speakers during playback: only a strong near-field spike interrupts.
        return input_rms >= self.barge_threshold(now_ms)

    def self_echo_risk(self, now_ms: int, input_rms: float) -> bool:
        """True when an input frame is plausibly our own output."""
        if not self.in_playback_window(now_ms):
            return False
        return input_rms <= max(self.floor, self.playback_rms * self.margin)
