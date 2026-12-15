"""Three TTS tiers, one streaming speaker.

- ``cloning`` — Chatterbox Multilingual / XTTS-v2 with a 5 s reference clip;
  same voice for Egyptian Arabic and English, 100 % offline.
- ``streaming`` — sherpa-onnx (Piper / Kokoro) for < 60 ms first audio on CPU.
- ``online`` — edge-tts with the ar-EG neural voices (zero key, needs network).

The speaker consumes the sentence chunker, synthesises one chunk at a time and
can be interrupted between chunks; the echo guard sees a playback window so
Rody never reacts to its own voice.
"""

from __future__ import annotations

import array
import asyncio
import logging
import shutil
import subprocess
import tempfile
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Protocol

from ..errors import EngineUnavailable
from ..tts_router import prepare
from .aec import EchoGuard
from .segmenter import detect_lang, split_sentences

log = logging.getLogger(__name__)

TIER_ORDER = ("cloning", "streaming", "online")
DEFAULT_PCM_RATE = 24000


@dataclass(frozen=True, slots=True)
class AudioChunk:
    data: bytes
    mime: str
    text: str
    tier: str
    lang: str


class TtsEngine(Protocol):
    tier: str

    async def synthesize(self, text: str, lang: str, params: dict[str, Any]) -> AudioChunk: ...

    def close(self) -> None: ...


def _pcm16(samples: Any) -> bytes:
    """float32 numpy samples → little-endian int16 bytes."""
    import numpy as np

    clipped = np.clip(np.asarray(samples, dtype=np.float32), -1.0, 1.0)
    return (clipped * 32767.0).astype("<i2").tobytes()


def parse_pcm_mime(mime: str) -> int | None:
    """`audio/pcm;rate=22050` → 22050. None when the rate is absent/malformed."""
    if not mime.lower().startswith("audio/pcm"):
        return None
    for part in mime.split(";")[1:]:
        key, _, value = part.strip().partition("=")
        if key.strip().lower() == "rate":
            try:
                rate = int(value.strip())
            except ValueError:
                return None
            return rate if 8_000 <= rate <= 192_000 else None
    return None


def _decode_with_miniaudio(data: bytes) -> tuple[bytes, int] | None:
    try:
        import miniaudio
    except ImportError:
        return None
    try:
        decoded = miniaudio.decode(
            data,
            output_format=miniaudio.SampleFormat.SIGNED16,
            nchannels=1,
            sample_rate=DEFAULT_PCM_RATE,
        )
        return bytes(decoded.samples), int(decoded.sample_rate)
    except Exception as exc:  # pragma: no cover - codec-specific
        log.debug("miniaudio could not decode the clip: %s", exc)
        return None


def _decode_with_audioop_like(data: bytes) -> tuple[bytes, int] | None:
    """Last-resort MP3 decode through a local ffmpeg binary."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as handle:
        handle.write(data)
        path = handle.name
    try:
        process = subprocess.run(
            [ffmpeg, "-v", "quiet", "-i", path, "-f", "s16le", "-ac", "1", "-ar", str(DEFAULT_PCM_RATE), "-"],
            capture_output=True,
            timeout=20,
            check=False,
        )
        if process.returncode == 0 and process.stdout:
            return process.stdout, DEFAULT_PCM_RATE
        log.debug("ffmpeg decode failed with code %s", process.returncode)
        return None
    finally:
        try:
            import os

            os.unlink(path)
        except OSError as exc:  # pragma: no cover - temp file may be locked
            log.debug("could not remove temp audio file: %s", exc, exc_info=exc)


def decode_audio(data: bytes, mime: str) -> tuple[bytes, int]:
    """Normalise any engine output to mono int16 PCM at its true sample rate.

    edge-tts emits MP3; sherpa/chatterbox emit raw PCM with `rate=` in the
    mime. Feeding MP3 bytes to a 24 kHz int16 stream is the bug this function
    exists to prevent.
    """
    pcm_rate = parse_pcm_mime(mime)
    if pcm_rate is not None:
        return data[: len(data) - (len(data) % 2)], pcm_rate
    if mime.lower() in {"audio/mpeg", "audio/mp3", "audio/x-mp3"} or data[:3] == b"ID3":
        decoded = _decode_with_miniaudio(data) or _decode_with_audioop_like(data)
        if decoded is None:
            raise EngineUnavailable(
                "no MP3 decoder is available for the online voice",
                hint="pip install miniaudio (or install ffmpeg on PATH)",
            )
        return decoded
    # Unknown but plausibly PCM: honour a declared rate or default.
    return data[: len(data) - (len(data) % 2)], DEFAULT_PCM_RATE


def probe_engines() -> dict[str, bool]:
    """Which tiers can actually run in this interpreter?"""
    import importlib.util

    def has(module: str) -> bool:
        try:
            return importlib.util.find_spec(module) is not None
        except (ImportError, ValueError):
            return False

    cloning = has("torch") and (has("chatterbox") or has("TTS"))
    streaming = has("sherpa_onnx")
    online = has("edge_tts")
    return {"cloning": cloning, "streaming": streaming, "online": online}


def select_tier(preference: str, available: dict[str, bool]) -> str:
    if preference in TIER_ORDER and available.get(preference):
        return preference
    for tier in TIER_ORDER:
        if available.get(tier):
            return tier
    raise EngineUnavailable(
        "no TTS engine is installed",
        hint="Install at least one: `pip install edge-tts` (online), or the voice extra for sherpa/chatterbox.",
    )


class EdgeTtsEngine:
    tier = "online"

    def __init__(self, voice_ar: str = "ar-EG-ShakirNeural", voice_en: str = "en-US-GuyNeural") -> None:
        self.voice_ar = voice_ar
        self.voice_en = voice_en

    def voice_for(self, lang: str) -> str:
        return self.voice_ar if lang.startswith("ar") or lang == "mixed" else self.voice_en

    async def synthesize(self, text: str, lang: str, params: dict[str, Any]) -> AudioChunk:
        try:
            import edge_tts
        except ImportError as exc:
            raise EngineUnavailable("edge-tts is not installed") from exc
        communicate = edge_tts.Communicate(
            text,
            str(params.get("voice") or self.voice_for(lang)),
            rate=params.get("rate", "+0%"),
            pitch=params.get("pitch", "+0Hz"),
        )
        buffer = bytearray()
        async for event in communicate.stream():
            if event.get("type") == "audio":
                buffer.extend(event.get("data", b""))
        return AudioChunk(bytes(buffer), "audio/mpeg", text, self.tier, lang)

    def close(self) -> None:
        return None


class SherpaTtsEngine:
    tier = "streaming"

    def __init__(self, model_dir: str, speed: float = 1.0) -> None:
        self.model_dir = model_dir
        self.speed = speed
        self._tts = None

    def _load(self):
        if self._tts is not None:
            return
        try:
            import sherpa_onnx
        except ImportError as exc:
            raise EngineUnavailable("sherpa-onnx is not installed") from exc
        try:
            config = sherpa_onnx.OfflineTtsConfig(model=sherpa_onnx.OfflineTtsModelConfig(vits=sherpa_onnx.OfflineTtsVitsModelConfig(model_dir=self.model_dir)))
            self._tts = sherpa_onnx.OfflineTts(config)
        except Exception as exc:  # pragma: no cover - model files required
            raise EngineUnavailable(f"could not load sherpa-onnx model: {exc}") from exc

    async def synthesize(self, text: str, lang: str, params: dict[str, Any]) -> AudioChunk:
        self._load()

        def run():
            audio = self._tts.generate(text, sid=0, speed=self.speed)
            return audio.samples, audio.sample_rate

        samples, rate = await asyncio.to_thread(run)  # pragma: no cover
        return AudioChunk(_pcm16(samples), f"audio/pcm;rate={rate}", text, self.tier, lang)

    def close(self) -> None:
        self._tts = None


class ChatterboxEngine:
    tier = "cloning"

    def __init__(self, reference_wav: str, device: str = "auto") -> None:
        self.reference_wav = reference_wav
        self.device = device
        self._model = None
        self._device_used = "cpu"

    def _load(self):
        if self._model is not None:
            return
        try:
            import torch
            from chatterbox.tts import ChatterboxMultilingualTTS
        except ImportError as exc:
            raise EngineUnavailable(
                "Chatterbox is not installed",
                hint="pip install 'rody-daemon[tts-cloning]' and download the model weights",
            ) from exc
        device = self.device
        if device == "auto":
            device = "cuda" if torch.cuda.is_available() else "cpu"
        self._device_used = device
        self._model = ChatterboxMultilingualTTS.from_pretrained(device=device)

    async def synthesize(self, text: str, lang: str, params: dict[str, Any]) -> AudioChunk:
        self._load()

        def run():
            # Chatterbox speaks the markers natively and exposes mood as
            # exaggeration / cfg_weight.
            wav = self._model.generate(
                text,
                language_id="ar" if lang.startswith("ar") else "en",
                audio_prompt_path=self.reference_wav,
                exaggeration=float(params.get("exaggeration", 0.5)),
                cfg_weight=float(params.get("cfg_weight", 0.5)),
            )
            return wav.squeeze(0).detach().cpu().numpy()

        samples = await asyncio.to_thread(run)  # pragma: no cover
        return AudioChunk(_pcm16(samples), "audio/pcm;rate=24000", text, self.tier, lang)

    def close(self) -> None:
        self._model = None


def build_engine(tier: str, settings: Any) -> TtsEngine:
    if tier == "cloning":
        return ChatterboxEngine(settings.tts_reference, device="auto")
    if tier == "streaming":
        return SherpaTtsEngine(getattr(settings, "sherpa_model_dir", ""))
    return EdgeTtsEngine(settings.tts_voice_ar, settings.tts_voice_en)


class AudioSink(Protocol):
    def write(self, data: bytes, mime: str) -> None: ...

    def stop(self) -> None: ...

    def close(self) -> None: ...


class NullSink:
    """Silent sink used when no audio device is available (logs still happen)."""

    def __init__(self) -> None:
        self.written = 0
        self.stopped = False

    def write(self, data: bytes, mime: str) -> None:
        self.written += len(data)

    def stop(self) -> None:
        self.stopped = True

    def close(self) -> None:
        self.stop()


class SoundDeviceSink:
    """Mono int16 output that decodes the engine's real format first."""

    def __init__(self) -> None:
        self._stream = None
        self._sd = None
        self._rate = 0

    def _ensure(self, rate: int):  # pragma: no cover - device path
        if self._stream is not None and self._rate == rate:
            return
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None
        try:
            import sounddevice as sd
        except ImportError as exc:
            raise EngineUnavailable("sounddevice is not installed") from exc
        self._sd = sd
        self._stream = sd.OutputStream(samplerate=rate, channels=1, dtype="int16")
        self._stream.start()  # type: ignore[attr-defined]
        self._rate = rate

    def write(self, data: bytes, mime: str) -> None:  # pragma: no cover - device path
        pcm_bytes, rate = decode_audio(data, mime)
        self._ensure(rate)
        pcm = array.array("h")
        pcm.frombytes(pcm_bytes)
        self._stream.write(pcm)  # type: ignore[attr-defined]

    def stop(self) -> None:  # pragma: no cover
        if self._stream is not None:
            self._stream.stop()

    def close(self) -> None:  # pragma: no cover
        if self._stream is not None:
            self._stream.close()
            self._stream = None
            self._rate = 0


@dataclass
class SpeechItem:
    text: str
    lang: str
    mood: str
    persona: str | None
    humor_dial: float
    stressed: bool
    params_hint: dict[str, Any] = field(default_factory=dict)
    voice: str | None = None


class Speaker:
    """Sentence-streaming speaker with barge-in and echo awareness."""

    def __init__(
        self,
        engine: TtsEngine,
        sink: AudioSink | None = None,
        guard: EchoGuard | None = None,
    ) -> None:
        self.engine = engine
        self.sink: AudioSink = sink or NullSink()
        self.guard = guard or EchoGuard()
        self._queue: asyncio.Queue[SpeechItem | None] = asyncio.Queue()
        self._task: asyncio.Task | None = None
        self.generation = 0
        self.spoken_chunks = 0
        self.first_audio_ms: float | None = None
        self._said_at: float = 0.0
        self.events: list[tuple[str, str, str | None]] = []

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._worker())

    async def stop(self) -> None:
        if self._task is not None:
            await self._queue.put(None)
            try:
                await asyncio.wait_for(self._task, timeout=2.0)
            except (TimeoutError, asyncio.CancelledError):
                self._task.cancel()
            self._task = None

    def interrupt(self) -> int:
        """Barge-in: drop everything queued and stop the sink now."""
        self.generation += 1
        self._drain()
        self.sink.stop()
        self.events.append(("interrupted", "", None))
        return self.generation

    def _drain(self) -> None:
        while not self._queue.empty():
            try:
                self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break

    async def say(
        self,
        text: str,
        lang: str = "",
        *,
        persona: str | None = None,
        mood: str = "neutral",
        humor_dial: float = 0.5,
        stressed: bool = False,
        voice: str | None = None,
    ) -> int:
        """Queue a reply, split into speakable chunks. Returns chunk count."""
        self.start()
        lang = lang or detect_lang(text)
        prepared = prepare(text, mood, self.engine.tier, humor_dial=humor_dial, stressed=stressed)
        chunks = split_sentences(prepared.text)
        for chunk in chunks:
            await self._queue.put(
                SpeechItem(
                    text=chunk.text,
                    lang=lang,
                    mood=prepared.mood,
                    persona=persona,
                    humor_dial=humor_dial,
                    stressed=stressed,
                    params_hint=prepared.params,
                    voice=voice,
                )
            )
        self._said_at = time.monotonic()
        return len(chunks)

    async def _worker(self) -> None:
        while True:
            item = await self._queue.get()
            if item is None:
                break
            generation = self.generation
            started = time.monotonic()
            params = dict(item.params_hint)
            if item.voice:
                params["voice"] = item.voice
            try:
                audio = await self.engine.synthesize(item.text, item.lang, params)
            except EngineUnavailable:
                raise
            if generation != self.generation:
                continue  # interrupted while synthesising
            self.guard.speak_start(int(time.monotonic() * 1000), 0.05)
            self.sink.write(audio.data, audio.mime)
            if self.first_audio_ms is None:
                self.first_audio_ms = (time.monotonic() - self._said_at) * 1000
            self.guard.speak_end(int(time.monotonic() * 1000))
            self.spoken_chunks += 1
            self.events.append(("chunk", item.text, item.persona))
            del started

    def close(self) -> None:
        self.sink.close()
        self.engine.close()


async def speak_tokens(
    tokens: AsyncIterator[str],
    speaker: Speaker,
    *,
    persona: str | None = None,
    mood: str = "neutral",
    humor_dial: float = 0.5,
) -> str:
    """Stream tokens to the speaker sentence-by-sentence, return full text."""
    buffer = ""
    collected: list[str] = []
    boundaries = ".!?؟\n"
    async for token in tokens:
        buffer += token
        collected.append(token)
        while True:
            cut = -1
            for i, ch in enumerate(buffer):
                if ch in boundaries and i > 0:
                    cut = i + 1
                    break
            if cut == -1 or cut > 120:
                break
            sentence = buffer[:cut].strip()
            buffer = buffer[cut:]
            if sentence:
                await speaker.say(sentence, persona=persona, mood=mood, humor_dial=humor_dial)
    if buffer.strip():
        await speaker.say(buffer.strip(), persona=persona, mood=mood, humor_dial=humor_dial)
    return "".join(collected)
