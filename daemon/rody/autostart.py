"""User-scope Windows autostart via HKCU Run.

Never HKLM, never a service: the companion starts with the user's session and
can be removed with one call. The registry is a protocol so the behaviour is
tested on any OS with an in-memory fake.
"""

from __future__ import annotations

import logging
from typing import Protocol

log = logging.getLogger(__name__)

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "RodyCompanion"


class RegistryBackend(Protocol):
    def read(self, name: str) -> str | None: ...
    def write(self, name: str, value: str) -> None: ...
    def delete(self, name: str) -> None: ...


class WindowsRegistry:
    def __init__(self, key_path: str = RUN_KEY) -> None:
        import winreg

        self._winreg = winreg
        self.key_path = key_path

    def _open(self, access: int):  # pragma: no cover - Windows path
        return self._winreg.OpenKey(self._winreg.HKEY_CURRENT_USER, self.key_path, 0, access)  # type: ignore[attr-defined]

    def read(self, name: str) -> str | None:  # pragma: no cover
        try:
            with self._open(self._winreg.KEY_READ) as key:  # type: ignore[attr-defined]
                value, _type = self._winreg.QueryValueEx(key, name)  # type: ignore[attr-defined]
                return str(value)
        except OSError:
            return None

    def write(self, name: str, value: str) -> None:  # pragma: no cover
        with self._winreg.CreateKey(self._winreg.HKEY_CURRENT_USER, self.key_path) as key:  # type: ignore[attr-defined]
            self._winreg.SetValueEx(key, name, 0, self._winreg.REG_SZ, value)  # type: ignore[attr-defined]

    def delete(self, name: str) -> None:  # pragma: no cover
        try:
            with self._open(self._winreg.KEY_SET_VALUE) as key:  # type: ignore[attr-defined]
                self._winreg.DeleteValue(key, name)  # type: ignore[attr-defined]
        except OSError as exc:  # pragma: no cover - key/value may not exist
            log.debug("autostart remove failed: %s", exc, exc_info=exc)


class Autostart:
    def __init__(self, backend: RegistryBackend | None = None) -> None:
        self.backend = backend
        self.reason = ""

    def _ensure(self) -> RegistryBackend | None:
        if self.backend is not None:
            return self.backend
        try:
            self.backend = WindowsRegistry()
        except ImportError:
            self.reason = "winreg is only available on Windows"
            return None
        return self.backend

    def enable(self, command: str) -> bool:
        backend = self._ensure()
        if backend is None:
            return False
        backend.write(VALUE_NAME, command)
        self.reason = "enabled"
        return True

    def disable(self) -> bool:
        backend = self._ensure()
        if backend is None:
            return False
        backend.delete(VALUE_NAME)
        self.reason = "disabled"
        return True

    def status(self) -> dict[str, object]:
        backend = self._ensure()
        if backend is None:
            return {"enabled": False, "command": "", "reason": self.reason}
        command = backend.read(VALUE_NAME)
        return {"enabled": bool(command), "command": command or "", "key": f"HKCU\\{RUN_KEY}", "reason": ""}

    @staticmethod
    def default_command() -> str:
        import sys

        return f'"{sys.executable}" -m rody serve'
