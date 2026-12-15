"""Tiny synthesized telemetry cues (< 40 ms).

Generated as real 16-bit PCM WAV in memory — no asset files, no library. The
player refuses to sound during hibernate, DND or a snooze, because a sleeping
companion that beeps is a bug.
"""

from __future__ import annotations

import io
import math
import struct
import wave

SAMPLE_RATE = 24_000
MAX_MS = 40

#: kind -> (frequency Hz, duration ms, waveform)
CUE_SPECS: dict[str, tuple[float, int, str]] = {
    "listening": (880.0, 24, "sine"),
    "thinking": (660.0, 18, "sine"),
    "acting": (520.0, 16, "triangle"),
    "done": (990.0, 30, "sine"),
    "nudge": (740.0, 22, "sine"),
    "error": (220.0, 34, "triangle"),
    "yield": (440.0, 20, "triangle"),
}


def synth_cue(kind: str, sample_rate: int = SAMPLE_RATE) -> bytes:
    frequency, duration_ms, shape = CUE_SPECS.get(kind, CUE_SPECS["thinking"])
    duration_ms = min(duration_ms, MAX_MS)
    frames = int(sample_rate * duration_ms / 1000)
    samples = []
    for index in range(frames):
        phase = 2 * math.pi * frequency * index / sample_rate
        if shape == "triangle":
            value = 2 / math.pi * math.asin(math.sin(phase))
        else:
            value = math.sin(phase)
        # 3 ms fade at both ends removes clicks.
        fade = min(1.0, index / (sample_rate * 0.003), (frames - index) / (sample_rate * 0.003))
        samples.append(int(0.22 * value * max(0.0, fade) * 32767))
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(b"".join(struct.pack("<h", s) for s in samples))
    return buffer.getvalue()


def cue_duration_ms(kind: str) -> int:
    return min(CUE_SPECS.get(kind, CUE_SPECS["thinking"])[1], MAX_MS)


class CuePlayer:
    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled
        self.played: list[str] = []

    def allowed(self, *, power_state: str = "active", dnd: bool = False, snoozed: bool = False) -> bool:
        if not self.enabled or dnd or snoozed:
            return False
        return power_state == "active"

    def render(self, kind: str) -> bytes:
        return synth_cue(kind)

    def play(self, kind: str, sink=None, *, power_state: str = "active", dnd: bool = False, snoozed: bool = False) -> bytes | None:
        if not self.allowed(power_state=power_state, dnd=dnd, snoozed=snoozed):
            return None
        audio = self.render(kind)
        self.played.append(kind)
        if sink is not None:
            try:
                sink.write(audio, "audio/wav")
            except Exception:
                return audio
        return audio
