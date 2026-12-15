"""Typed view of the attributes and helpers shared by the session mixins.

`RodySession` composes `CoreHandlers`, `AgentHandlers` and `ToolHandlers`. This
declaration-only base gives mypy the shared surface without duplicating state
or creating import cycles.
"""

from __future__ import annotations

import asyncio
from typing import Any, Protocol

from .bus import Envelope


class SessionView(Protocol):
    settings: Any
    config: Any
    gateway: Any
    redactor: Any
    memory: Any
    twin: Any
    extractor: Any
    power: Any
    listening: Any
    observer: Any
    fsm: Any
    history: Any
    registry: Any
    scheduler: Any
    sandbox: Any
    blindfold: Any
    reflex: Any
    co_evolve: Any
    proactive: Any
    skills_dir: Any
    vault: Any
    remote: Any
    night_shift: Any
    self_evolution: Any
    telegram: Any
    telegram_task: Any
    _shadow_browser: Any
    mcp_servers: Any
    egress: Any
    web_search: Any
    filesystem: Any
    orchestrator: Any
    agent_loop: Any
    speaker: Any
    voice: Any
    voice_guard: Any
    vram_gov: Any
    vram_sampler: Any
    alert_queue: Any
    outbox: list[Envelope]
    event_sink: Any
    loop_running: bool
    _shell_attached: bool
    _shell_waiters: dict[str, Any]
    _active_marks: dict[str, Any]
    _active_window: dict[str, Any]
    _gift_day: str
    _council_task: Any
    confirm_event: asyncio.Event
    resume_event: asyncio.Event
    hand_back_event: asyncio.Event

    def emit(self, env: Envelope) -> None:
        ...

    async def handle(self, env: Envelope) -> list[Envelope]:
        ...

    def _power_allows(self, capability: str) -> bool:
        ...

    def ui_language(self) -> str:
        ...

    def speech_language(self) -> str:
        ...

    def speech_language_for_text(self) -> str:
        ...

    def open_vault(self) -> Any:
        ...

    def device_busy(self) -> bool:
        ...

    def emit_card(self, spec: dict[str, Any]) -> None:
        ...

    async def request_shell(
        self, command: str, args: dict[str, Any] | None = None, *, timeout: float = 20.0
    ) -> dict[str, Any]:
        ...

    async def wait_confirmation(self, timeout: float = 120.0) -> bool:
        ...

    def ensure_speaker(self) -> Any:
        ...

    async def speak(self, text: str, persona: str = "rody", mood: str = "neutral") -> bool:
        ...

    def apply_language(self) -> None:
        ...

    def register_webhooks(self) -> None:
        ...

    def night_shift_tick(self) -> dict[str, Any] | None:
        ...

    async def start_telegram(self) -> dict[str, Any]:
        ...

    async def execute_schedule(self, entry: Any, now_ms: int) -> str:
        ...

    async def _m_reflex_run(self, params: dict[str, Any]) -> dict[str, Any]:
        ...

    async def _m_chat_send(self, params: dict[str, Any]) -> dict[str, Any]:
        ...

    async def _m_status(self, params: dict[str, Any]) -> dict[str, Any]:
        ...

    async def _m_observer_observe(self, params: dict[str, Any]) -> dict[str, Any]:
        ...

    async def _m_agent_start(self, params: dict[str, Any]) -> dict[str, Any]:
        ...

    async def _m_agent_observe(self, params: dict[str, Any]) -> dict[str, Any]:
        ...
