from __future__ import annotations

from rody.providers.catalog import BY_ID, PROVIDERS


def test_catalog_ids_are_unique_and_addressable():
    ids = [spec.id for spec in PROVIDERS]
    assert len(ids) == len(set(ids))
    assert set(ids) == set(BY_ID)
    assert len(PROVIDERS) >= 60


def test_every_provider_is_operable_or_local():
    for spec in PROVIDERS:
        assert spec.id and spec.name
        if spec.needs_key and not spec.local:
            assert spec.env, f"{spec.id} needs a credential env var"
        if spec.local:
            assert spec.base_url or spec.requires_base, f"{spec.id} is local but has no address"
        assert spec.auth in {"bearer", "x-api-key", "api-key", "gcp", "none", "oauth"}


def test_key_providers_have_expected_shape():
    assert BY_ID["pollinations"].usable and not BY_ID["pollinations"].needs_key
    assert BY_ID["anthropic"].dialect == "anthropic"
    assert BY_ID["openai_api"].env == "OPENAI_API_KEY"
    assert BY_ID["ollama"].local
