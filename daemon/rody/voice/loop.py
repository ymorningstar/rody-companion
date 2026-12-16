"""Live microphone loop, auto-probed and never crash-on-missing.

`rody serve` starts this automatically. When sounddevice / STT / a TTS tier is
missing (CI, or before the one-click setup), the loop reports *why* and stays
dormant — it does not raise and it does not block the rest of the daemon.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from ..errors import EngineUnavailable
from ..i18n import translate
from ..listening import ListeningController
from ..power import PowerController
from .aec import EchoGuard
from .stt import FasterWhisperSTT
from .vad import EnergyVad
from .wake import WakeMatcher

FRAME = 320  # 20 ms @ 16 kHz
log = logging.getLogger(__name__)


@dataclass
class VoiceStatus:
    available: bool
    running: bool = False
    reason: str = ""
    components: dict[str, bool] = field(default_factory=dict)

    def snapshot(self) -> dict[str, Any]:
        return {
            "available": self.available,
            "running": self.running,
            "reason": self.reason,
            "components": dict(self.components),
        }


def probe_components() -> dict[str, bool]:
    import importlib.util

    def has(module: str) -> bool:
        try:
            return importlib.util.find_spec(module) is not None
        except (ImportError, ValueError):
            return False

    return {
        "audio": has("sounddevice"),
        "stt": has("faster_whisper"),
        "online_voice": has("edge_tts"),
        "streaming_voice": has("sherpa_onnx"),
        "cloning_voice": has("torch") and has("chatterbox"),
        "vad": True,
        "wake": has("openwakeword"),
    }


class VoiceLoop:
    def __init__(
        self,
        *,
        power: PowerController,
        listening: ListeningController,
        settings: Any,
        on_transcript: Callable[[str, str], Any] | None = None,
        on_state: Callable[[str], Any] | None = None,
        stream_factory: Callable[[Any], Any] | None = None,
        stt: Any = None,
        vad: Any = None,
        wake: WakeMatcher | None = None,
        guard: EchoGuard | None = None,
    ) -> None:
        self.power = power
        self.listening = listening
        self.settings = settings
        self.on_transcript = on_transcript
        self.on_state = on_state
        self.stream_factory = stream_factory
        self.stt = stt
        self.vad = vad or EnergyVad()
        self.wake = wake or WakeMatcher(getattr(settings, "wake_words", None) or None)  # type: ignore[arg-type]
        self.guard = guard or EchoGuard()
        self.stream = None
        self.status = VoiceStatus(available=False)
        self._buffer = bytearray()
        self._lock = threading.Lock()
        self._tasks: set[asyncio.Task] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    def probe(self) -> VoiceStatus:
        components = probe_components()
        missing = [name for name, ok in components.items() if not ok and name in {"audio", "stt"}]
        voice_ok = components["online_voice"] or components["streaming_voice"] or components["cloning_voice"]
        available = not missing and voice_ok
        language = getattr(self.settings, "ui_language", "en")
        reason = ""
        if missing:
            reason = translate(language, "voice.missing", modules=", ".join(missing))
        elif not voice_ok:
            reason = translate(language, "voice.no_engine")
        return VoiceStatus(available=available, reason=reason, components=components)

    async def start(self) -> VoiceStatus:
        self.status = self.probe()
        try:
            self._loop = asyncio.get_running_loop()
        except RuntimeError:  # pragma: no cover - called from a worker
            self._loop = None
        if self.status.running:
            return self.status
        if self.stream_factory is None and not self.status.available:
            return self.status  # transparent, no crash
        try:
            if self.stream_factory is not None:
                self.stream = self.stream_factory(self._on_audio)
            else:  # pragma: no cover - hardware path
                import sounddevice as sd

                self.stream = sd.InputStream(
                    samplerate=16000,
                    channels=1,
                    dtype="int16",
                    blocksize=FRAME,
                    callback=self._on_audio,
                )
                self.stream.start()  # type: ignore[attr-defined]
            if self.stt is None and self.status.components.get("stt"):
                self.stt = FasterWhisperSTT(getattr(self.settings, "stt_model", "small"), getattr(self.settings, "stt_device", "auto"))
            self.status.running = True
            self.status.reason = ""
            self._emit("listening_started")
            return self.status
        except Exception as exc:  # pragma: no cover - device failure
            self.status.reason = translate(
                getattr(self.settings, "ui_language", "en"), "voice.mic_unavailable", reason=str(exc)
            )
            self.status.running = False
            return self.status

    async def stop(self) -> VoiceStatus:
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception as exc:  # pragma: no cover - device teardown
                log.debug("voice stream teardown: %s", exc)
            self.stream = None
        if self.status.running:
            self._emit("listening_stopped")
        self.status.running = False
        return self.status

    def _schedule(self, coro) -> None:
        """Schedule a coroutine from any thread, never on a bare callback thread."""
        loop = self._loop
        if loop is not None and loop.is_running():
            asyncio.run_coroutine_threadsafe(coro, loop)
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is not None:
            task = running.create_task(coro)
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        else:  # pragma: no cover - no loop at all; close the coroutine cleanly
            coro.close()

    def _emit(self, state: str) -> None:
        if self.on_state is not None:
            result = self.on_state(state)
            if asyncio.iscoroutine(result):
                self._schedule(result)

    def _on_audio(self, indata, frames=None, time_info=None, status=None) -> None:  # pragma: no cover - callback
        # PortAudio/CFFI callbacks must never raise: a single exception can pop
        # a modal "Python-CFFI error" dialog and wedge the audio thread.
        try:
            if not (self.power.allows("mic") and self.listening.microphone_on):
                return
            if isinstance(indata, (bytes, bytearray, memoryview)):
                raw = memoryview(indata).tobytes()
            else:
                tobytes = getattr(indata, "tobytes", None)
                raw = tobytes() if callable(tobytes) else memoryview(indata).tobytes()
            if len(raw) % 2:
                raw = raw[:-1]
            if not raw:
                return
            samples = memoryview(raw).cast("h")
            with self._lock:
                event = self.vad.feed(samples, int(__import__("time").time() * 1000))
                if self.vad.speaking:
                    self._buffer.extend(raw)
                if event is not None and event.kind == "end":
                    audio = bytes(self._buffer)
                    self._buffer.clear()
                    if audio and self.stt is not None:
                        threading.Thread(target=self._transcribe, args=(audio,), daemon=True).start()
        except Exception as exc:
            log.debug("audio frame error: %s", exc, exc_info=exc)

    def _transcribe(self, audio: bytes) -> None:  # pragma: no cover - model path
        try:
            transcript = self.stt.transcribe(audio)
        except EngineUnavailable as exc:
            # Missing engine: stop trying this session instead of spawning a
            # failing thread on every utterance.
            log.warning("speech-to-text unavailable: %s", exc)
            self.stt = None
            self.status.reason = str(exc)
            return
        except MemoryError:
            # ctranslate2 can fail to allocate the Whisper model on constrained
            # machines. Disable STT cleanly; the companion stays usable.
            log.warning("speech-to-text ran out of memory; disabling the microphone model")
            self.stt = None
            self.status.reason = "Speech model could not load (out of memory)."
            return
        except Exception as exc:  # pragma: no cover - decoder/driver failure
            log.warning("speech-to-text failed: %s", exc, exc_info=exc)
            return
        text = transcript.text.strip()
        if not text:
            return
        hit = self.wake.match(text)
        if not self.listening.should_transcribe(has_wake=hit is not None):
            return
        if hit is not None and hit.remainder:
            text = hit.remainder
        if self.on_transcript is not None:
            result = self.on_transcript(text, transcript.lang or "auto")
            if asyncio.iscoroutine(result):
                self._schedule(result)
