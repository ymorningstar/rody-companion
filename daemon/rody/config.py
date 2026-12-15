"""Settings from the environment and an optional `.env` file."""

from __future__ import annotations

import os
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from .errors import ConfigError
from .i18n import normalize_speech_language, normalize_ui_language

DEFAULT_PORT = 7431
ROLE_NAMES = (
    "fast_voice",
    "deep_worker",
    "chat",
    "vision",
    "planner",
    "summariser",
    "council",
)


def _parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, raw = line.partition("=")
        key = key.strip()
        raw = raw.strip()
        if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
            raw = raw[1:-1]
        if key and key not in values:
            values[key] = raw
    return values


def default_data_dir() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "Rody"
    return Path.home() / ".local" / "share" / "rody"


def _bool(value: str | None, default: bool = False) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _split(value: str | None) -> list[str]:
    if not value:
        return []
    return [part.strip() for part in value.split(",") if part.strip()]


@dataclass(slots=True)
class Settings:
    data_dir: Path
    ws_host: str = "127.0.0.1"
    ws_port: int = DEFAULT_PORT
    bus_token: str = ""
    db_path: Path | None = None
    routes: dict[str, list[str]] = field(default_factory=dict)
    daily_requests: int = 0
    daily_tokens: int = 0
    tts_tier: str = "auto"
    tts_voice_ar: str = "ar-EG-ShakirNeural"
    tts_voice_en: str = "en-US-GuyNeural"
    tts_reference: str = ""
    stt_model: str = "small"
    stt_device: str = "auto"
    wake_words: list[str] = field(default_factory=lambda: ["rody", "رودي", "يا رودي"])
    wake_engine: str = "auto"
    trust_yellow: bool = False
    mask_patterns: list[str] = field(default_factory=list)
    typing_cps: int = 40
    proactive: bool = True
    nudge_cooldown_min: int = 10
    dnd: bool = False
    observer_interval_s: float = 2.0
    screen_threshold: int = 6
    sandbox_timeout_s: int = 120
    telegram: bool = False
    #: English is the strict default; Arabic is a first-class alternative.
    ui_language: str = "en"
    speech_language: str = "en"

    def __post_init__(self) -> None:
        if self.db_path is None:
            self.db_path = self.data_dir / "rody.db"

    @property
    def effective_token(self) -> str:
        """A token must always exist; an empty env means "generate one"."""
        return self.bus_token

    @classmethod
    def load(
        cls,
        env: Mapping[str, str] | None = None,
        env_file: Path | None = None,
        data_dir: Path | None = None,
    ) -> Settings:
        environ = dict(os.environ if env is None else env)
        file_values = _parse_env_file(env_file) if env_file else {}
        for key, value in file_values.items():
            environ.setdefault(key, value)

        raw_dir = environ.get("RODY_DATA_DIR", "")
        if raw_dir:
            raw_dir = os.path.expandvars(raw_dir)
            base = Path(raw_dir)
        else:
            base = data_dir or default_data_dir()

        routes: dict[str, list[str]] = {}
        for role in ROLE_NAMES:
            chain = _split(environ.get(f"RODY_ROUTE_{role.upper()}"))
            if chain:
                routes[role] = chain
        # A chat chain doubles as the deep worker unless one is configured.
        if "deep_worker" not in routes and "chat" in routes:
            routes["deep_worker"] = routes["chat"]

        port_raw = environ.get("RODY_WS_PORT", str(DEFAULT_PORT))
        try:
            port = int(port_raw)
        except ValueError as exc:  # pragma: no cover - defensive
            raise ConfigError(f"RODY_WS_PORT must be an integer, got {port_raw!r}") from exc
        if not 0 < port < 65536:
            raise ConfigError(f"RODY_WS_PORT out of range: {port}")

        def num(key: str, default: int) -> int:
            raw = environ.get(key)
            if raw in (None, ""):
                return default
            try:
                return int(raw)
            except ValueError as exc:
                raise ConfigError(f"{key} must be an integer, got {raw!r}") from exc

        token = environ.get("RODY_BUS_TOKEN", "")

        return cls(
            data_dir=base,
            ws_host=environ.get("RODY_WS_HOST", "127.0.0.1"),
            ws_port=port,
            bus_token=token,
            db_path=Path(os.path.expandvars(environ["RODY_DB_PATH"])) if environ.get("RODY_DB_PATH") else None,
            routes=routes,
            daily_requests=num("RODY_DAILY_REQUESTS", 0),
            daily_tokens=num("RODY_DAILY_TOKENS", 0),
            tts_tier=environ.get("RODY_TTS_TIER", "auto"),
            tts_voice_ar=environ.get("RODY_TTS_VOICE_AR", "ar-EG-ShakirNeural"),
            tts_voice_en=environ.get("RODY_TTS_VOICE_EN", "en-US-GuyNeural"),
            tts_reference=environ.get("RODY_TTS_REFERENCE", ""),
            stt_model=environ.get("RODY_STT_MODEL", "small"),
            stt_device=environ.get("RODY_STT_DEVICE", "auto"),
            wake_words=_split(environ.get("RODY_WAKE_WORDS")) or ["rody", "رودي", "يا رودي"],
            wake_engine=environ.get("RODY_WAKE_ENGINE", "auto"),
            trust_yellow=_bool(environ.get("RODY_TRUST_YELLOW")),
            mask_patterns=_split(environ.get("RODY_MASK_WINDOWS")),
            typing_cps=num("RODY_TYPING_CPS", 40),
            proactive=_bool(environ.get("RODY_PROACTIVE"), True),
            nudge_cooldown_min=num("RODY_NUDGE_COOLDOWN_MIN", 10),
            dnd=_bool(environ.get("RODY_DND")),
            observer_interval_s=float(environ.get("RODY_OBSERVER_INTERVAL_S", "2.0") or 2.0),
            screen_threshold=num("RODY_SCREEN_THRESHOLD", 6),
            sandbox_timeout_s=num("RODY_SANDBOX_TIMEOUT_S", 120),
            telegram=_bool(environ.get("RODY_TELEGRAM_ENABLED")),
            ui_language=normalize_ui_language(environ.get("RODY_UI_LANGUAGE", "en")),
            speech_language=normalize_speech_language(environ.get("RODY_SPEECH_LANGUAGE", "en")),
        )

    def new_token(self) -> str:
        self.bus_token = secrets.token_urlsafe(32)
        return self.bus_token

    def ensure_dirs(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        assert self.db_path is not None
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
