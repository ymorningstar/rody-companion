"""The audible council: personas think in parallel, speak in turn.

Each persona gets an isolated context and answers via the `council` role in
parallel; the speaker then plays the turns sequentially with each persona's own
voice. A voice barge-in interrupts the current speaker and stops further turns.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from .personas import Persona, PersonaRegistry
from .tts_router import parse_reply

EventFn = Callable[[dict[str, Any]], None] | Callable[[dict[str, Any]], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class Turn:
    persona_id: str
    name: str
    text: str
    mood: str
    round: int


def _reply_json(text: str) -> dict[str, Any] | str:
    stripped = text.strip()
    if stripped.startswith("{"):
        try:
            return json.loads(stripped)
        except ValueError:
            return text
    return text


class Council:
    def __init__(self, registry: PersonaRegistry, gateway: Any, speaker: Any | None = None, max_tokens: int = 180) -> None:
        self.registry = registry
        self.gateway = gateway
        self.speaker = speaker
        self.max_tokens = max_tokens
        self.interrupted = False

    def _messages(self, persona: Persona, topic: str, transcript: list[Turn], round_no: int) -> list[dict[str, str]]:
        history = "\n".join(f"{turn.name}: {turn.text}" for turn in transcript) or "(opening round)"
        system = (
            f"{persona.personality_prompt}\n"
            f"Role: {persona.role_specialty}. Dialect: {persona.dialect_style}.\n"
            "Debate the topic with the other personas. Two sentences maximum.\n"
            'Reply as JSON: {"spoken_reply": "...", "mood": "neutral|playful|excited|empathetic_sad|puzzled|serious"}'
        )
        user = f"Topic: {topic}\nRound {round_no}\nSo far:\n{history}\nYour turn."
        return [{"role": "system", "content": system}, {"role": "user", "content": user}]

    async def _emit(self, on_event: EventFn | None, payload: dict[str, Any]) -> None:
        if on_event is None:
            return
        result = on_event(payload)
        if asyncio.iscoroutine(result):
            await result

    async def run(
        self,
        topic: str,
        persona_ids: list[str] | None = None,
        *,
        rounds: int = 1,
        on_event: EventFn | None = None,
    ) -> list[Turn]:
        personas = [self.registry.get(pid) for pid in (persona_ids or [p.id for p in self.registry.list()])]
        council_id = f"c-{uuid.uuid4().hex[:6]}"
        self.interrupted = False
        turns: list[Turn] = []
        await self._emit(
            on_event,
            {"council_id": council_id, "topic": topic, "personas": [p.id for p in personas], "phase": "start"},
        )
        for round_no in range(1, rounds + 1):
            if self.interrupted:
                break
            requests = [self.gateway.chat("council", self._messages(p, topic, turns, round_no), max_tokens=self.max_tokens) for p in personas]
            results = await asyncio.gather(*requests, return_exceptions=True)
            for persona, result in zip(personas, results, strict=True):
                if self.interrupted:
                    break
                if isinstance(result, BaseException):
                    continue
                text, mood = parse_reply(_reply_json(getattr(result, "text", "")))
                if not text.strip():
                    continue
                turn = Turn(persona.id, persona.name, text.strip(), mood, round_no)
                turns.append(turn)
                await self._emit(
                    on_event,
                    {
                        "council_id": council_id,
                        "topic": topic,
                        "personas": [p.id for p in personas],
                        "phase": "turn",
                        "speaker": persona.id,
                        "text": turn.text,
                    },
                )
                if self.speaker is not None:
                    await self.speaker.say(
                        turn.text,
                        persona=persona.id,
                        mood=turn.mood,
                        humor_dial=persona.humor_dial,
                    )
        phase = "interrupted" if self.interrupted else "end"
        await self._emit(
            on_event,
            {"council_id": council_id, "topic": topic, "personas": [p.id for p in personas], "phase": phase},
        )
        return turns

    def barge_in(self) -> None:
        self.interrupted = True
        if self.speaker is not None:
            self.speaker.interrupt()
