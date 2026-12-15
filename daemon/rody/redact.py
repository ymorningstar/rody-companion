"""Secret redaction firewall.

Everything that leaves the machine — an LLM request, a log line, a memory row,
a sandbox transcript — passes through here first. Registered vault values are
scrubbed by exact match; well-known key shapes are scrubbed by pattern.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

MASK = "[REDACTED]"

_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("openai", re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_\-]{16,}")),
    ("anthropic", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{20,}")),
    ("github", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}")),
    ("github_pat", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("aws_secret", re.compile(r"(?i)\baws_secret_access_key\s*[=:]\s*[A-Za-z0-9/+=]{20,}")),
    ("google", re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}")),
    ("slack", re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}")),
    ("huggingface", re.compile(r"\bhf_[A-Za-z0-9]{20,}")),
    ("stripe", re.compile(r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}")),
    ("bearer", re.compile(r"(?i)(?<=\bBearer )[A-Za-z0-9\-._~+/]{12,}=*")),
    (
        "private_key",
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
            re.DOTALL,
        ),
    ),
)

#: Assignment-shaped secrets that don't match a known provider pattern.
_ASSIGNMENT = re.compile(
    r"(?i)\b(api[_-]?key|secret|token|password|passwd|client[_-]?secret)\b\s*[=:]\s*[\"']?([A-Za-z0-9\-._~+/]{8,})[\"']?"
)


def _shape_redact(text: str) -> tuple[str, int]:
    count = 0

    def sub(match: re.Match[str]) -> str:
        nonlocal count
        count += 1
        return MASK

    for _name, pattern in _PATTERNS:
        text = pattern.sub(sub, text)

    def sub_assignment(match: re.Match[str]) -> str:
        nonlocal count
        value = match.group(2)
        if value.lower() in {"true", "false", "none", "null"}:
            return match.group(0)
        count += 1
        return f"{match.group(1)}={MASK}"

    text = _ASSIGNMENT.sub(sub_assignment, text)
    return text, count


class Redactor:
    """Stateful redactor: exact registered secrets plus key-shape patterns."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        self._secrets: set[str] = set()
        self.redactions = 0
        for secret in secrets:
            self.add_secret(secret)

    def add_secret(self, secret: str | None) -> None:
        if not secret:
            return
        secret = secret.strip()
        # Tiny strings would redact half the English language; keys are not 5 chars.
        if len(secret) >= 8:
            self._secrets.add(secret)

    def redact(self, text: str) -> str:
        if not text:
            return text
        out = text
        for secret in self._secrets:
            if secret in out:
                self.redactions += out.count(secret)
                out = out.replace(secret, MASK)
        out, count = _shape_redact(out)
        self.redactions += count
        return out

    def redact_obj(self, value: Any) -> Any:
        """Recursively redact strings inside JSON-shaped data."""
        if isinstance(value, str):
            return self.redact(value)
        if isinstance(value, dict):
            return {k: self.redact_obj(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.redact_obj(v) for v in value]
        if isinstance(value, tuple):
            return tuple(self.redact_obj(v) for v in value)
        return value

    def is_secret_line(self, line: str) -> bool:
        """True when a line carries a secret and must never be persisted."""
        if any(secret in line for secret in self._secrets):
            return True
        if any(pattern.search(line) for _name, pattern in _PATTERNS):
            return True
        match = _ASSIGNMENT.search(line)
        if match and match.group(2).lower() not in {"true", "false", "none", "null"}:
            return True
        return False


#: Module-level convenience for call sites that have nothing registered.
_GLOBAL = Redactor()


def redact(text: str) -> str:
    return _GLOBAL.redact(text)


def contains_secret(text: str) -> bool:
    return _GLOBAL.is_secret_line(text)
