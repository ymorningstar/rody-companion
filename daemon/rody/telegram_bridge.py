"""Optional encrypted Telegram control bridge (ships disabled).

Outbound payloads are AES-256-GCM envelopes under a per-device shared key;
inbound commands are allowlisted, chat-scoped and rate-limited. `wake` is
always refused — the bridge can never wake a hibernating companion.
"""

from __future__ import annotations

import base64
import os
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

ALLOWED_COMMANDS = ("status", "scripts", "kill", "cron", "logs", "hibernate", "wake", "approve")


def encrypt_payload(key: bytes, text: str) -> str:
    aes = AESGCM(key)
    nonce = os.urandom(12)
    sealed = aes.encrypt(nonce, text.encode("utf-8"), b"rody-bridge-v1")
    return base64.urlsafe_b64encode(nonce + sealed).decode("ascii")


def decrypt_payload(key: bytes, token: str) -> str:
    raw = base64.urlsafe_b64decode(token.encode("ascii"))
    if len(raw) <= 12:
        raise ValueError("envelope too short")
    nonce, sealed = raw[:12], raw[12:]
    try:
        return AESGCM(key).decrypt(nonce, sealed, b"rody-bridge-v1").decode("utf-8")
    except InvalidTag as exc:
        raise ValueError("bridge envelope failed authentication") from exc


@dataclass(frozen=True, slots=True)
class BridgeCommand:
    name: str
    args: list[str] = field(default_factory=list)


def parse_command(text: str) -> BridgeCommand | None:
    parts = (text or "").strip().split()
    if not parts:
        return None
    name = parts[0].lower()
    if name not in ALLOWED_COMMANDS:
        return None
    return BridgeCommand(name, parts[1:])


class Transport(Protocol):
    async def send_message(self, chat_id: str, text: str) -> bool: ...
    async def get_updates(self, offset: int) -> list[dict[str, Any]]: ...


@dataclass
class TelegramBridge:
    key: bytes
    allowed_chats: set[str]
    transport: Transport
    handlers: dict[str, Callable[[list[str]], Awaitable[str]]]
    rate_limit_s: float = 2.0
    enabled: bool = False
    _last_seen: dict[str, float] = field(default_factory=dict)
    handled: int = 0

    def enable(self, on: bool = True) -> None:
        self.enabled = on

    async def handle_update(self, update: dict[str, Any]) -> str | None:
        if not self.enabled:
            return None
        message = update.get("message") or {}
        chat = message.get("chat") or {}
        chat_id = str(chat.get("id", ""))
        text = str(message.get("text", ""))
        if chat_id not in self.allowed_chats:
            return None
        now = time.monotonic()
        last = self._last_seen.get(chat_id, 0.0)
        if now - last < self.rate_limit_s:
            return None
        self._last_seen[chat_id] = now
        command = parse_command(text)
        if command is None:
            reply = "unknown command"
        elif command.name == "wake":
            reply = "wake refused — use Ctrl+Alt+R or the tray"
        else:
            handler = self.handlers.get(command.name)
            if handler is None:
                reply = f"{command.name}: not available"
            else:
                reply = await handler(command.args)
        self.handled += 1
        await self.transport.send_message(chat_id, encrypt_payload(self.key, reply))
        return reply

    async def poll(self, offset: int = 0) -> int:  # pragma: no cover - network
        updates = await self.transport.get_updates(offset)
        for update in updates:
            await self.handle_update(update)
            offset = max(offset, int(update.get("update_id", 0)) + 1)
        return offset


def decrypt_reply(key: bytes, token: str) -> str:
    return decrypt_payload(key, token)


def encode_command(command: str, *args: str) -> str:
    return " ".join([command, *args]).strip()


__all__ = [
    "ALLOWED_COMMANDS",
    "BridgeCommand",
    "TelegramBridge",
    "decrypt_payload",
    "encode_command",
    "encrypt_payload",
    "parse_command",
]
