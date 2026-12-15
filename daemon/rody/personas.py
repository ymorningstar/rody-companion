"""Personas: the crew Rody can speak as.

Three ship by default — Rody (fast Egyptian co-pilot), Ahmed (calm security
and architecture reviewer) and Nour (creative strategist) — and users add their
own in the Persona Studio. Each persona owns a voice configuration for every
TTS tier, so the same personality sounds the same offline and online.
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

ID_RE = re.compile(r"^[a-z][a-z0-9_-]{1,30}$")
COLORS = ("#38e1ff", "#ffb45c", "#c084fc", "#7ef2a8", "#ff7a90", "#f4e285")


@dataclass
class Persona:
    id: str
    name: str
    gender: str = "neutral"
    role_specialty: str = ""
    personality_prompt: str = ""
    dialect_style: str = "Egyptian Arabic, code-switching English"
    color: str = "#38e1ff"
    humor_dial: float = 0.5
    voice: dict[str, Any] = field(default_factory=dict)

    def voice_for(self, tier: str) -> dict[str, Any]:
        if tier in self.voice:
            return dict(self.voice[tier])
        # Fall back to any configured tier so a missing one never crashes speech.
        for candidate in ("online", "streaming", "cloning"):
            if candidate in self.voice:
                return dict(self.voice[candidate])
        return {}

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


DEFAULT_PERSONAS: tuple[Persona, ...] = (
    Persona(
        id="rody",
        name="Rody",
        gender="male",
        role_specialty="fast, witty Egyptian co-pilot",
        personality_prompt=(
            "You are Rody: quick, warm, Egyptian. Short spoken answers, light humour "
            "when the user is relaxed, zero jokes when they are frustrated."
        ),
        color="#38e1ff",
        humor_dial=0.75,
        voice={
            "online": {"voice": "ar-EG-ShakirNeural", "pitch": "+0Hz"},
            "streaming": {"voice": "ar_EG_rody", "speed": 1.05},
            "cloning": {"reference": "voices/rody.wav"},
        },
    ),
    Persona(
        id="ahmed",
        name="Ahmed",
        gender="male",
        role_specialty="calm security and architecture reviewer",
        personality_prompt=(
            "You are Ahmed. Calm, precise, security-minded. You review plans, name "
            "risks plainly, and prefer the boring safe option."
        ),
        color="#ffb45c",
        humor_dial=0.25,
        voice={
            "online": {"voice": "ar-EG-ShakirNeural", "pitch": "-3Hz"},
            "streaming": {"voice": "ar_EG_ahmed", "speed": 0.95},
            "cloning": {"reference": "voices/ahmed.wav"},
        },
    ),
    Persona(
        id="nour",
        name="Nour",
        gender="female",
        role_specialty="creative strategist",
        personality_prompt=(
            "You are Nour. Curious and inventive. You offer two or three concrete "
            "ideas and one wildcard, then ask which direction feels right."
        ),
        color="#c084fc",
        humor_dial=0.6,
        voice={
            "online": {"voice": "ar-EG-SalmaNeural", "pitch": "+2Hz"},
            "streaming": {"voice": "ar_EG_nour", "speed": 1.02},
            "cloning": {"reference": "voices/nour.wav"},
        },
    ),
)


class PersonaRegistry:
    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path else None
        self._personas: dict[str, Persona] = {}
        self._load()

    def _load(self) -> None:
        if self.path and self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
                for raw in data.get("personas", []):
                    persona = _persona_from(raw)
                    self._personas[persona.id] = persona
            except (OSError, ValueError, TypeError):
                self._personas = {}
        if not self._personas:
            for persona in DEFAULT_PERSONAS:
                self._personas[persona.id] = Persona(**persona.as_dict())

    def save(self) -> None:
        if not self.path:
            return
        payload = {"personas": [p.as_dict() for p in self._personas.values()]}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def list(self) -> list[Persona]:
        return list(self._personas.values())

    def get(self, persona_id: str) -> Persona:
        try:
            return self._personas[persona_id]
        except KeyError:
            raise KeyError(f"unknown persona {persona_id!r}") from None

    def add(self, persona: Persona) -> Persona:
        _validate(persona)
        if persona.id in self._personas:
            raise ValueError(f"persona {persona.id!r} already exists")
        self._personas[persona.id] = persona
        self.save()
        return persona

    def update(self, persona_id: str, **fields: Any) -> Persona:
        persona = self.get(persona_id)
        for key, value in fields.items():
            if not hasattr(persona, key):
                raise KeyError(f"unknown persona field {key!r}")
            setattr(persona, key, value)
        _validate(persona)
        self.save()
        return persona

    def delete(self, persona_id: str) -> bool:
        if persona_id in {"rody", "ahmed", "nour"}:
            raise ValueError("the default crew cannot be deleted — edit it instead")
        existed = self._personas.pop(persona_id, None) is not None
        if existed:
            self.save()
        return existed

    def voice_for(self, persona_id: str, tier: str) -> dict[str, Any]:
        return self.get(persona_id).voice_for(tier)


def _persona_from(raw: dict[str, Any]) -> Persona:
    voice = raw.get("voice") or {}
    return Persona(
        id=str(raw.get("id", "")),
        name=str(raw.get("name", "")),
        gender=str(raw.get("gender", "neutral")),
        role_specialty=str(raw.get("role_specialty", "")),
        personality_prompt=str(raw.get("personality_prompt", "")),
        dialect_style=str(raw.get("dialect_style", "")),
        color=str(raw.get("color", COLORS[0])),
        humor_dial=float(raw.get("humor_dial", 0.5)),
        voice=voice,
    )


def _validate(persona: Persona) -> None:
    if not ID_RE.match(persona.id):
        raise ValueError("persona ids are lowercase slugs: a-z, 0-9, -, _")
    if not persona.name.strip():
        raise ValueError("a persona needs a name")
    if not persona.personality_prompt.strip():
        raise ValueError("a persona needs a personality prompt")
    persona.humor_dial = max(0.0, min(1.0, float(persona.humor_dial)))
    if not persona.color.startswith("#") or len(persona.color) != 7:
        persona.color = COLORS[0]


def new_persona(name: str, *, role: str = "", prompt: str = "") -> Persona:
    slug = re.sub(r"[^a-z0-9_-]+", "-", name.lower()).strip("-") or "persona"
    return Persona(
        id=slug,
        name=name.strip(),
        role_specialty=role,
        personality_prompt=prompt or f"You are {name.strip()}. Speak in your own distinct voice.",
        color=COLORS[len(slug) % len(COLORS)],
    )
