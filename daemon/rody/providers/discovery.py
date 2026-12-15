"""Live model discovery for the provider catalog.

Every provider is optional and every endpoint is different: OpenAI-compatible
servers expose `/models`, Anthropic uses `/v1/models`, Gemini has a native list
and an OpenAI-compatible one, Ollama uses `/api/tags`, and Pollinations exposes
a plain list. Discovery never crashes the daemon: when an endpoint does not
support listing (Azure deployments, Cloudflare, custom proxies, offline boxes)
we return curated suggestions plus a human error and let the UI accept any
typed model ID.

The fetcher is injectable so the whole matrix is unit-tested without network.
"""

from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any
from urllib.parse import urlparse

from ..net import no_proxy_opener
from .catalog import BY_ID, ProviderSpec
from .gateway import _headers

Fetcher = Callable[[str, dict[str, str], float], tuple[int, Any, str]]

#: Sensible model IDs for providers whose list endpoint is missing or unstable.
CURATED: dict[str, tuple[str, ...]] = {
    "openai_api": ("gpt-4.1", "gpt-4o", "gpt-4o-mini", "o4-mini"),
    "anthropic": ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"),
    "gemini": ("gemini-2.5-pro", "gemini-2.5-flash", "gemini-2.0-flash"),
    "groq": ("llama-3.3-70b-versatile", "llama-3.1-8b-instant", "deepseek-r1-distill-llama-70b"),
    "pollinations": ("openai", "mistral", "llama", "deepseek"),
    "ollama": ("llama3.2", "qwen2.5", "mistral", "deepseek-r1"),
    "lmstudio": ("local-model",),
    "llamacpp": ("local-model",),
    "open_router": ("anthropic/claude-sonnet-5-5", "meta-llama/llama-3.3-70b-instruct", "deepseek/deepseek-chat"),
    "deepseek": ("deepseek-chat", "deepseek-reasoner"),
    "mistral": ("mistral-large-latest", "mistral-small-latest"),
    "mistral_codestral": ("codestral-latest",),
    "xai": ("grok-4", "grok-3", "grok-3-mini"),
    "cerebras": ("llama-3.3-70b", "llama3.1-8b"),
    "together": ("meta-llama/Llama-3.3-70B-Instruct-Turbo", "deepseek-ai/DeepSeek-R1"),
    "fireworks": ("accounts/fireworks/models/llama-v3p3-70b-instruct",),
    "nvidia_nim": ("meta/llama-3.3-70b-instruct", "deepseek-ai/deepseek-r1"),
    "github_models": ("openai/gpt-4.1", "meta/llama-3.3-70b-instruct"),
    "ollama_cloud": ("qwen3-coder", "gpt-oss:120b"),
    "zai": ("glm-4.6", "glm-4.5-air"),
    "zai_api": ("glm-4.6", "glm-4.5-air"),
    "qwencloud_coding": ("qwen3-coder-plus", "qwen3-max"),
    "huggingface": ("meta-llama/Llama-3.3-70B-Instruct", "Qwen/Qwen2.5-72B-Instruct"),
    "vercel": ("anthropic/claude-sonnet-5-5", "openai/gpt-4.1"),
    "bedrock": ("anthropic.claude-sonnet-5-5", "meta.llama3-3-70b-instruct-v1:0"),
    "cohere": ("command-r-plus", "command-r"),
    "sambanova": ("Meta-Llama-3.3-70B-Instruct",),
    "nebius": ("meta-llama/Llama-3.3-70B-Instruct",),
}

def _rows(provider: str, items: list[tuple[str, str]], source: str) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for model_id, label in items:
        model_id = model_id.strip()
        if not model_id or model_id in seen:
            continue
        seen.add(model_id)
        out.append({"id": model_id, "label": label.strip() or model_id, "source": source})
    return out


def _curated(provider: str) -> list[dict[str, str]]:
    return _rows(provider, [(model, model) for model in CURATED.get(provider, ())], "curated")


def _parse(provider: str, spec: ProviderSpec, data: Any) -> list[tuple[str, str]]:
    if isinstance(data, list):
        items: list[tuple[str, str]] = []
        for item in data:
            if isinstance(item, str):
                items.append((item, item))
            elif isinstance(item, dict):
                model_id = str(item.get("id") or item.get("name") or item.get("model") or "")
                label = str(item.get("display_name") or item.get("description") or model_id)
                if model_id:
                    items.append((model_id, label))
        return items
    if not isinstance(data, dict):
        return []
    if isinstance(data.get("data"), list):  # OpenAI-compatible / Anthropic
        items = []
        for item in data["data"]:
            if not isinstance(item, dict):
                continue
            model_id = str(item.get("id") or item.get("name") or "")
            label = str(item.get("display_name") or item.get("displayName") or model_id)
            if model_id:
                items.append((model_id, label))
        return items
    if isinstance(data.get("models"), list):  # Gemini / Ollama
        items = []
        for item in data["models"]:
            if not isinstance(item, dict):
                continue
            methods = item.get("supportedGenerationMethods") or item.get("supported_generation_methods")
            if methods and "generateContent" not in methods and "generate_content" not in methods:
                continue
            raw = str(item.get("name") or item.get("model") or item.get("id") or "")
            model_id = raw.removeprefix("models/")
            label = str(item.get("displayName") or item.get("display_name") or model_id)
            if model_id:
                items.append((model_id, label))
        return items
    if isinstance(data.get("choices"), list):  # some gateways return chat echoes
        return []
    return []


def _default_fetch(url: str, headers: dict[str, str], timeout: float) -> tuple[int, Any, str]:
    request = urllib.request.Request(url, headers={"Accept": "application/json", **headers}, method="GET")
    host = (urlparse(url).hostname or "").lower()
    opener = no_proxy_opener() if host in {"127.0.0.1", "localhost", "::1"} else urllib.request.build_opener()
    try:
        with opener.open(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, None, exc.read().decode("utf-8", "replace")[:400]
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise RuntimeError(f"network error: {reason}") from exc
    text = raw.decode("utf-8", "replace")
    try:
        parsed = json.loads(text) if text.strip() else None
    except ValueError:
        parsed = None
    return 200, parsed, text[:400]


def _error_for(status: int) -> str:
    if status in (401, 403):
        return f"The provider rejected the credentials (HTTP {status}). Check the key."
    if status == 404:
        return "This endpoint does not publish a model list. Type a model ID manually."
    if status == 429:
        return "The provider is rate-limiting model discovery (HTTP 429). Try again shortly."
    if status >= 500:
        return f"The provider is having trouble (HTTP {status}). Type a model ID manually."
    return f"Model discovery failed (HTTP {status}). Type a model ID manually."


def _discover_sync(
    provider_id: str,
    key: str | None,
    base_url: str | None,
    fetcher: Fetcher,
    timeout: float,
) -> dict[str, Any]:
    spec = BY_ID.get(provider_id)
    if spec is None:
        return {"models": [], "live": False, "error": f"Unknown provider {provider_id!r}."}
    curated = _curated(provider_id)
    if spec.needs_key and not key:
        return {"models": curated, "live": False, "error": "This provider needs an API key."}
    base = (base_url or spec.base_url).rstrip("/")
    if spec.requires_base and not base:
        return {"models": curated, "live": False, "error": "Set the base URL first (this provider is account-scoped)."}
    headers = _headers(spec, key)
    candidates = _model_urls(spec, base, key)
    last_error = ""
    for url in candidates:
        try:
            status, data, _text = fetcher(url, headers, timeout)
        except Exception as exc:  # discovery never crashes the daemon
            last_error = f"Discovery failed: {exc}"
            continue
        if status != 200:
            last_error = _error_for(status)
            continue
        parsed = _parse(provider_id, spec, data)
        if not parsed:
            last_error = "No chat models were returned. Type a model ID manually."
            continue
        live = _rows(provider_id, parsed, "live")
        known = {item["id"] for item in live}
        live.extend(item for item in curated if item["id"] not in known)
        return {"models": live, "live": True, "error": None}
    return {"models": curated, "live": False, "error": last_error or "No model list is available."}


def _model_urls(spec: ProviderSpec, base: str, key: str | None) -> list[str]:
    provider = spec.id
    if provider == "pollinations":
        return ["https://text.pollinations.ai/models"]
    if provider == "gemini":
        if "generativelanguage.googleapis.com" in base:
            root = "https://generativelanguage.googleapis.com/v1beta"
        else:
            root = base
        urls = [f"{root}/models?key={key}" if key else f"{root}/models"]
        urls.append(f"{root}/openai/models")
        return urls
    if provider == "ollama":
        root = base[:-3] if base.endswith("/v1") else base
        return [f"{root}/api/tags", f"{root}/v1/models", f"{root}/models"]
    if provider == "anthropic":
        return [f"{base}/models"]
    if provider == "azure_openai":
        return [f"{base}/openai/models?api-version=2024-10-21", f"{base}/models?api-version=2024-10-21"]
    return [f"{base}/models"]


async def discover_models(
    provider_id: str,
    key: str | None = None,
    base_url: str | None = None,
    *,
    fetcher: Fetcher | None = None,
    timeout: float = 8.0,
) -> dict[str, Any]:
    """Return `{models, live, error}` for one provider, never raising."""
    fetch = fetcher or _default_fetch
    return await asyncio.to_thread(_discover_sync, provider_id, key, base_url, fetch, timeout)


__all__ = ["CURATED", "discover_models"]
