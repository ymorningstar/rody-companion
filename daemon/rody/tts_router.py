"""Emotion & paralinguistic router for spoken replies.

Personas may return a `mood` plus inline ``[laugh]``/``[chuckle]``/``[sigh]``/
``[gasp]`` markers. This router is engine-aware:

- **cloning (Chatterbox):** markers pass through natively and `mood` becomes
  `exaggeration` / `cfg_weight`.
- **online (edge-tts) and streaming (sherpa-onnx):** markers are always
  stripped — Rody must never pronounce a bracket tag — and `mood` becomes a
  prosody shift plus micro-pause cadence.

The humor dial and the user's stress level keep this calibrated: Rody is
serious when the human is frustrated, and playful only when invited.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

MOODS = ("neutral", "playful", "excited", "empathetic_sad", "puzzled", "serious")
TAG_RE = re.compile(r"\[(?:laugh|chuckle|sigh|gasp)\]", re.IGNORECASE)
DOUBLE_SPACE = re.compile(r"[ \t]{2,}")

_TAG_MOOD_BOOST = {
    "[laugh]": "playful",
    "[chuckle]": "playful",
    "[sigh]": "empathetic_sad",
    "[gasp]": "excited",
}

_CHATTERBOX = {
    "neutral": {"exaggeration": 0.50, "cfg_weight": 0.50},
    "playful": {"exaggeration": 0.78, "cfg_weight": 0.30},
    "excited": {"exaggeration": 0.85, "cfg_weight": 0.30},
    "empathetic_sad": {"exaggeration": 0.35, "cfg_weight": 0.55},
    "puzzled": {"exaggeration": 0.45, "cfg_weight": 0.60},
    "serious": {"exaggeration": 0.40, "cfg_weight": 0.50},
}

#: rate/pitch for SSML-capable engines; percentages are applied to the voice.
_PROSODY = {
    "neutral": {"rate": "+0%", "pitch": "+0Hz", "micro_pause_ms": 40},
    "playful": {"rate": "+6%", "pitch": "+2Hz", "micro_pause_ms": 30},
    "excited": {"rate": "+12%", "pitch": "+4Hz", "micro_pause_ms": 20},
    "empathetic_sad": {"rate": "-12%", "pitch": "-4Hz", "micro_pause_ms": 80},
    "puzzled": {"rate": "-6%", "pitch": "+0Hz", "micro_pause_ms": 120},
    "serious": {"rate": "-3%", "pitch": "-2Hz", "micro_pause_ms": 50},
}


@dataclass(frozen=True, slots=True)
class PreparedSpeech:
    text: str
    mood: str
    tier: str
    params: dict[str, Any] = field(default_factory=dict)

    @property
    def strips_tags(self) -> bool:
        return self.tier != "cloning"


def parse_reply(payload: dict[str, Any] | str) -> tuple[str, str]:
    """Pull ``(spoken_reply, mood)`` out of an LLM reply.

    Accepts the structured form ``{"spoken_reply": ..., "mood": ...}`` or a
    plain string. Unknown moods degrade to neutral rather than failing speech.
    """
    if isinstance(payload, str):
        stripped = payload.strip()
        if stripped.startswith("{"):
            try:
                import json

                return parse_reply(json.loads(stripped))
            except ValueError:
                return payload, "neutral"
        return payload, "neutral"
    if not isinstance(payload, dict):
        return "", "neutral"
    text = payload.get("spoken_reply") or payload.get("text") or ""
    mood = str(payload.get("mood") or "neutral").strip().lower()
    if mood not in MOODS:
        mood = "neutral"
    return str(text), mood


def strip_tags(text: str) -> str:
    cleaned = TAG_RE.sub("", text)
    cleaned = DOUBLE_SPACE.sub(" ", cleaned)
    return cleaned.strip()


def calibrate(mood: str, humor_dial: float, stressed: bool = False) -> str:
    """Clamp the mood to what is appropriate right now.

    Frustration or an emergency forces ``serious`` (``empathetic_sad`` when the
    model explicitly chose it: acknowledgement without jokes). A low humor dial
    downgrades playful/excited to neutral.
    """
    if mood not in MOODS:
        mood = "neutral"
    if stressed:
        return "serious" if mood not in {"empathetic_sad", "serious"} else mood
    dial = max(0.0, min(1.0, humor_dial))
    if mood == "excited" and dial < 0.7:
        return "playful" if dial >= 0.45 else "neutral"
    if mood == "playful" and dial < 0.45:
        return "neutral"
    return mood


def prepare(
    text: str,
    mood: str,
    tier: str,
    *,
    humor_dial: float = 0.5,
    stressed: bool = False,
) -> PreparedSpeech:
    """Normalise a reply for one TTS tier."""
    mood = calibrate(mood or "neutral", humor_dial, stressed)
    if tier == "cloning":
        # Chatterbox understands the markers; keep them.
        spoken = DOUBLE_SPACE.sub(" ", text).strip()
        params = dict(_CHATTERBOX[mood])
    else:
        spoken = strip_tags(text)
        # If the only content was a marker, fall back to a soft neutral sound.
        if not spoken:
            spoken = "..."
        params = dict(_PROSODY[mood])  # type: ignore[arg-type]
    return PreparedSpeech(text=spoken, mood=mood, tier=tier, params=params)


def infer_mood_from_tags(text: str, declared: str = "neutral") -> str:
    """Use the first paralinguistic marker only when mood was left neutral."""
    if declared != "neutral":
        return declared
    for tag, mood in _TAG_MOOD_BOOST.items():
        if tag in text.lower():
            return mood
    return declared
