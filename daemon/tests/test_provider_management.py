from __future__ import annotations

import json

from rody import bus
from rody.config import Settings
from rody.providers.catalog import BY_ID
from rody.providers.discovery import CURATED, discover_models
from rody.providers.gateway import Gateway, parse_entry
from rody.providers.transport import HttpResponse
from rody.server import RodySession
from rody.vault import Vault


def make_session(tmp_path) -> RodySession:
    settings = Settings.load(env={"RODY_DATA_DIR": str(tmp_path)}, data_dir=tmp_path)
    return RodySession(settings=settings, gateway=Gateway(settings=settings))


# ── live discovery parsers ─────────────────────────────────────────────────

async def _discover(provider, fetcher, key="test-key", base=None):
    return await discover_models(provider, key, base, fetcher=fetcher)


async def test_openai_and_anthropic_model_lists_parse():
    calls = []

    def openai(url, headers, timeout):
        calls.append((url, headers))
        return 200, {"data": [{"id": "gpt-4.1"}, {"id": "gpt-4o"}]}, ""

    result = await _discover("openai_api", openai)
    assert result["live"] is True
    assert [item["id"] for item in result["models"]][:2] == ["gpt-4.1", "gpt-4o"]
    assert result["models"][0]["source"] == "live"
    assert calls[0][0].endswith("/v1/models")
    assert calls[0][1]["Authorization"] == "Bearer test-key"

    def anthropic(url, headers, timeout):
        assert url.endswith("/v1/models")
        assert headers["x-api-key"] == "test-key"
        return 200, {"data": [{"id": "claude-opus-5-5", "display_name": "Opus 5.5"}]}, ""

    result = await _discover("anthropic", anthropic)
    assert result["live"] is True
    assert result["models"][0]["label"] == "Opus 5.5"


async def test_gemini_native_models_are_filtered_and_stripped():
    def fetcher(url, headers, timeout):
        assert "generativelanguage.googleapis.com" in url
        assert "key=test-key" in url
        return 200, {
            "models": [
                {"name": "models/gemini-2.5-pro", "displayName": "Gemini 2.5 Pro", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/text-embedding-004", "supportedGenerationMethods": ["embedContent"]},
            ]
        }, ""

    result = await _discover("gemini", fetcher)
    assert result["live"] is True
    live_models = [item for item in result["models"] if item["source"] == "live"]
    assert [item["id"] for item in live_models] == ["gemini-2.5-pro"]
    assert result["models"][0]["label"] == "Gemini 2.5 Pro"
    assert "gemini-2.5-flash" in {item["id"] for item in result["models"]}


async def test_ollama_tags_and_pollinations_lists_parse():
    def ollama(url, headers, timeout):
        assert url.endswith("/api/tags")
        return 200, {"models": [{"name": "llama3.2"}, {"name": "qwen2.5"}]}, ""

    result = await _discover("ollama", ollama, key=None)
    assert result["live"] is True
    assert [item["id"] for item in result["models"]][:2] == ["llama3.2", "qwen2.5"]

    def pollinations(url, headers, timeout):
        assert url == "https://text.pollinations.ai/models"
        return 200, ["openai", {"name": "mistral", "description": "Mistral"}], ""

    result = await _discover("pollinations", pollinations, key=None)
    assert result["live"] is True
    assert {"openai", "mistral"} <= {item["id"] for item in result["models"]}


async def test_discovery_degrades_gracefully_on_404_and_missing_key():
    def not_found(url, headers, timeout):
        return 404, None, "no models endpoint"

    result = await _discover("deepseek", not_found)
    assert result["live"] is False
    assert "does not publish" in result["error"]
    assert {item["id"] for item in result["models"]} == set(CURATED["deepseek"])

    called = []

    def should_not_run(url, headers, timeout):
        called.append(url)
        return 200, {"data": []}, ""

    result = await _discover("openai_api", should_not_run, key=None)
    assert result["live"] is False and "API key" in result["error"]
    assert called == []


async def test_custom_provider_requires_a_base_url():
    result = await _discover("custom", lambda *args: (200, {"data": []}, ""), key="k", base=None)
    assert result["live"] is False and "base URL" in result["error"]


# ── catalog + key/base management ─────────────────────────────────────────

async def test_providers_list_returns_all_64_with_hints(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-live-test-1234")
    session = make_session(tmp_path)
    reply = await session.handle(bus.request("providers.list", {}, id="1"))
    payload = reply[0].payload["payload"]
    assert payload["count"] == 64
    by_id = {row["id"]: row for row in payload["providers"]}
    assert set(by_id) == set(BY_ID)
    assert by_id["openai_api"]["connected"] is True
    assert by_id["openai_api"]["masked_hint"] == "sk-l…1234"
    assert by_id["pollinations"]["masked_hint"] == "No key needed"
    assert by_id["ollama"]["local"] is True


async def test_provider_set_key_persists_key_and_custom_base(tmp_path):
    session = make_session(tmp_path)
    session.vault = Vault(tmp_path / "vault.json", b"master", iterations=1_000)
    session.gateway.vault = session.vault

    reply = await session.handle(
        bus.request("provider.set_key", {"provider": "groq", "key": "gsk-test-value"}, id="1")
    )
    assert reply[0].payload["payload"]["saved"] is True
    assert session.vault.get("provider:groq") == "gsk-test-value"

    reply = await session.handle(
        bus.request(
            "provider.set_key",
            {"provider": "ollama", "base_url": "http://127.0.0.1:9999"},
            id="2",
        )
    )
    assert reply[0].kind == "result"
    assert session.vault.get("provider:ollama:base_url") == "http://127.0.0.1:9999"
    resolved = session.gateway._resolve(parse_entry("ollama:llama3.2"))
    assert resolved is not None and resolved.base_url == "http://127.0.0.1:9999"


async def test_provider_models_rpc_uses_saved_key(tmp_path, monkeypatch):
    session = make_session(tmp_path)

    async def fake(provider, key=None, base_url=None):
        return {"models": [{"id": "m1", "label": "M1", "source": "live"}], "live": True, "error": None}

    monkeypatch.setattr("rody.server_handlers.discover_models", fake)
    reply = await session.handle(bus.request("providers.models", {"provider": "openai_api", "key": "sk"}, id="1"))
    payload = reply[0].payload["payload"]
    assert payload["provider"] == "openai_api" and payload["live"] is True
    assert payload["models"][0]["id"] == "m1"


# ── routing persistence + hot reload ──────────────────────────────────────

async def test_routes_set_persists_hot_reloads_and_resets_breakers(tmp_path):
    session = make_session(tmp_path)
    session.gateway._breakers.get("pollinations").record_failure()

    reply = await session.handle(
        bus.request(
            "routes.set",
            {"apply_all_chain": ["pollinations:openai", "ollama:llama3.2"]},
            id="1",
        )
    )
    payload = reply[0].payload["payload"]
    assert payload["saved"] is True
    assert payload["routes"]["vision"] == ["pollinations:openai", "ollama:llama3.2"]
    assert payload["routes"]["planner"] == ["pollinations:openai", "ollama:llama3.2"]
    assert session.gateway._breakers.snapshot() == []

    stored = json.loads((tmp_path / "RODY_CONFIG.json").read_text(encoding="utf-8"))
    assert json.loads(stored["routes"])["council"] == ["pollinations:openai", "ollama:llama3.2"]

    got = await session.handle(bus.request("routes.get", {}, id="2"))
    routes = got[0].payload["payload"]["routes"]
    assert set(routes) == {"chat", "fast_voice", "deep_worker", "vision", "planner", "summariser", "council"}

    bad = await session.handle(bus.request("routes.set", {"routes": {"chat": ["nope:x"]}}, id="3"))
    assert bad[0].kind == "error"


# ── real failover ─────────────────────────────────────────────────────────

class FlakyTransport:
    def __init__(self):
        self.urls: list[str] = []

    async def post_json(self, url, headers, body, timeout=30.0):
        self.urls.append(url)
        if "groq" in url:
            return HttpResponse(429, None, "rate limited", {})
        return HttpResponse(
            200,
            {
                "choices": [{"message": {"content": "fallback answer"}, "finish_reason": "stop"}],
                "usage": {"total_tokens": 5},
            },
            "ok",
            {},
        )

    async def stream_lines(self, url, headers, body, timeout=60.0):  # pragma: no cover
        yield ""


async def test_gateway_fails_over_from_429_to_the_next_provider():
    transport = FlakyTransport()
    gateway = Gateway(
        routes={"chat": ["groq:llama-3.3-70b-versatile", "ollama:llama3.2"]},
        transport=transport,
        env={"GROQ_API_KEY": "k"},
    )
    result = await gateway.chat("chat", [{"role": "user", "content": "hi"}])
    assert result.text == "fallback answer"
    assert result.provider == "ollama"
    assert len(transport.urls) == 2
    assert "groq" in transport.urls[0]
