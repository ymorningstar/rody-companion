"""Speech-to-text via faster-whisper, CUDA INT8 on the RTX 4050.

The adapter is loaded lazily: importing the daemon does not import torch or
ctranslate2, and calling `transcribe` without the extra installed raises an
`EngineUnavailable` with an install hint instead of a stack trace.
"""

from __future__ import annotations

import array
from dataclasses import dataclass
from typing import Any

from ..errors import EngineUnavailable


@dataclass(frozen=True, slots=True)
class Transcript:
    text: str
    lang: str
    confidence: float
    duration_s: float


class FasterWhisperSTT:
    def __init__(self, model_size: str = "small", device: str = "auto", compute_type: str | None = None) -> None:
        self.model_size = model_size
        self.device = device
        self.compute_type = compute_type
        self._model = None
        self._np = None

    @staticmethod
    def available() -> bool:
        try:
            import faster_whisper  # noqa: F401
        except ImportError:
            return False
        return True

    def _resolve_device(self) -> tuple[str, str]:
        device = self.device
        if device == "auto":
            try:
                import torch

                device = "cuda" if torch.cuda.is_available() else "cpu"
            except ImportError:
                device = "cpu"
        if self.compute_type:
            return device, self.compute_type
        return device, "float16" if device == "cuda" else "int8"

    def _load(self):
        if self._model is not None:
            return
        try:
            import numpy as np
            from faster_whisper import WhisperModel
        except ImportError as exc:
            raise EngineUnavailable(
                "faster-whisper is not installed",
                hint="uv pip install 'rody-daemon[voice]' (or `pip install faster-whisper`)",
            ) from exc
        device, compute_type = self._resolve_device()
        self._np = np
        self._model = WhisperModel(self.model_size, device=device, compute_type=compute_type)

    def transcribe(self, audio: Any, language: str | None = None) -> Transcript:
        """Transcribe int16 PCM bytes or a float array."""
        self._load()
        np = self._np
        if isinstance(audio, (bytes, bytearray)):
            pcm = array.array("h")
            pcm.frombytes(bytes(audio))
            samples = np.asarray(pcm, dtype=np.float32) / 32768.0  # type: ignore[attr-defined]
        elif isinstance(audio, array.array):
            samples = np.asarray(audio, dtype=np.float32) / 32768.0  # type: ignore[attr-defined]
        else:
            samples = np.asarray(audio, dtype=np.float32)  # type: ignore[attr-defined]
        segments, info = self._model.transcribe(  # type: ignore[attr-defined]
            samples,
            language=language,
            vad_filter=True,
            beam_size=3,
        )
        parts = []
        logprobs = []
        for segment in segments:
            parts.append(segment.text.strip())
            if getattr(segment, "avg_logprob", None) is not None:
                logprobs.append(float(segment.avg_logprob))
        text = " ".join(p for p in parts if p).strip()
        confidence = 0.0
        if logprobs:
            import math

            confidence = max(0.0, min(1.0, math.exp(sum(logprobs) / len(logprobs))))
        duration = float(getattr(info, "duration", 0.0) or 0.0)
        return Transcript(text=text, lang=getattr(info, "language", "") or "", confidence=confidence, duration_s=duration)
