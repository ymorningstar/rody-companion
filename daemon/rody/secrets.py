"""Master-secret acquisition.

Order of preference:
1. ``RODY_MASTER_KEY`` (tests, CI, portable installs) — any string, hashed.
2. Windows Credential Manager entry ``rody/master`` — the normal path.
3. A 0600 key file inside the data directory — the fallback when the
   credential store is unavailable, with a warning the caller can surface.
"""

from __future__ import annotations

import contextlib
import ctypes
import hashlib
import os
import secrets
import sys
from dataclasses import dataclass
from pathlib import Path

from .errors import VaultLocked

CRED_TARGET = "rody/master"


@dataclass(slots=True)
class MasterSecret:
    value: bytes
    source: str
    warning: str | None = None


def _hash(raw: str | bytes) -> bytes:
    data = raw.encode("utf-8") if isinstance(raw, str) else raw
    return hashlib.sha256(data).digest()


def _read_windows_credential() -> bytes | None:
    if os.name != "nt":
        return None
    try:
        from ctypes import wintypes

        class CredentialW(ctypes.Structure):
            _fields_ = [
                ("Flags", wintypes.DWORD),
                ("Type", wintypes.DWORD),
                ("TargetName", wintypes.LPWSTR),
                ("Comment", wintypes.LPWSTR),
                ("LastWritten", wintypes.FILETIME),
                ("CredentialBlobSize", wintypes.DWORD),
                ("CredentialBlob", ctypes.POINTER(ctypes.c_byte)),
                ("Persist", wintypes.DWORD),
                ("AttributeCount", wintypes.DWORD),
                ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR),
                ("UserName", wintypes.LPWSTR),
            ]

        advapi = ctypes.WinDLL("advapi32", use_last_error=True)  # type: ignore[attr-defined]
        advapi.CredReadW.argtypes = [
            wintypes.LPCWSTR,
            wintypes.DWORD,
            wintypes.DWORD,
            ctypes.POINTER(ctypes.POINTER(CredentialW)),
        ]
        advapi.CredReadW.restype = wintypes.BOOL
        advapi.CredFree.argtypes = [ctypes.c_void_p]
        advapi.CredFree.restype = None

        ptr = ctypes.POINTER(CredentialW)()
        if not advapi.CredReadW(CRED_TARGET, 1, 0, ctypes.byref(ptr)):
            return None
        try:
            cred = ptr.contents
            size = int(cred.CredentialBlobSize)
            if size <= 0 or not cred.CredentialBlob:
                return None
            return ctypes.string_at(cred.CredentialBlob, size)
        finally:
            advapi.CredFree(ptr)
    except (OSError, AttributeError, ValueError):
        return None


def _write_windows_credential(secret: bytes) -> bool:
    if os.name != "nt":
        return False
    try:
        from ctypes import wintypes

        class CredentialW(ctypes.Structure):
            _fields_ = [
                ("Flags", wintypes.DWORD),
                ("Type", wintypes.DWORD),
                ("TargetName", wintypes.LPWSTR),
                ("Comment", wintypes.LPWSTR),
                ("LastWritten", wintypes.FILETIME),
                ("CredentialBlobSize", wintypes.DWORD),
                ("CredentialBlob", ctypes.POINTER(ctypes.c_byte)),
                ("Persist", wintypes.DWORD),
                ("AttributeCount", wintypes.DWORD),
                ("Attributes", ctypes.c_void_p),
                ("TargetAlias", wintypes.LPWSTR),
                ("UserName", wintypes.LPWSTR),
            ]

        advapi = ctypes.WinDLL("advapi32", use_last_error=True)  # type: ignore[attr-defined]
        advapi.CredWriteW.argtypes = [ctypes.POINTER(CredentialW), wintypes.DWORD]
        advapi.CredWriteW.restype = wintypes.BOOL

        blob = (ctypes.c_byte * len(secret)).from_buffer_copy(secret)
        cred = CredentialW()
        cred.Type = 1  # CRED_TYPE_GENERIC
        cred.TargetName = CRED_TARGET
        cred.Comment = "Rody vault master secret"
        cred.CredentialBlobSize = len(secret)
        cred.CredentialBlob = ctypes.cast(blob, ctypes.POINTER(ctypes.c_byte))
        cred.Persist = 2  # CRED_PERSIST_LOCAL_MACHINE
        cred.UserName = "rody"
        return bool(advapi.CredWriteW(ctypes.byref(cred), 0))
    except (OSError, AttributeError, ValueError):
        return False


def _key_file(data_dir: Path) -> MasterSecret:
    path = data_dir / "master.key"
    data_dir.mkdir(parents=True, exist_ok=True)
    if path.exists():
        raw = path.read_bytes()
        if len(raw) >= 16:
            return MasterSecret(_hash(raw), "keyfile", "vault key is a local file; Credential Manager was unavailable")
    raw = secrets.token_bytes(32)
    path.write_bytes(raw)
    with contextlib.suppress(OSError):  # pragma: no cover
        os.chmod(path, 0o600)
    return MasterSecret(_hash(raw), "keyfile", "vault key is a local file; Credential Manager was unavailable")


def master_secret(data_dir: Path, env: dict[str, str] | None = None) -> MasterSecret:
    """Resolve the master secret, or raise ``VaultLocked``."""
    environ = os.environ if env is None else env
    configured = environ.get("RODY_MASTER_KEY", "").strip()
    if configured:
        return MasterSecret(_hash(configured), "env")

    if os.name == "nt" and sys.platform == "win32":
        existing = _read_windows_credential()
        if existing:
            return MasterSecret(_hash(existing), "credential-manager")
        fresh = secrets.token_bytes(32)
        if _write_windows_credential(fresh):
            return MasterSecret(_hash(fresh), "credential-manager")

    try:
        return _key_file(data_dir)
    except OSError as exc:
        raise VaultLocked(f"no master secret available: {exc}") from exc
