from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from conftest import EXAMPLES

from rody import bus
from rody.bus import MESSAGE_TYPES, BusAuth, Envelope, orb, speech, step
from rody.config import Settings
from rody.errors import AuthError, ConfigError, ProtocolError, VaultTampered
from rody.redact import Redactor, contains_secret, redact
from rody.vault import Vault


def test_bus_parses_every_shared_fixture():
    fixtures = json.loads((EXAMPLES / "protocol_fixtures.json").read_text(encoding="utf-8"))
    assert len(fixtures) >= 20
    seen = set()
    for fixture in fixtures:
        env = Envelope.from_dict(fixture["envelope"])
        assert env.v == 1
        assert Envelope.from_json(env.encode()).to_dict() == env.to_dict()
        seen.add(env.kind)
    assert seen == MESSAGE_TYPES, seen ^ MESSAGE_TYPES


def test_bus_rejects_bad_messages():
    with pytest.raises(ProtocolError):
        Envelope.from_dict({"v": 2, "ts": 1, "type": "ping", "payload": {}})
    with pytest.raises(ProtocolError):
        Envelope.from_dict({"v": 1, "ts": 1, "type": "event.orb", "payload": {"state": "dancing"}})
    with pytest.raises(ProtocolError):
        Envelope.from_dict({"v": 1, "ts": 1, "type": "event.step", "payload": {"risk": "purple", "status": "running"}})
    with pytest.raises(ProtocolError):
        Envelope.from_json("not json")
    with pytest.raises(ProtocolError):
        orb("dormant").encode() + Envelope.from_dict({"v": 1, "ts": 1, "type": "event.speech", "payload": {"phase": "yelling"}})


def test_bus_builders_shape():
    env = orb("listening", "wake")
    assert env.kind == "event.orb" and env.payload["note"] == "wake"
    st = step("r1", 1, 3, "click", "yellow", "running", rationale="x", mark=4)
    assert st.payload["mark"] == 4
    sp = speech("chunk", "مرحبا", "ar-EG", tier="online", persona="rody")
    assert sp.payload["persona"] == "rody"


def test_bus_annotate_builder_and_validation():
    env = bus.annotate([{"shape": "arrow", "from": {"x": 1, "y": 2}, "to": {"x": 3, "y": 4}}], ttl_ms=1000)
    assert env.kind == "event.annotate"
    assert env.payload["annotations"][0]["ttl_ms"] == 1000
    assert Envelope.from_json(env.encode()).payload["annotations"][0]["shape"] == "arrow"
    with pytest.raises(ProtocolError):
        bus.annotate([])
    with pytest.raises(ProtocolError):
        bus.annotate([{"shape": "laser"}])


def test_bus_auth_is_constant_time_and_rejects_empty():
    auth = BusAuth("abc123")
    assert auth.verify("abc123")
    assert not auth.verify("abc124")
    assert not auth.verify("")
    assert not auth.verify(None)
    with pytest.raises(AuthError):
        auth.require("nope")


def test_redactor_catches_shapes_and_registered_values():
    text = (
        "key sk-abcdefghijklmnopqrstuvwx and ghp_abcdefghijklmnopqrstuvwxyz "
        "AKIAABCDEFGHIJKLMNOP and my-secret-token-value"
    )
    red = Redactor(["my-secret-token-value"])
    out = red.redact(text)
    for secret in ("sk-abcdefghijklmnopqrstuvwx", "ghp_abcdefghijklmnopqrstuvwxyz",
                   "AKIAABCDEFGHIJKLMNOP", "my-secret-token-value"):
        assert secret not in out
    assert out.count("[REDACTED]") >= 4
    assert contains_secret(text)
    assert not contains_secret("the weather is nice")
    assert redact("Bearer abcdefghijklmnop") == "Bearer [REDACTED]"


def test_redactor_ignores_short_and_boolean_assignments():
    red = Redactor(["abc"])
    assert red.redact("abc") == "abc"  # too short to be a key
    assert red.redact("debug=true") == "debug=true"
    assert red.redact("password=hunter2hunter2").endswith("[REDACTED]")


def test_vault_round_trip_and_reload(tmp_path):
    path = tmp_path / "vault.json"
    vault = Vault(path, b"master-secret")
    vault.set("provider:groq", "gsk_123456789")
    vault.set("provider:openai_api", "sk-123456789")
    assert vault.get("provider:groq") == "gsk_123456789"
    assert vault.names() == ["provider:groq", "provider:openai_api"]
    reopened = Vault(path, b"master-secret")
    assert reopened.get("provider:openai_api") == "sk-123456789"
    assert reopened.delete("provider:groq") is True
    assert reopened.get("provider:groq") is None
    if os.name != "nt":
        assert path.stat().st_mode & 0o077 == 0


def test_vault_rejects_wrong_key_and_tampering(tmp_path):
    path = tmp_path / "vault.json"
    Vault(path, b"master-secret").set("a", "value-value")
    with pytest.raises(VaultTampered):
        Vault(path, b"other-secret").get("a")
    data = json.loads(path.read_text(encoding="utf-8"))
    record = data["records"]["a"]
    record["ciphertext"] = record["ciphertext"][:-4] + "AAAA"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(VaultTampered):
        Vault(path, b"master-secret").get("a")


def test_vault_record_cannot_be_moved(tmp_path):
    path = tmp_path / "vault.json"
    vault = Vault(path, b"master-secret")
    vault.set("a", "value-value")
    vault.set("b", "other-value")
    data = json.loads(path.read_text(encoding="utf-8"))
    data["records"]["c"] = data["records"]["a"]
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(VaultTampered):
        Vault(path, b"master-secret").get("c")


def test_settings_load_env_file_and_routes(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "RODY_WS_PORT=7500\nRODY_ROUTE_CHAT=groq:a,pollinations:openai\nRODY_DAILY_REQUESTS=9\nRODY_TTS_VOICE_AR=ar-EG-SalmaNeural\n",
        encoding="utf-8",
    )
    settings = Settings.load(env={}, env_file=env_file, data_dir=tmp_path)
    assert settings.ws_port == 7500
    assert settings.routes["chat"] == ["groq:a", "pollinations:openai"]
    assert settings.routes["deep_worker"] == settings.routes["chat"]
    assert settings.daily_requests == 9
    assert settings.tts_voice_ar == "ar-EG-SalmaNeural"


def test_settings_rejects_bad_port():
    with pytest.raises(ConfigError):
        Settings.load(env={"RODY_WS_PORT": "not-a-port"}, data_dir=Path("."))
