"""Wake-word detection for "Rody" / "رودي" / "يا رودي".

Two engines share a matcher: the real openWakeWord model when installed, and a
Whisper-window fallback that transcribes 1.2 s windows and runs the same
normaliser. The matcher itself is pure and tested against Arabic diacritics and
look-alike spellings.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

DIACRITICS = re.compile(r"[ً-ْٰـ]")
NON_WORD = re.compile(r"[^\w\s]")
SPACES = re.compile(r"\s+")

_ALEF = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا"})
_YA = str.maketrans({"ى": "ي", "ئ": "ي", "ؤ": "و", "ة": "ه"})

DEFAULT_PHRASES = ("rody", "hey rody", "رودي", "يا رودي", "هي رودي")


def normalize_speech(text: str) -> str:
    text = DIACRITICS.sub("", text or "")
    text = text.translate(_ALEF).translate(_YA)
    text = NON_WORD.sub(" ", text)
    text = SPACES.sub(" ", text).strip().lower()
    return text


@dataclass(frozen=True, slots=True)
class WakeHit:
    phrase: str
    remainder: str


class WakeMatcher:
    def __init__(self, phrases: tuple[str, ...] | list[str] = DEFAULT_PHRASES) -> None:
        normalised = {normalize_speech(p) for p in phrases if p.strip()}
        self.phrases = tuple(sorted(normalised, key=len, reverse=True))

    def match(self, text: str) -> WakeHit | None:
        spoken = normalize_speech(text)
        if not spoken:
            return None
        for phrase in self.phrases:
            if spoken == phrase:
                return WakeHit(phrase, "")
            if spoken.startswith(phrase + " "):
                return WakeHit(phrase, spoken[len(phrase) + 1 :])
        return None

    def contains(self, text: str) -> bool:
        return self.match(text) is not None


class OpenWakeWordDetector:
    """openWakeWord model wrapper (CPU, ~1 ms per 80 ms frame)."""

    def __init__(self, model_names: tuple[str, ...] = ("hey_jarvis",), threshold: float = 0.55) -> None:
        self.model_names = model_names
        self.threshold = threshold
        self._model = None

    @staticmethod
    def available() -> bool:
        try:
            import openwakeword  # noqa: F401
        except ImportError:
            return False
        return True

    def _load(self):
        if self._model is not None:
            return
        from openwakeword.model import Model

        self._model = Model(wakeword_models=list(self.model_names))

    def feed(self, frame: bytes) -> float:  # pragma: no cover - model path
        self._load()
        import numpy as np

        audio = np.frombuffer(frame, dtype=np.int16)
        scores = self._model.predict(audio)  # type: ignore[attr-defined]
        return max(scores.values()) if scores else 0.0

    def hit(self, frame: bytes) -> bool:  # pragma: no cover - model path
        return self.feed(frame) >= self.threshold


def make_wake_engine(preference: str) -> str:
    """Pick the wake engine name the pipeline should use."""
    if preference in {"openwakeword", "whisper-window"}:
        return preference
    return "openwakeword" if OpenWakeWordDetector.available() else "whisper-window"
