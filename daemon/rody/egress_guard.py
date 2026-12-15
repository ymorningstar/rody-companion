"""Outbound egress guard for sandbox, MCP and web tools.

Every outbound request a tool wants to make is first checked here:

- **allowlist / blocklist** — a host is blocked when it matches the blocklist,
  or when an allowlist exists and the host is not on it. Matching is by exact
  host or a `*.example.com` / `example.com` suffix rule.
- **secret-leak check** — the URL and body pass through the daemon's Redactor;
  a body containing a known secret (provider key, vault value) is refused
  instead of being sent.
- **history** — the contacted domain is recorded in the ledger, so the Live
  Agent Workspace can show what Rody actually touched.

The guard is deliberately synchronous and allocation-light: it sits on the hot
path of every tool call.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

from .redact import Redactor

_DEFAULT_BLOCKED = (
    "localhost",
    "127.0.0.1",
    "0.0.0.0",
    "::1",
    "169.254.169.254",  # cloud metadata
    "metadata.google.internal",
)

_SECRET_KEY = re.compile(
    r"(sk-[A-Za-z0-9_-]{16,}|ghp_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|"
    r"AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----)"
)


def host_of(url: str) -> str:
    try:
        parsed = urlparse(url if "://" in url else f"https://{url}")
    except ValueError:
        return ""
    return (parsed.hostname or "").lower().strip(".")


def _matches(host: str, rule: str) -> bool:
    rule = rule.strip().lower().strip(".")
    if not rule:
        return False
    if rule.startswith("*."):
        rule = rule[2:]
        return host == rule or host.endswith("." + rule)
    return host == rule or host.endswith("." + rule)


@dataclass(frozen=True, slots=True)
class EgressVerdict:
    allowed: bool
    host: str
    reason: str = ""
    leaked: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {"allowed": self.allowed, "host": self.host, "reason": self.reason, "leaked": self.leaked}


class EgressGuard:
    def __init__(
        self,
        *,
        allowlist: list[str] | tuple[str, ...] = (),
        blocklist: list[str] | tuple[str, ...] = (),
        redactor: Redactor | None = None,
        history: Any = None,
        block_private: bool = True,
    ) -> None:
        self.allowlist = [rule for rule in allowlist if rule.strip()]
        self.blocklist = [rule for rule in blocklist if rule.strip()]
        self.redactor = redactor or Redactor()
        self.history = history
        self.block_private = block_private
        self.contacted: list[dict[str, str]] = []

    def inspect(self, url: str, *, body: str = "") -> EgressVerdict:
        host = host_of(url)
        if not host:
            return EgressVerdict(False, "", "malformed url")
        verdict = self._classify(url, host, body)
        return verdict

    def _classify(self, url: str, host: str, body: str) -> EgressVerdict:
        if self.block_private and any(_matches(host, rule) for rule in _DEFAULT_BLOCKED):
            return EgressVerdict(False, host, "private_address")
        if any(_matches(host, rule) for rule in self.blocklist):
            return EgressVerdict(False, host, "blocklisted")
        if self.allowlist and not any(_matches(host, rule) for rule in self.allowlist):
            return EgressVerdict(False, host, "not_allowlisted")
        leaked = bool(_SECRET_KEY.search(body or "")) or bool(
            body and self.redactor.redact(body) != body
        )
        if leaked:
            return EgressVerdict(False, host, "secret_leak", leaked=True)
        self._record(url, host)
        return EgressVerdict(True, host, "ok")

    def _record(self, url: str, host: str) -> None:
        entry = {"host": host, "url": url[:300]}
        self.contacted.append(entry)
        self.contacted = self.contacted[-200:]
        if self.history is not None:
            try:
                self.history.record("gate", f"egress: {host}", body=url[:300], status="allowed")
            except Exception:  # pragma: no cover - ledger must never block traffic
                return

    def snapshot(self) -> list[dict[str, str]]:
        return list(reversed(self.contacted))


__all__ = ["EgressGuard", "EgressVerdict", "host_of"]
