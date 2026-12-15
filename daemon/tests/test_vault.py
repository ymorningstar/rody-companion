from __future__ import annotations

import json

import pytest

from rody.errors import VaultError, VaultLocked, VaultTampered
from rody.vault import Vault


def test_vault_set_get_delete_and_reopen(tmp_path):
    path = tmp_path / "vault.json"
    vault = Vault(path, b"master-secret", iterations=1_000)
    vault.set("provider:groq", "gsk-test-value")
    vault.set("provider:openai", "sk-test-value")
    assert vault.get("provider:groq") == "gsk-test-value"
    assert vault.names() == ["provider:groq", "provider:openai"]
    assert "provider:groq" in vault
    assert vault.delete("provider:groq") is True
    assert vault.delete("provider:groq") is False

    reopened = Vault(path, b"master-secret", iterations=1_000)
    assert reopened.get("provider:openai") == "sk-test-value"
    assert reopened.secrets() == ["sk-test-value"]


def test_ciphertext_is_bound_to_its_record_name(tmp_path):
    path = tmp_path / "vault.json"
    vault = Vault(path, b"master", iterations=1_000)
    vault.set("a", "secret-a")
    vault.set("b", "secret-b")
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["records"]["a"], raw["records"]["b"] = raw["records"]["b"], raw["records"]["a"]
    path.write_text(json.dumps(raw), encoding="utf-8")
    tampered = Vault(path, b"master", iterations=1_000)
    with pytest.raises(VaultTampered):
        tampered.get("a")


def test_wrong_master_and_empty_secret_fail_closed(tmp_path):
    path = tmp_path / "vault.json"
    Vault(path, b"right", iterations=1_000).set("x", "value")
    with pytest.raises(VaultTampered):
        Vault(path, b"wrong", iterations=1_000).get("x")
    with pytest.raises(VaultLocked):
        Vault(tmp_path / "other.json", b"")
    with pytest.raises(VaultError):
        Vault(path, b"right", iterations=1_000).set("", "value")
