from __future__ import annotations

import array
from types import SimpleNamespace

from rody.config import Settings
from rody.listening import ListeningController
from rody.power import PowerController
from rody.voice.loop import FRAME, VoiceLoop


class FakeVad:
    def __init__(self):
        self.speaking = True
        self.frames = 0

    def feed(self, samples, now_ms):
        self.frames += 1
        assert len(samples) == FRAME
        return SimpleNamespace(kind="end")


class TwoDimensionalBuffer:
    """Mimics a numpy/cffi 2D (FRAME, 1) int16 input buffer."""

    def __init__(self, frames: int = FRAME):
        self._raw = array.array("h", [1] * frames).tobytes()

    def tobytes(self) -> bytes:
        return self._raw


def make_loop() -> VoiceLoop:
    settings = Settings.load(env={"RODY_DATA_DIR": "."}, data_dir=__import__("pathlib").Path("."))
    return VoiceLoop(
        power=PowerController(),
        listening=ListeningController("ambient"),
        settings=settings,
        vad=FakeVad(),
        stt=SimpleNamespace(transcribe=lambda audio: SimpleNamespace(text="ignored", lang="en")),
    )


def test_on_audio_accepts_a_2d_int16_buffer_without_raising():
    loop = make_loop()
    loop._on_audio(TwoDimensionalBuffer())
    assert loop.vad.frames == 1
    assert loop._buffer == b"", "the VAD end event must flush the captured audio"


def test_on_audio_accepts_array_and_memoryview_inputs():
    loop = make_loop()
    loop._on_audio(array.array("h", [2] * FRAME))
    assert loop.vad.frames == 1

    loop = make_loop()
    loop._on_audio(memoryview(array.array("h", [3] * FRAME)))
    assert loop.vad.frames == 1


def test_on_audio_never_lets_an_exception_escape_the_callback():
    loop = make_loop()

    class Broken:
        def tobytes(self):
            raise RuntimeError("device reset mid-frame")

    loop._on_audio(Broken())  # must not raise into PortAudio/CFFI
    assert loop.vad.frames == 0


def test_memory_error_disables_stt_instead_of_crashing():
    loop = make_loop()

    class OutOfMemory:
        def transcribe(self, audio):
            raise MemoryError("bad allocation")

    loop.stt = OutOfMemory()
    loop._transcribe(b"\x00\x00" * 100)
    assert loop.stt is None
    assert "memory" in loop.status.reason.lower()
