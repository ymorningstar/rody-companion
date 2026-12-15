"""Validated live configuration (RODY_CONFIG.json).

Every visual, audio, persona, listening, privacy and automation setting is a
typed field here. The same `update` path is used by the Command Center and by
voice — `"كبر الكورة"` calls exactly what the slider calls.

Two independent language switches ship: `ui_language` (`en` default / `ar`)
drives interface chrome, and `speech_language` (`en` default / `ar-EG` /
`auto`) drives what Rody says and how personas write. The legacy `language`
field is kept in lock-step with `speech_language` so older clients keep working.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import ROLE_NAMES
from .errors import ConfigError
from .i18n import normalize_speech_language, normalize_ui_language
from .storage import atomic_write_json, read_json

log = logging.getLogger(__name__)

THEMES = ("midnight", "ocean", "amber", "mono", "dark", "light")
LANGUAGES = ("ar-EG", "en", "auto")
UI_LANGUAGES = ("en", "ar")
REPLY_OUTPUTS = ("both", "text", "voice")
VOICE_GENDERS = ("auto", "male", "female")

DEFAULT_CONFIG: dict[str, Any] = {
    "orb_size": 60,
    "theme": "midnight",
    "accent": "#38e1ff",
    "opacity": 0.92,
    "ui_language": "en",
    "speech_language": "en",
    "language": "en",
    "reply_output": "both",
    "voice_gender": "auto",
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
    "mcp_servers": "",
    "gift_folders": "",
    "observer_interval_s": 2.0,
    "routes": "{}",
}

#: (min, max, type) for numeric fields.
NUMERIC = {
    "orb_size": (32, 120, int),
    "opacity": (0.35, 1.0, float),
    "humor_dial": (0.0, 1.0, float),
    "observer_interval_s": (0.5, 60.0, float),
}

ENUMS = {
    "theme": THEMES,
    "language": LANGUAGES,
    "ui_language": UI_LANGUAGES,
    "speech_language": LANGUAGES,
    "reply_output": REPLY_OUTPUTS,
    "voice_gender": VOICE_GENDERS,
    "listening_mode": ("ambient", "wake_word", "hibernate"),
    "tts_tier": ("auto", "cloning", "streaming", "online"),
    "blindfold_mode": ("strict", "relaxed"),
}


def _clamp(value: Any, low: float, high: float, cast: Callable[[Any], float] = float) -> float:
    try:
        number = cast(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"value must be a number, got {value!r}") from exc
    return max(low, min(high, number))


def _validate_routes(value: Any) -> str:
    if isinstance(value, str):
        try:
            value = json.loads(value or "{}")
        except ValueError as exc:
            raise ConfigError("routes must be a JSON object") from exc
    if not isinstance(value, dict):
        raise ConfigError("routes must be an object of role -> [provider:model]")
    from .providers.gateway import parse_entry

    cleaned: dict[str, list[str]] = {}
    for role, chain in value.items():
        if role not in ROLE_NAMES:
            raise ConfigError(f"unknown route role {role!r}")
        if not isinstance(chain, (list, tuple)):
            raise ConfigError(f"route chain for {role} must be a list")
        entries: list[str] = []
        for item in chain:
            text = str(item).strip()
            if not text:
                continue
            try:
                parse_entry(text)
            except ConfigError as exc:
                raise ConfigError(f"{role}: {exc}") from exc
            entries.append(text)
        if entries:
            cleaned[role] = entries
    return json.dumps(cleaned, ensure_ascii=False)


def _validate_value(key: str, value: Any) -> Any:
    if key not in DEFAULT_CONFIG:
        raise ConfigError(f"unknown setting {key!r}")
    if key == "routes":
        return _validate_routes(value)
    if key == "ui_language":
        return normalize_ui_language(value)
    if key in {"speech_language", "language"}:
        return normalize_speech_language(value)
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
        raw = read_json(self.path, default=None)
        if isinstance(raw, dict):
            for key, value in raw.items():
                if key in DEFAULT_CONFIG:
                    try:
                        self.data[key] = _validate_value(key, value)
                    except ConfigError:
                        log.debug("ignoring invalid %s=%r in %s", key, value, self.path)
        self._sync_languages(explicit="speech_language")
        return self

    def _sync_languages(self, explicit: str) -> None:
        """Keep `language` and `speech_language` equal to whichever changed."""
        if explicit == "ui_language":
            return
        if explicit == "language":
            self.data["speech_language"] = normalize_speech_language(self.data["language"])
            self.data["language"] = self.data["speech_language"]
        else:
            self.data["language"] = normalize_speech_language(self.data["speech_language"])
            self.data["speech_language"] = self.data["language"]

    def save(self) -> None:
        if not self.path:
            return
        atomic_write_json(self.path, self.data)

    def get(self, key: str) -> Any:
        return self.data.get(key)

    def update(self, key: str, value: Any, *, save: bool = True) -> Any:
        validated = _validate_value(key, value)
        self.data[key] = validated
        if key in {"speech_language", "language"}:
            self._sync_languages(explicit=key)
        if save:
            self.save()
        return validated

    def routing(self) -> dict[str, list[str]]:
        raw = self.data.get("routes", "{}")
        try:
            parsed = json.loads(raw) if isinstance(raw, str) else raw
        except ValueError:
            return {}
        if not isinstance(parsed, dict):
            return {}
        return {
            role: [str(item) for item in chain]
            for role, chain in parsed.items()
            if isinstance(chain, list)
        }

    def set_routing(self, routes: dict[str, list[str]]) -> dict[str, list[str]]:
        self.update("routes", routes)
        return self.routing()

    def bulk_update(self, values: dict[str, Any]) -> dict[str, Any]:
        applied = {}
        for key, value in values.items():
            applied[key] = self.update(key, value, save=False)
        self.save()
        return applied

    # ── language views ─────────────────────────────────────────────────────
    @property
    def ui_language(self) -> str:
        return normalize_ui_language(self.data.get("ui_language", "en"))

    @property
    def speech_language(self) -> str:
        return normalize_speech_language(self.data.get("speech_language", "en"))


_VOICE_SETTINGS = (
    (re.compile(r"(?:كبر|كبّر|زود).{0,6}(?:الكورة|الاورب|orb)|(?:make|grow).{0,10}orb.{0,6}(?:bigger|larger)", re.IGNORECASE), "orb_size", +12),
    (re.compile(r"(?:صغر|صغّر).{0,6}(?:الكورة|الاورب|orb)|(?:make|shrink).{0,10}orb.{0,6}(?:smaller|tiny)", re.IGNORECASE), "orb_size", -12),
    (re.compile(r"ثيم.{0,8}(?:اغمق|أغمق|داكن|غامق)|(?:dark|darker|midnight).{0,8}theme", re.IGNORECASE), "theme", "midnight"),
    (re.compile(r"ثيم.{0,8}(?:فاتح|ابيض|أبيض)|(?:light|white).{0,8}theme", re.IGNORECASE), "theme", "light"),
    (re.compile(r"(?:خليك|خلي).{0,10}بالاسم|only (?:by|on) name|(?:wake|name) word only", re.IGNORECASE), "listening_mode", "wake_word"),
    (re.compile(r"(?:اسمعني|بادر).{0,20}(?:طول|دايما|دايماً)|always listen|ambient mode", re.IGNORECASE), "listening_mode", "ambient"),
    (re.compile(r"(?:وضع|حالة).{0,6}السبات|sleep mode|go to sleep", re.IGNORECASE), "listening_mode", "hibernate"),
    (re.compile(r"(?:تلكلم|اتكلم|كلمني).{0,10}(?:بالعربي|عربي)|speak arabic", re.IGNORECASE), "speech_language", "ar-EG"),
    (re.compile(r"(?:تلكلم|اتكلم|كلمني).{0,10}(?:بالإنجليزي|انجليزي|إنجليزي)|speak english", re.IGNORECASE), "speech_language", "en"),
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
