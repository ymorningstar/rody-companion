"""Voice activity detection.

`EnergyVad` is a pure integer/float gate that needs no model and is fully
testable; `SileroVad` wraps the ONNX model when the `voice` extra is installed.
Both speak the same `VadEvent` language, so the pipeline does not care which one
is running.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol

from ..errors import EngineUnavailable


@dataclass(frozen=True, slots=True)
class VadEvent:
    kind: str  # "start" | "end"
    at_ms: int
    energy: float


class VoiceActivity(Protocol):
    def feed(self, samples: Sequence[int], now_ms: int) -> VadEvent | None: ...

    def reset(self) -> None: ...


def rms(samples: Sequence[int]) -> float:
    """Normalised RMS in 0..1 for int16 samples."""
    if not samples:
        return 0.0
    total = 0.0
    for s in samples:
        v = s / 32768.0
        total += v * v
    return math.sqrt(total / len(samples))


@dataclass
class EnergyVad:
    threshold: float = 0.015
    hangover_ms: int = 300
    min_speech_ms: int = 200
    frame_ms: int = 20
    speaking: bool = False
    last_voice_ms: int = 0
    speech_started_ms: int = 0
    _start_emitted: bool = field(default=False, init=False)

    def feed(self, samples: Sequence[int], now_ms: int) -> VadEvent | None:
        energy = rms(samples)
        if energy >= self.threshold:
            self.last_voice_ms = now_ms
            if not self.speaking:
                self.speaking = True
                self.speech_started_ms = now_ms
                self._start_emitted = True
                return VadEvent("start", now_ms, energy)
            return None
        if self.speaking and now_ms - self.last_voice_ms >= self.hangover_ms:
            self.speaking = False
            self._start_emitted = False
            # Very short blips are not end-of-turn: suppress a speech segment
            # shorter than min_speech_ms.
            if now_ms - self.speech_started_ms >= self.min_speech_ms:
                return VadEvent("end", now_ms, energy)
        return None

    def reset(self) -> None:
        self.speaking = False
        self.last_voice_ms = 0
        self.speech_started_ms = 0
        self._start_emitted = False


class SileroVad:
    """Silero VAD via onnxruntime, loaded lazily from a local model file."""

    def __init__(self, model_path: str, sample_rate: int = 16000, threshold: float = 0.5) -> None:
        self.model_path = model_path
        self.sample_rate = sample_rate
        self.threshold = threshold
        self._session = None
        self._state = None

    @staticmethod
    def available(model_path: str) -> bool:
        try:
            import onnxruntime  # noqa: F401
        except ImportError:
            return False
        return bool(model_path)

    def _load(self):
        if self._session is not None:
            return
        try:
            import numpy as np
            import onnxruntime as ort
        except ImportError as exc:  # pragma: no cover - hardware path
            raise EngineUnavailable(
                "Silero VAD needs onnxruntime; install `rody-daemon[voice]`"
            ) from exc
        self._np = np
        self._session = ort.InferenceSession(self.model_path, providers=["CPUExecutionProvider"])
        self._state = np.zeros((2, 1, 128), dtype=np.float32)

    def feed(self, samples: Sequence[int], now_ms: int) -> VadEvent | None:  # pragma: no cover
        self._load()
        np = self._np
        audio = np.asarray(samples, dtype=np.float32) / 32768.0
        feed = {
            "input": audio.reshape(1, -1),
            "state": self._state,
            "sr": np.array(self.sample_rate, dtype=np.int64),
        }
        out, self._state = self._session.run(None, feed)  # type: ignore[attr-defined]
        prob = float(out.reshape(-1)[0])
        speaking = prob >= self.threshold
        if speaking and not getattr(self, "_speaking", False):
            self._speaking = True
            return VadEvent("start", now_ms, prob)
        if not speaking and getattr(self, "_speaking", False):
            self._speaking = False
            return VadEvent("end", now_ms, prob)
        return None

    def reset(self) -> None:  # pragma: no cover
        self._state = None
        self._speaking = False


def make_vad(prefer_silero: bool, model_path: str = "") -> VoiceActivity:
    if prefer_silero and SileroVad.available(model_path):
        return SileroVad(model_path)
    return EnergyVad()
