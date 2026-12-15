from __future__ import annotations

import json
import pytest

from conftest import EXAMPLES
from rody.config import Settings
from rody.errors import BudgetExhausted, ConfigError, NoProviderAvailable, ProviderError
from rody.providers.breaker import BreakerPool, CircuitBreaker
from rody.providers.budget import DailyBudget
from rody.providers.catalog import BY_ID, PROVIDERS
from rody.providers.gateway import Gateway, RouteEntry, parse_entry
from rody.providers.transport import HttpResponse
from rody.redact import Redactor


class FakeTransport:
    def __init__(self, responses=None, lines=None):
        self.responses = list(responses or [])
        self.lines = list(lines or [])
        self.calls: list[dict] = []

    async def post_json(self, url, headers, body, timeout=30.0):
        self.calls.append({"url": url, "headers": dict(headers), "body": body})
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    async def stream_lines(self, url, headers, body, timeout=60.0):
        for line in self.lines:
            yield line


def ok_json(text="hello", tokens=12):
    return HttpResponse(
        200,
        {
            "choices": [{"message": {"content": text}, "finish_reason": "stop"}],
            "usage": {"total_tokens": tokens},
        },
        "",
    )


@pytest.fixture
def budget(tmp_path):
    return DailyBudget(tmp_path / "budget.json", max_requests=10, max_tokens=1000)


def test_catalog_has_64_unique_providers():
    assert len(PROVIDERS) == 64
    assert len({p.id for p in PROVIDERS}) == 64
    for spec in PROVIDERS:
        assert spec.name
        assert spec.auth in {"bearer", "x-api-key", "api-key", "gcp", "oauth", "none"}
        assert spec.dialect in {"openai", "anthropic"}
        if not spec.local and not spec.requires_base:
            assert spec.base_url, f"{spec.id} needs a base URL"
        if spec.needs_key:
            assert spec.env, f"{spec.id} needs a credential env"


def test_catalog_covers_the_headline_providers():
    expected = {
        "nvidia_nim",
        "open_router",
        "groq",
        "cerebras",
        "sambanova",
        "gemini",
        "huggingface",
        "cloudflare",
        "github_copilot",
        "github_models",
        "pollinations",
        "openai_api",
        "anthropic",
        "vertex",
        "bedrock",
        "azure_openai",
        "xai",
        "deepseek",
        "mistral",
        "cohere",
        "together",
        "deepinfra",
        "fireworks",
        "nebius",
        "novita",
        "alibaba_cloud",
        "qwencloud",
        "kimi",
        "minimax",
        "siliconflow",
        "zai",
        "ollama",
        "lmstudio",
        "llamacpp",
        "custom",
    }
    assert expected <= set(BY_ID)


def test_parse_entry_validation():
    entry = parse_entry("groq:llama-3.3-70b-versatile")
    assert entry == RouteEntry("groq", "llama-3.3-70b-versatile")
    assert parse_entry("pollinations").model == "openai"
    with pytest.raises(ConfigError):
        parse_entry("nope:nothing")
    with pytest.raises(ConfigError):
        parse_entry("  ")


async def test_default_chain_works_without_keys():
    gateway = Gateway(routes={"chat": ["pollinations:openai"]})
    chain = gateway.available_chain("chat")
    assert [r.entry.provider_id for r in chain] == ["pollinations"]
    assert chain[0].url == "https://text.pollinations.ai/openai/chat/completions"


async def test_keyless_provider_is_skipped_when_key_required(tmp_path):
    gateway = Gateway(routes={"chat": ["groq:llama", "pollinations:openai"]}, env={})
    assert [r.entry.provider_id for r in gateway.available_chain("chat")] == ["pollinations"]
    gateway_with_key = Gateway(
        routes={"chat": ["groq:llama", "pollinations:openai"]}, env={"GROQ_API_KEY": "gsk_test"}
    )
    assert [r.entry.provider_id for r in gateway_with_key.available_chain("chat")] == [
        "groq",
        "pollinations",
    ]


async def test_chat_falls_back_after_rate_limit():
    transport = FakeTransport(
        [
            HttpResponse(429, {"error": "slow down"}, "slow down"),
            ok_json("from the second provider", 21),
        ]
    )
    gateway = Gateway(
        routes={"chat": ["groq:a", "cerebras:b"]},
        env={"GROQ_API_KEY": "g", "CEREBRAS_API_KEY": "c"},
        transport=transport,
    )
    result = await gateway.chat("chat", [{"role": "user", "content": "hi"}])
    assert result.text == "from the second provider"
    assert result.provider == "cerebras"
    assert result.attempts == 2
    assert result.usage_tokens == 21
    assert len(transport.calls) == 2


async def test_anthropic_dialect_headers_and_extraction():
    transport = FakeTransport(
        [
            HttpResponse(
                200,
                {
                    "content": [{"type": "text", "text": "أهلاً يا يوسف"}],
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                    "stop_reason": "end_turn",
                },
                "",
            )
        ]
    )
    gateway = Gateway(
        routes={"deep_worker": ["anthropic:claude-sonnet-5-5"]},
        env={"ANTHROPIC_API_KEY": "sk-ant-test"},
        transport=transport,
    )
    result = await gateway.chat("deep_worker", [{"role": "user", "content": "salam"}])
    assert result.text == "أهلاً يا يوسف"
    assert result.usage_tokens == 15
    call = transport.calls[0]
    assert call["url"] == "https://api.anthropic.com/v1/messages"
    assert call["headers"]["x-api-key"] == "sk-ant-test"
    assert call["headers"]["anthropic-version"] == "2023-06-01"


async def test_redaction_scrubs_outbound_messages():
    redactor = Redactor(["my-very-secret-value"])
    transport = FakeTransport([ok_json()])
    gateway = Gateway(
        routes={"chat": ["pollinations:openai"]},
        transport=transport,
        redactor=redactor,
    )
    await gateway.chat(
        "chat",
        [{"role": "user", "content": "the key is my-very-secret-value and sk-abcdefghijklmnop123456"}],
        max_tokens=10,
    )
    body_text = json.dumps(transport.calls[0]["body"], ensure_ascii=False)
    assert "my-very-secret-value" not in body_text
    assert "sk-abcdefghijklmnop123456" not in body_text
    assert "[REDACTED]" in body_text


async def test_breaker_opens_after_five_failures():
    now = [0.0]
    breaker = CircuitBreaker(failure_threshold=5, window_s=60, open_s=120, clock=lambda: now[0])
    transport = FakeTransport([ProviderError("boom") for _ in range(5)] + [ok_json()])
    gateway = Gateway(
        routes={"chat": ["groq:a"]},
        env={"GROQ_API_KEY": "g"},
        transport=transport,
        breakers=BreakerPool(lambda pid: breaker),
    )
    for _ in range(5):
        with pytest.raises(ProviderError):
            await gateway.chat("chat", [{"role": "user", "content": "x"}])
    assert breaker.state == "open"
    with pytest.raises(ProviderError):
        await gateway.chat("chat", [{"role": "user", "content": "x"}])
    # After the cooldown one probe is allowed and succeeds.
    now[0] = 121.0
    result = await gateway.chat("chat", [{"role": "user", "content": "x"}])
    assert result.text == "hello"
    assert breaker.state == "closed"


async def test_budget_exhaustion_stops_before_the_network(tmp_path):
    transport = FakeTransport([ok_json(tokens=5), ok_json(tokens=5)])
    budget = DailyBudget(tmp_path / "budget.json", max_requests=1)
    gateway = Gateway(
        routes={"chat": ["pollinations:openai"]}, transport=transport, budget=budget
    )
    await gateway.chat("chat", [{"role": "user", "content": "x"}])
    with pytest.raises(BudgetExhausted):
        await gateway.chat("chat", [{"role": "user", "content": "x"}])
    assert len(transport.calls) == 1


async def test_no_provider_available_is_actionable():
    gateway = Gateway(routes={"chat": ["groq:llama"]}, env={})
    with pytest.raises(NoProviderAvailable) as excinfo:
        await gateway.chat("chat", [{"role": "user", "content": "x"}])
    assert "GROQ_API_KEY" in (excinfo.value.hint or "")


async def test_stream_yields_deltas_then_done():
    lines = [
        'data: {"choices":[{"delta":{"content":"أهلاً"}}]}',
        "",
        'data: {"choices":[{"delta":{"content":" يا يوسف"}}]}',
        "data: [DONE]",
    ]
    gateway = Gateway(
        routes={"fast_voice": ["pollinations:openai"]},
        transport=FakeTransport(lines=lines),
    )
    chunks = [c.text async for c in gateway.stream("fast_voice", [{"role": "user", "content": "x"}])]
    assert chunks == ["أهلاً", " يا يوسف", ""]


async def test_describe_exposes_roles_and_budget(tmp_path):
    gateway = Gateway(
        routes={"fast_voice": ["pollinations:openai"], "deep_worker": ["pollinations:openai"]},
        budget=DailyBudget(tmp_path / "b.json", max_requests=3),
    )
    info = gateway.describe()
    assert set(info["roles"]) == {"fast_voice", "deep_worker"}, info["roles"]
    assert info["providers_total"] == 64
    assert info["budget"]["max_requests"] == 3


def test_settings_routes_round_trip():
    settings = Settings.load(
        env={
            "RODY_ROUTE_FAST_VOICE": "groq:llama, pollinations:openai",
            "RODY_ROUTE_DEEP_WORKER": "anthropic:claude",
            "RODY_DAILY_REQUESTS": "7",
        },
        env_file=None,
    )
    gateway = Gateway(settings=settings)
    assert gateway.describe()["roles"]["fast_voice"] == ["groq:llama", "pollinations:openai"]
    assert gateway.describe()["roles"]["deep_worker"] == ["anthropic:claude"]
