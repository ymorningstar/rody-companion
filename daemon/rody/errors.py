"""Rody's error taxonomy.

Every failure a subsystem can raise is one of these, so the bus can map it to a
stable error code and the CLI can print a useful next step instead of a
traceback.
"""

from __future__ import annotations


class RodyError(Exception):
    """Base for every expected Rody failure."""

    code = 5000
    hint = ""

    def __init__(self, message: str, *, hint: str | None = None) -> None:
        super().__init__(message)
        if hint is not None:
            self.hint = hint


class ConfigError(RodyError):
    code = 5001
    hint = "Check your .env against .env.example."


class ProtocolError(RodyError):
    code = 4400


class AuthError(RodyError):
    code = 4401
    hint = "Restart the shell so it receives the daemon's per-launch token."


class VaultError(RodyError):
    code = 5002


class VaultLocked(VaultError):
    code = 5003
    hint = "The master secret is unavailable; Windows Credential Manager or RODY_MASTER_KEY is required."


class VaultTampered(VaultError):
    code = 5004
    hint = "A vault record failed authentication and was not used. Re-add the affected key."


class ProviderError(RodyError):
    code = 5010

    def __init__(
        self,
        message: str,
        *,
        status: int | None = None,
        provider: str = "",
        hint: str | None = None,
    ) -> None:
        super().__init__(message, hint=hint)
        self.status = status
        self.provider = provider


class NoProviderAvailable(ProviderError):
    code = 5011
    hint = "Add a provider key (see `rody providers`) or start a local model."


class BudgetExhausted(RodyError):
    code = 5012
    hint = "Raise RODY_DAILY_REQUESTS / RODY_DAILY_TOKENS or wait for tomorrow."


class CircuitOpen(ProviderError):
    code = 5013
    hint = "This provider is failing; Rody will retry it after its cooldown."


class RiskBlocked(RodyError):
    code = 5020
    hint = "The action is Red-class and needs explicit confirmation."


class PowerStateError(RodyError):
    code = 5021
    hint = "Hibernate can only be exited with Ctrl+Alt+R or the tray toggle."


class EngineUnavailable(RodyError):
    code = 5030
    hint = "Install the optional extra (see `rody doctor`) for this capability."


class McpError(RodyError):
    code = 5040


class SandboxError(RodyError):
    code = 5050
    hint = "Scripts must stay inside the sandbox workspace and fit their limits."


class SkillError(RodyError):
    code = 5060


class ToolNotAllowed(RodyError):
    code = 5070
