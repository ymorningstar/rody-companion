"""Hibernate vs full pause.

Hibernate is the "night light" state: ears and eyes off, but scheduled and
background work continues silently. Full pause is the dead-man switch: nothing
runs at all. Both are exited only by the hardware hotkey or the tray — voice can
put Rody to sleep, never wake it (the microphone is off; it cannot hear you).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path

from .errors import PowerStateError
from .storage import atomic_write_json, read_json

log = logging.getLogger(__name__)

ACTIVE = "active"
HIBERNATE = "hibernate"
FULL_PAUSE = "full_pause"
MODES = (ACTIVE, HIBERNATE, FULL_PAUSE)

CAPABILITIES = ("mic", "capture", "proactive", "automation", "cron", "mcp", "sandbox")

_MATRIX: dict[str, frozenset[str]] = {
    ACTIVE: frozenset(CAPABILITIES),
    HIBERNATE: frozenset({"cron", "mcp", "sandbox"}),
    FULL_PAUSE: frozenset(),
}

#: Who may wake Rody from each state.
_WAKE_BY = frozenset({"hotkey", "tray"})


@dataclass
class PowerController:
    state: str = ACTIVE
    by: str = "boot"
    path: Path | None = None
    history: list[tuple[str, str]] = field(default_factory=list)
    activated_at_ms: int = 0

    def __post_init__(self) -> None:
        if self.state not in MODES:
            self.state = ACTIVE
        if self.path:
            data = read_json(self.path, default=None)
            if isinstance(data, dict):
                restored = data.get("state")
                if restored in MODES:
                    self.state = restored
            elif data is not None:
                log.debug("ignoring unreadable power state in %s", self.path)

    def _persist(self) -> None:
        if not self.path:
            return
        atomic_write_json(self.path, {"state": self.state, "by": self.by})

    def enter(self, mode: str, by: str = "voice", now_ms: int = 0) -> str:
        if mode not in MODES:
            raise PowerStateError(f"unknown power mode {mode!r}")
        if self.state == HIBERNATE and mode == ACTIVE and by not in _WAKE_BY:
            raise PowerStateError(
                f"hibernate cannot be exited by {by!r}",
                hint="Press Ctrl+Alt+R or use the tray toggle.",
            )
        if mode != self.state:
            self.state = mode
            self.by = by
            self.activated_at_ms = now_ms
            self.history.append((mode, by))
            self._persist()
        return self.state

    def wake(self, by: str = "hotkey", now_ms: int = 0) -> str:
        if by not in _WAKE_BY:
            raise PowerStateError(f"only the hardware hotkey or tray can wake Rody (got {by!r})")
        return self.enter(ACTIVE, by, now_ms)

    def allows(self, capability: str) -> bool:
        return capability in _MATRIX.get(self.state, frozenset())

    @property
    def sleeping(self) -> bool:
        return self.state != ACTIVE

    def snapshot(self) -> dict[str, object]:
        return {
            "state": self.state,
            "by": self.by,
            "allows": {cap: self.allows(cap) for cap in CAPABILITIES},
            "history": list(self.history[-10:]),
        }
