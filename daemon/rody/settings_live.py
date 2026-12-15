"""Validated live configuration (RODY_CONFIG.json).

Every visual, audio, persona, listening, privacy and automation setting is a
typed field here. The same `update` path is used by the Command Center and by
voice — `"كبر الكورة"` calls exactly what the slider calls.
"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import ConfigError

THEMES = ("midnight", "ocean", "amber", "mono", "dark", "light")
LANGUAGES = ("ar-EG", "en", "auto")


def _clamp(value: Any, low: float, high: float, cast: Callable[[Any], float] = float) -> float:
    try:
        number = cast(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"value must be a number, got {value!r}") from exc
    return max(low, min(high, number))


DEFAULT_CONFIG: dict[str, Any] = {
    "orb_size": 60,
    "theme": "midnight",
    "accent": "#38e1ff",
    "opacity": 0.92,
    "language": "ar-EG",
    "listening_mode": "wake_word",
    "tts_tier": "auto",
    "tts_voice_ar": "ar-EG-ShakirNeural",
    "tts_voice_en": "en-US-GuyNeural",
    "humor_dial": 0.55,
    "proactive": True,
    "dnd": False,
    "blindfold_mode": "strict",
    "trust_yellow": False,
    "night_shift": False,
    "telegram": False,
    "hotkey_ptt": "Ctrl+Shift+Space",
    "hotkey_abort": "Ctrl+Shift+X",
    "hotkey_wake": "Ctrl+Alt+R",
    "show_step_strip": True,
    "ghost_mode": True,
}

#: (min, max, type) for numeric fields.
NUMERIC = {
    "orb_size": (32, 120, int),
    "opacity": (0.35, 1.0, float),
    "humor_dial": (0.0, 1.0, float),
}

ENUMS = {
    "theme": THEMES,
    "language": LANGUAGES,
    "listening_mode": ("ambient", "wake_word", "hibernate"),
    "tts_tier": ("auto", "cloning", "streaming", "online"),
    "blindfold_mode": ("strict", "relaxed"),
}


def _validate_value(key: str, value: Any) -> Any:
    if key not in DEFAULT_CONFIG:
        raise ConfigError(f"unknown setting {key!r}")
    if key in NUMERIC:
        low, high, cast = NUMERIC[key]
        number = _clamp(value, low, high)
        return cast(number)
    if key in ENUMS:
        if value not in ENUMS[key]:
            raise ConfigError(f"{key} must be one of {ENUMS[key]}")
        return value
    default = DEFAULT_CONFIG[key]
    if isinstance(default, bool):
        if isinstance(value, str):
            return value.strip().lower() in {"1", "true", "yes", "on"}
        return bool(value)
    return str(value)


@dataclass
class LiveConfig:
    path: Path | None = None
    data: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_CONFIG))

    def __post_init__(self) -> None:
        self.data = {**DEFAULT_CONFIG, **{k: v for k, v in self.data.items() if k in DEFAULT_CONFIG}}
        if self.path:
            self.load()

    def load(self) -> LiveConfig:
        assert self.path is not None
        if Path(self.path).exists():
            try:
                raw = json.loads(Path(self.path).read_text(encoding="utf-8"))
                for key, value in raw.items():
                    if key in DEFAULT_CONFIG:
                        try:
                            self.data[key] = _validate_value(key, value)
                        except ConfigError:
                            continue
            except (OSError, ValueError):
                pass
        return self

    def save(self) -> None:
        if not self.path:
            return
        path = Path(self.path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)

    def get(self, key: str) -> Any:
        return self.data.get(key)

    def update(self, key: str, value: Any, *, save: bool = True) -> Any:
        validated = _validate_value(key, value)
        self.data[key] = validated
        if save:
            self.save()
        return validated

    def bulk_update(self, values: dict[str, Any]) -> dict[str, Any]:
        applied = {}
        for key, value in values.items():
            applied[key] = self.update(key, value, save=False)
        self.save()
        return applied


_VOICE_SETTINGS = (
    (re.compile(r"(?:كبر|كبّر|زود).{0,6}(?:الكورة|الاورب|orb)", re.IGNORECASE), "orb_size", +12),
    (re.compile(r"(?:صغر|صغّر).{0,6}(?:الكورة|الاورب|orb)", re.IGNORECASE), "orb_size", -12),
    (re.compile(r"ثيم.{0,8}(?:اغمق|أغمق|داكن|غامق)", re.IGNORECASE), "theme", "midnight"),
    (re.compile(r"ثيم.{0,8}(?:فاتح|ابيض|أبيض)", re.IGNORECASE), "theme", "light"),
    (re.compile(r"(?:خليك|خلي).{0,10}بالاسم", re.IGNORECASE), "listening_mode", "wake_word"),
    (re.compile(r"(?:اسمعني|بادر).{0,20}(?:طول|دايما|دايماً)", re.IGNORECASE), "listening_mode", "ambient"),
    (re.compile(r"(?:وضع|حالة).{0,6}السبات", re.IGNORECASE), "listening_mode", "hibernate"),
)


def update_from_voice(config: LiveConfig, text: str) -> dict[str, Any]:
    """Map a spoken styling request onto validated settings."""
    changes: dict[str, Any] = {}
    for pattern, key, delta in _VOICE_SETTINGS:
        if not pattern.search(text):
            continue
        if key == "orb_size":
            changes[key] = _validate_value(key, config.get(key) + delta)
        else:
            changes[key] = _validate_value(key, delta)
    if changes:
        config.bulk_update(changes)
    return changes


def update_setting(config: LiveConfig, key: str, value: Any) -> dict[str, Any]:
    """The `update_rody_setting` tool used by the UI and the model."""
    applied = config.update(key, value)
    return {"key": key, "value": applied, "config": dict(config.data)}
