"""AES-256-GCM credential vault.

Records are individually authenticated with the record name as associated data,
so a ciphertext cannot be moved from one key slot to another. The master secret
is derived with PBKDF2-SHA256 (600 000 iterations) from a machine secret that
never lives in the vault file.
"""

from __future__ import annotations

import base64
import contextlib
import json
import os
import secrets
from collections.abc import Iterator
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from .errors import VaultError, VaultLocked, VaultTampered

DEFAULT_ITERATIONS = 600_000
NONCE_BYTES = 12
FORMAT_VERSION = 1


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def _unb64(text: str) -> bytes:
    return base64.b64decode(text.encode("ascii"), validate=True)


class Vault:
    def __init__(self, path: Path | str, master: bytes, iterations: int = DEFAULT_ITERATIONS) -> None:
        if not master:
            raise VaultLocked("empty master secret")
        self.path = Path(path)
        self._master = master
        self._iterations = iterations
        self._salt: bytes = b""
        self._records: dict[str, dict[str, str]] = {}
        self._key: bytes = b""
        self._load()

    # ── persistence ────────────────────────────────────────────────────────
    def _load(self) -> None:
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise VaultError(f"vault file is unreadable: {exc}") from exc
            if data.get("version") != FORMAT_VERSION:
                raise VaultError(f"unsupported vault version {data.get('version')!r}")
            kdf = data.get("kdf", {})
            self._salt = _unb64(kdf["salt"])
            self._iterations = int(kdf.get("iterations", self._iterations))
            self._records = dict(data.get("records", {}))
        else:
            self._salt = secrets.token_bytes(16)
            self._records = {}
        self._key = self._derive()

    def _derive(self) -> bytes:
        kdf = PBKDF2HMAC(algorithm=SHA256(), length=32, salt=self._salt, iterations=self._iterations)
        return kdf.derive(self._master)

    def _persist(self) -> None:
        payload = {
            "version": FORMAT_VERSION,
            "cipher": "aes-256-gcm",
            "kdf": {
                "algorithm": "pbkdf2-sha256",
                "iterations": self._iterations,
                "salt": _b64(self._salt),
            },
            "records": self._records,
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, indent=1), encoding="utf-8")
        with contextlib.suppress(OSError):  # pragma: no cover - Windows ACL semantics differ
            os.chmod(tmp, 0o600)
        os.replace(tmp, self.path)

    @staticmethod
    def _aad(name: str) -> bytes:
        return f"rody-vault-v1|{name}".encode()

    # ── API ────────────────────────────────────────────────────────────────
    def set(self, name: str, secret: str) -> None:
        if not name or not secret:
            raise VaultError("vault records need a name and a value")
        nonce = secrets.token_bytes(NONCE_BYTES)
        ciphertext = AESGCM(self._key).encrypt(nonce, secret.encode("utf-8"), self._aad(name))
        self._records[name] = {"nonce": _b64(nonce), "ciphertext": _b64(ciphertext)}
        self._persist()

    def get(self, name: str) -> str | None:
        record = self._records.get(name)
        if record is None:
            return None
        try:
            nonce = _unb64(record["nonce"])
            ciphertext = _unb64(record["ciphertext"])
            plain = AESGCM(self._key).decrypt(nonce, ciphertext, self._aad(name))
        except (InvalidTag, KeyError, ValueError) as exc:
            raise VaultTampered(f"vault record {name!r} failed authentication") from exc
        return plain.decode("utf-8")

    def delete(self, name: str) -> bool:
        existed = self._records.pop(name, None) is not None
        if existed:
            self._persist()
        return existed

    def names(self) -> list[str]:
        return sorted(self._records)

    def __contains__(self, name: str) -> bool:
        return name in self._records

    def __iter__(self) -> Iterator[str]:
        return iter(self.names())

    def secrets(self) -> list[str]:
        """Every plaintext value, for registering with the redactor at boot."""
        out: list[str] = []
        for name in self.names():
            try:
                value = self.get(name)
            except VaultTampered:
                continue
            if value:
                out.append(value)
        return out
