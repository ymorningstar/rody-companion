"""Provider gateway: routing, fallback, circuit breaker and budget.

The gateway never talks to the network directly — it asks a :class:`Transport`.
That keeps the same code testable with a fake transport and runnable in CI
without a key.
"""

from __future__ import annotations

import time
from collections.abc import AsyncIterator, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from ..config import Settings
from ..errors import (
    ConfigError,
    NoProviderAvailable,
    ProviderError,
)
from ..redact import Redactor
from .breaker import BreakerPool, CircuitBreaker
from .budget import DailyBudget
from .catalog import BY_ID, ProviderSpec
from .transport import Transport, UrllibTransport

RETRYABLE_STATUSES = frozenset({408, 425, 429, 500, 502, 503, 504, 529})
DEFAULT_MODELS = {
    "pollinations": "openai",
    "ollama": "llama3.2",
    "lmstudio": "local-model",
    "llamacpp": "local-model",
}


@dataclass(frozen=True, slots=True)
class RouteEntry:
    provider_id: str
    model: str

    def spec(self) -> ProviderSpec:
        return BY_ID[self.provider_id]


@dataclass(slots=True)
class Resolved:
    entry: RouteEntry
    spec: ProviderSpec
    credential: str | None
    base_url: str
    url: str
    headers: dict[str, str]
    body_template: dict[str, Any]


@dataclass(slots=True)
class ChatResult:
    text: str
    provider: str
    model: str
    usage_tokens: int
    attempts: int
    latency_ms: float
    finish_reason: str = ""
    route: list[str] = field(default_factory=list)


@dataclass(slots=True)
class StreamChunk:
    text: str
    provider: str
    model: str
    done: bool = False
    usage_tokens: int = 0


def parse_entry(text: str, catalog: Mapping[str, ProviderSpec] = BY_ID) -> RouteEntry:
    text = text.strip()
    if not text:
        raise ConfigError("empty route entry")
    if ":" in text:
        pid, model = text.split(":", 1)
    else:
        pid, model = text, ""
    pid = pid.strip().lower()
    if pid not in catalog:
        raise ConfigError(f"unknown provider {pid!r}")
    if not model:
        model = DEFAULT_MODELS.get(pid, "")
    if not model and pid not in {"ollama", "lmstudio", "llamacpp"}:
        # Some providers have no sensible default; require an explicit model.
        pass
    return RouteEntry(pid, model.strip())


def _headers(spec: ProviderSpec, credential: str | None) -> dict[str, str]:
    headers: dict[str, str] = {}
    if spec.auth == "none" or spec.auth == "oauth":
        return headers
    if spec.auth == "gcp":
        if credential:
            headers["Authorization"] = f"Bearer {credential}"
        return headers
    if spec.auth == "x-api-key":
        if credential:
            headers["x-api-key"] = credential
            headers["anthropic-version"] = "2023-06-01"
        return headers
    if spec.auth == "api-key":
        if credential:
            headers["api-key"] = credential
        return headers
    # bearer
    if credential:
        headers["Authorization"] = f"Bearer {credential}"
    return headers


def _base_url(spec: ProviderSpec, entry: RouteEntry, env: Mapping[str, str], vault: Any = None) -> str:
    override = env.get(f"{spec.id.upper()}_BASE_URL") or env.get(f"{entry.provider_id.upper()}_BASE_URL")
    if override:
        return override.rstrip("/")
    if vault is not None:
        try:
            saved = vault.get(f"provider:{entry.provider_id}:base_url")
        except Exception:  # pragma: no cover - vault read must not block routing
            saved = None
        if saved:
            return saved.rstrip("/")
    if spec.base_url:
        return spec.base_url.rstrip("/")
    # Local servers without a configured base are assumed at their defaults.
    return ""


def _url(spec: ProviderSpec, base: str, model: str) -> str:
    if not base:
        return ""
    if spec.id == "azure_openai":
        version = "2024-10-21"
        return f"{base}/openai/deployments/{model}/chat/completions?api-version={version}"
    if spec.id == "anthropic":
        return f"{base}/messages"
    if spec.id == "ollama" and not base.endswith("/v1"):
        base = base + "/v1"
    if spec.id == "gemini":
        return f"{base.rstrip('/')}/openai/chat/completions"
    return f"{base}/chat/completions"


def _body(spec: ProviderSpec, model: str, messages: list[dict[str, str]], max_tokens: int, temperature: float, stream: bool) -> dict[str, Any]:
    body: dict[str, Any] = {"model": model, "messages": messages, "temperature": temperature}
    if max_tokens and spec.dialect != "anthropic":
        body["max_tokens"] = max_tokens
    if stream:
        body["stream"] = True
    if spec.dialect == "anthropic":
        body.pop("messages", None)
        body["max_tokens"] = max_tokens or 512
        body["messages"] = messages
    return body


def _extract_text(spec: ProviderSpec, data: dict[str, Any] | None) -> tuple[str, int, str]:
    if not data:
        return "", 0, ""
    if spec.dialect == "anthropic":
        pieces = []
        for block in data.get("content", []) or []:
            if isinstance(block, dict) and block.get("type") == "text":
                pieces.append(block.get("text", ""))
        text = "".join(pieces)
        usage = data.get("usage", {}) or {}
        tokens = int(usage.get("input_tokens", 0)) + int(usage.get("output_tokens", 0))
        return text, tokens, data.get("stop_reason", "") or ""
    choices = data.get("choices") or []
    if not choices:
        return "", 0, ""
    choice = choices[0]
    message = choice.get("message") or {}
    content = message.get("content")
    if isinstance(content, list):
        content = "".join(part.get("text", "") for part in content if isinstance(part, dict))
    text = content if isinstance(content, str) else str(content or "")
    usage = data.get("usage", {}) or {}
    tokens = int(usage.get("total_tokens", 0))
    if not tokens:
        tokens = int(usage.get("prompt_tokens", 0)) + int(usage.get("completion_tokens", 0))
    return text, tokens, choice.get("finish_reason", "") or ""


class Gateway:
    def __init__(
        self,
        routes: dict[str, list[str] | list[RouteEntry]] | None = None,
        *,
        settings: Settings | None = None,
        transport: Transport | None = None,
        env: Mapping[str, str] | None = None,
        vault: Any = None,
        budget: DailyBudget | None = None,
        breaker_factory: Callable[[str], CircuitBreaker] | None = None,
        breakers: BreakerPool | None = None,
        redactor: Redactor | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.env = dict(env if env is not None else {})
        self.vault = vault
        self.transport = transport or UrllibTransport()
        self.redactor = redactor or Redactor()
        self.clock = clock
        self.budget = budget
        self._breakers = breakers or BreakerPool(breaker_factory or (lambda pid: CircuitBreaker(name=pid)))
        self.routes: dict[str, list[RouteEntry]] = {}
        raw_routes = (settings.routes if settings is not None else None) if routes is None else routes
        if raw_routes:
            for role, chain in raw_routes.items():
                self.routes[role] = [e if isinstance(e, RouteEntry) else parse_entry(str(e)) for e in chain]
        # Sensible defaults so an unconfigured daemon still has a chain. A
        # configured role never grows siblings it was not given.
        if not self.routes:
            default = [parse_entry("pollinations:openai")]
            self.routes = {"chat": default, "fast_voice": list(default), "deep_worker": list(default)}

    def _chain(self, role: str) -> list[RouteEntry]:
        if self.routes.get(role):
            return self.routes[role]
        if "chat" in self.routes:
            return self.routes["chat"]
        return []

    def _credential(self, entry: RouteEntry) -> str | None:
        if self.vault is not None:
            try:
                value = self.vault.get(f"provider:{entry.provider_id}")
            except Exception:  # pragma: no cover - defensive
                value = None
            if value:
                return value
        spec = entry.spec()
        if spec.env and self.env.get(spec.env):
            return self.env[spec.env]
        return None

    def _resolve(self, entry: RouteEntry) -> Resolved | None:
        spec = entry.spec()
        if not spec.usable:
            return None
        base = _base_url(spec, entry, self.env, vault=self.vault)
        if spec.requires_base and not base:
            return None
        if spec.needs_key and not self._credential(entry):
            return None
        if spec.local and spec.requires_base is False and not base:
            # Local servers with a fixed default still need a base.
            if spec.id == "ollama":
                base = "http://localhost:11434"
            elif spec.id == "lmstudio":
                base = "http://localhost:1234"
            elif spec.id == "llamacpp":
                base = "http://localhost:8080"
        if not base and not spec.local:
            return None
        url = _url(spec, base, entry.model)
        if not url:
            return None
        if not entry.model and not spec.local:
            return None
        cred = self._credential(entry)
        headers = _headers(spec, cred)
        messages_placeholder: list[dict[str, str]] = []
        body = _body(spec, entry.model, messages_placeholder, 0, 0.4, False)
        return Resolved(entry, spec, cred, base, url, headers, body)

    def available_chain(self, role: str) -> list[Resolved]:
        out: list[Resolved] = []
        for entry in self._chain(role):
            resolved = self._resolve(entry)
            if resolved is not None:
                out.append(resolved)
        return out

    def _redact_messages(self, messages: list[dict[str, Any]]) -> list[dict[str, str]]:
        cleaned = self.redactor.redact_obj(messages)
        out: list[dict[str, str]] = []
        for item in cleaned:
            if not isinstance(item, dict):
                continue
            role = str(item.get("role", "user"))
            content = item.get("content", "")
            if isinstance(content, list):
                content = "".join(part.get("text", "") if isinstance(part, dict) else str(part) for part in content)
            out.append({"role": role, "content": str(content)})
        return out

    async def chat(
        self,
        role: str,
        messages: list[dict[str, Any]],
        *,
        max_tokens: int = 512,
        temperature: float = 0.4,
    ) -> ChatResult:
        chain = self.available_chain(role)
        if not chain:
            raise NoProviderAvailable(
                f"no available provider for role {role!r}",
                hint=f"Set one of: {', '.join(e.spec().env or e.spec().id for e in (self._chain(role) or []))}",
            )
        cleaned = self._redact_messages(messages)
        started = self.clock()
        last_error: Exception | None = None
        attempts = 0
        route_names = [f"{r.entry.provider_id}:{r.entry.model}" for r in chain]
        for resolved in chain:
            attempts += 1
            breaker = self._breakers.get(resolved.entry.provider_id)
            if not breaker.allow():
                last_error = ProviderError(
                    f"circuit open for {resolved.entry.provider_id}", provider=resolved.entry.provider_id
                )
                continue
            if self.budget is not None:
                try:
                    self.budget.check()
                except Exception as exc:  # BudgetExhausted
                    raise exc
            body = _body(
                resolved.spec,
                resolved.entry.model,
                cleaned,
                max_tokens,
                temperature,
                False,
            )
            try:
                response = await self.transport.post_json(resolved.url, resolved.headers, body, 30.0)
            except ProviderError as exc:
                breaker.record_failure()
                last_error = exc
                continue
            if response.status == 200:
                text, tokens, finish = _extract_text(resolved.spec, response.data)
                breaker.record_success()
                if self.budget is not None:
                    self.budget.record(requests=1, tokens=tokens)
                self.redactor.add_secret(None)
                return ChatResult(
                    text=text,
                    provider=resolved.entry.provider_id,
                    model=resolved.entry.model,
                    usage_tokens=tokens,
                    attempts=attempts,
                    latency_ms=round((self.clock() - started) * 1000, 1),
                    finish_reason=finish,
                    route=route_names,
                )
            # Non-200: record failure for auth/rate/server, then try next.
            if response.status in (401, 403, 429) or response.status >= 500:
                breaker.record_failure()
            last_error = ProviderError(
                f"{resolved.entry.provider_id} returned {response.status}: {response.text[:200]}",
                status=response.status,
                provider=resolved.entry.provider_id,
            )
        if last_error is not None:
            raise last_error
        raise NoProviderAvailable(f"no available provider for role {role!r}")

    async def stream(
        self,
        role: str,
        messages: list[dict[str, Any]],
        *,
        max_tokens: int = 512,
        temperature: float = 0.4,
    ) -> AsyncIterator[StreamChunk]:
        chain = self.available_chain(role)
        if not chain:
            raise NoProviderAvailable(f"no available provider for role {role!r}")
        cleaned = self._redact_messages(messages)
        for resolved in chain:
            breaker = self._breakers.get(resolved.entry.provider_id)
            if not breaker.allow():
                continue
            body = _body(
                resolved.spec,
                resolved.entry.model,
                cleaned,
                max_tokens,
                temperature,
                True,
            )
            got_any = False
            try:
                async for line in self.transport.stream_lines(resolved.url, resolved.headers, body, 60.0):
                    line = line.strip()
                    if not line or line.startswith(":"):
                        continue
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        yield StreamChunk("", resolved.entry.provider_id, resolved.entry.model, done=True)
                        got_any = True
                        break
                    try:
                        data = __import__("json").loads(payload)
                    except Exception:
                        continue
                    if resolved.spec.dialect == "anthropic":
                        if data.get("type") == "content_block_delta":
                            delta = data.get("delta", {}).get("text", "")
                            if delta:
                                got_any = True
                                yield StreamChunk(delta, resolved.entry.provider_id, resolved.entry.model)
                        elif data.get("type") == "message_stop":
                            yield StreamChunk("", resolved.entry.provider_id, resolved.entry.model, done=True)
                            got_any = True
                            break
                    else:
                        choices = data.get("choices") or []
                        if choices:
                            delta = choices[0].get("delta", {}).get("content")
                            if delta:
                                got_any = True
                                yield StreamChunk(delta, resolved.entry.provider_id, resolved.entry.model)
                        if data.get("usage"):
                            tokens = int(data["usage"].get("total_tokens", 0))
                            yield StreamChunk("", resolved.entry.provider_id, resolved.entry.model, done=True, usage_tokens=tokens)
                            got_any = True
                            break
            except ProviderError:
                breaker.record_failure()
                continue
            breaker.record_success()
            if self.budget is not None and got_any:
                self.budget.record(requests=1, tokens=0)
            return
        raise NoProviderAvailable(f"no provider produced a stream for role {role!r}")

    def set_routes(self, routes: dict[str, list[str]]) -> dict[str, list[str]]:
        """Validate and hot-reload every role chain, resetting breakers."""
        parsed: dict[str, list[RouteEntry]] = {}
        for role, chain in routes.items():
            parsed[role] = [parse_entry(str(item)) for item in chain]
        self.routes = parsed
        self._breakers.reset()
        return {
            role: [f"{entry.provider_id}:{entry.model}" for entry in chain]
            for role, chain in parsed.items()
        }

    def route_strings(self, role: str) -> list[str]:
        return [f"{entry.provider_id}:{entry.model}" for entry in self._chain(role)]

    def describe(self) -> dict[str, Any]:
        return {
            "roles": {role: [f"{e.provider_id}:{e.model}" for e in chain] for role, chain in self.routes.items()},
            "providers_total": len(BY_ID),
            "budget": self.budget.snapshot() if self.budget is not None else None,
            "breakers": self._breakers.snapshot(),
        }
