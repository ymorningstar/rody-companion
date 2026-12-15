"""Privacy-gated clipboard and active-selection reader.

A zero-screenshot command — "لخّص اللي عندي" — is instant and cheap, but the
clipboard is exactly where secrets live. Reads are allowed only when the
focused window is clear of the blindfold and the text passes the redaction
firewall before it can reach a model or a log.
"""

from __future__ import annotations

import ctypes
from dataclasses import dataclass
from typing import Protocol

from ..errors import EngineUnavailable
from ..redact import Redactor
from .blindfold import Blindfold


class ClipboardBackend(Protocol):
    def read_text(self) -> str | None: ...


class WindowsClipboardBackend:
    CF_UNICODETEXT = 13

    def read_text(self) -> str | None:  # pragma: no cover - Windows API path
        if ctypes.sizeof(ctypes.c_void_p) != 8:
            raise EngineUnavailable("clipboard reader requires 64-bit Windows")
        user32 = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
        user32.OpenClipboard.argtypes = [ctypes.c_void_p]
        user32.OpenClipboard.restype = ctypes.c_bool
        user32.GetClipboardData.argtypes = [ctypes.c_uint]
        user32.GetClipboardData.restype = ctypes.c_void_p
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        if not user32.OpenClipboard(None):
            return None
        try:
            handle = user32.GetClipboardData(self.CF_UNICODETEXT)
            if not handle:
                return None
            pointer = kernel32.GlobalLock(handle)
            if not pointer:
                return None
            try:
                return ctypes.wstring_at(pointer)
            finally:
                kernel32.GlobalUnlock(handle)
        finally:
            user32.CloseClipboard()


@dataclass(frozen=True, slots=True)
class ClipResult:
    allowed: bool
    text: str = ""
    reason: str = ""
    redactions: int = 0


class ClipboardReader:
    def __init__(
        self,
        blindfold: Blindfold | None = None,
        redactor: Redactor | None = None,
        backend: ClipboardBackend | None = None,
        max_chars: int = 4000,
    ) -> None:
        self.blindfold = blindfold or Blindfold()
        self.redactor = redactor or Redactor()
        self.backend = backend or WindowsClipboardBackend()
        self.max_chars = max_chars

    def read(self, title: str, process: str) -> ClipResult:
        verdict = self.blindfold.classify(title, process)
        if verdict.sensitive:
            return ClipResult(False, "", f"blindfold:{verdict.kind}")
        try:
            raw = self.backend.read_text()
        except EngineUnavailable as exc:
            return ClipResult(False, "", f"unavailable:{exc}")
        if not raw:
            return ClipResult(False, "", "empty")
        raw = raw[: self.max_chars]
        before = self.redactor.redactions
        cleaned = self.redactor.redact(raw)
        count = self.redactor.redactions - before
        return ClipResult(True, cleaned, "ok", count)
