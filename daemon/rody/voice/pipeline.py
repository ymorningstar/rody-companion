"""Latency ledger and the token→sentence stream.

The cascade is judged against one number: time to first audio. Every seam
records a span, the ledger sums them, and `within_budget` is what the
benchmark and `rody doctor` print.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field

FIRST_AUDIO_BUDGET_MS = 800


@dataclass
class LatencyLedger:
    budget_ms: int = FIRST_AUDIO_BUDGET_MS
    first_audio_ms: float | None = None
    stages: list[tuple[str, float]] = field(default_factory=list)
    started_at: float = field(default_factory=time.perf_counter)

    def mark(self, stage: str, duration_ms: float) -> None:
        self.stages.append((stage, round(duration_ms, 2)))

    def since_start_ms(self) -> float:
        return (time.perf_counter() - self.started_at) * 1000

    def first_audio(self, duration_ms: float | None = None) -> None:
        self.first_audio_ms = round(duration_ms if duration_ms is not None else self.since_start_ms(), 2)

    @property
    def within_budget(self) -> bool:
        return self.first_audio_ms is not None and self.first_audio_ms <= self.budget_ms

    def report(self) -> dict[str, object]:
        return {
            "budget_ms": self.budget_ms,
            "first_audio_ms": self.first_audio_ms,
            "within_budget": self.within_budget,
            "stages": [{"stage": s, "ms": ms} for s, ms in self.stages],
        }


SENTENCE_BOUNDARY = ".!?؟…\n"


async def sentence_stream(tokens: AsyncIterator[str], max_chars: int = 100) -> AsyncIterator[str]:
    """Yield sentences as soon as tokens complete them.

    The first sentence is yielded before the last token arrives — that is what
    lets TTS start speaking while the model is still generating.
    """
    buffer = ""
    async for token in tokens:
        buffer += token
        while True:
            cut = -1
            for index, ch in enumerate(buffer):
                if ch in SENTENCE_BOUNDARY and index > 0:
                    cut = index + 1
                    break
            if cut == -1:
                break
            sentence = buffer[:cut].strip()
            buffer = buffer[cut:]
            if sentence:
                yield sentence
        if len(buffer) > max_chars:
            space = buffer.rfind(" ", 0, max_chars)
            if space < max_chars // 3:
                space = max_chars
            piece = buffer[:space].strip()
            buffer = buffer[space:].lstrip()
            if piece:
                yield piece
    if buffer.strip():
        yield buffer.strip()
