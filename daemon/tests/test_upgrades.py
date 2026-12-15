"""Regression tests for the English-first i18n, handoff, egress and live loop."""

from __future__ import annotations

import pytest

from rody.agent.loop import AgentLoop
from rody.agent.shadow_browser import HandoffSignal, looks_like_human_gate
from rody.agent.state_machine import PAUSED_HANDOFF, AgentFSM, InvalidTransition
from rody.config import Settings
from rody.egress_guard import EgressGuard, host_of
from rody.i18n import normalize_speech_language, normalize_ui_language, translate
from rody.personas import PersonaRegistry
from rody.redact import Redactor
from rody.remote import RemoteApp
from rody.settings_live import LiveConfig, update_setting
from rody.vision.marks import UIElement, capture_live_marks
from rody.voice.tts import decode_audio, parse_pcm_mime

# ── i18n ───────────────────────────────────────────────────────────────────

def test_ui_language_defaults_to_english_and_switches_live(tmp_path):
    config = LiveConfig(tmp_path / "RODY_CONFIG.json")
    assert config.ui_language == "en" and config.speech_language == "en"
    assert "same error" in translate(config.ui_language, "observer.error_persistent", fingerprint="x")
    update_setting(config, "ui_language", "ar")
    assert config.ui_language == "ar"
    assert "نفس الخطأ" in translate(config.ui_language, "observer.error_persistent", fingerprint="x")
    # Unknown values degrade to English rather than raising.
    assert normalize_ui_language("klingon") == "en"
    assert normalize_speech_language("AR-eg") == "ar-EG"
    assert normalize_speech_language("detect") == "auto"


def test_speech_language_syncs_with_legacy_language_field(tmp_path):
    config = LiveConfig(tmp_path / "cfg.json")
    update_setting(config, "speech_language", "ar-EG")
    assert config.data["language"] == "ar-EG"
    update_setting(config, "language", "en")
    assert config.data["speech_language"] == "en"
    update_setting(config, "ui_language", "ar")
    assert config.data["language"] == "en", "UI language never changes reply language"


def test_settings_env_language_defaults():
    settings = Settings.load(env={"RODY_UI_LANGUAGE": "ar", "RODY_SPEECH_LANGUAGE": "ar-EG"})
    assert settings.ui_language == "ar" and settings.speech_language == "ar-EG"
    defaults = Settings.load(env={})
    assert defaults.ui_language == "en" and defaults.speech_language == "en"


def test_persona_prompt_language_direction(tmp_path):
    registry = PersonaRegistry(tmp_path / "PERSONAS.json")
    rody = registry.get("rody")
    assert "natural, conversational English" in rody.speech_prompt("en")
    assert "Egyptian Arabic" in rody.speech_prompt("ar-EG")
    assert "same language" in rody.speech_prompt("auto")
    assert rody.personality_prompt in rody.speech_prompt("en")


# ── handoff state machine ──────────────────────────────────────────────────

def test_handoff_pauses_and_only_hand_back_resumes():
    fsm = AgentFSM()
    fsm.start("log in to the portal")
    run = fsm.hand_off("login_required")
    assert run.state == PAUSED_HANDOFF
    with pytest.raises(InvalidTransition):
        fsm.confirm_ghost()
    back = fsm.hand_back()
    assert back.state == "planning"
    with pytest.raises(InvalidTransition):
        fsm.hand_back()


def test_human_gate_detection_is_explicit():
    assert looks_like_human_gate("Enter the 6-digit verification code")
    assert looks_like_human_gate("Please complete the reCAPTCHA")
    assert looks_like_human_gate("Use your passkey to sign in")
    assert not looks_like_human_gate("Welcome to the restaurant booking page")
    signal = HandoffSignal("login_required", "2FA", "https://x")
    assert signal.as_event()["reason"] == "login_required"


def test_desktop_goal_router_prefers_orchestrator_for_code():
    assert AgentLoop._is_desktop_goal("open Chrome and book a table")
    assert not AgentLoop._is_desktop_goal("refactor the daemon and add tests")
    assert not AgentLoop._is_desktop_goal("research the best CRM and compare prices")


# ── egress guard ───────────────────────────────────────────────────────────

def test_egress_guard_allowlist_blocklist_and_secret_leak():
    guard = EgressGuard(allowlist=["*.openai.com", "github.com"], redactor=Redactor())
    assert guard.inspect("https://api.openai.com/v1/models").allowed
    assert guard.inspect("https://github.com/ymorningstar").allowed
    blocked = guard.inspect("https://evil.example.com/exfil")
    assert not blocked.allowed and blocked.reason == "not_allowlisted"
    assert not guard.inspect("http://127.0.0.1:7431").allowed
    assert host_of("https://example.com/a") == "example.com"

    secret_guard = EgressGuard(redactor=Redactor(["super-secret-key-value"]))
    leaked = secret_guard.inspect("https://api.example.com", body="key=super-secret-key-value")
    assert not leaked.allowed and leaked.leaked


# ── audio format ───────────────────────────────────────────────────────────

def test_pcm_mime_rate_is_parsed_and_mp3_is_never_treated_as_pcm():
    assert parse_pcm_mime("audio/pcm;rate=22050") == 22050
    assert parse_pcm_mime("audio/pcm;rate=999") is None
    assert parse_pcm_mime("audio/mpeg") is None
    pcm, rate = decode_audio(b"\x00\x01" * 10, "audio/pcm;rate=16000")
    assert rate == 16000 and len(pcm) == 20


# ── live marks & remote ────────────────────────────────────────────────────

def test_capture_live_marks_uses_the_injected_walker():
    elements = [
        UIElement("Search", "button", (10, 10, 100, 30)),
        UIElement("Hidden", "button", (0, 0, 10, 10), enabled=False),
    ]
    marks = capture_live_marks(walker=lambda: elements)
    assert [mark.label for mark in marks] == ["Search"]


async def test_mobile_remote_unlock_only_accepts_ok_status():
    app = RemoteApp(lambda method, params: {"ok": True, "method": method})
    try:
        english = app.mobile_html("en")
        arabic = app.mobile_html("ar")
        assert 'dir="ltr"' in english and "r.ok===true" in english
        assert 'dir="rtl"' in arabic and "الرقم غلط" in arabic
        assert "PIN" in english
    finally:
        app.stop()


def test_webhook_registration_and_hmac_auth():
    app = RemoteApp(lambda method, params: {"ok": True})
    app.register_webhook("build", lambda payload: {"goal": payload.get("goal")})
    assert app.webhook_ok(app.webhook_token)
    assert not app.webhook_ok(app.pin)
    body = b'{"goal":"x"}'
    signature = app.webhook_signature(body)
    assert app.webhook_signature_ok(body, signature)
    assert not app.webhook_signature_ok(body + b" ", signature)
    assert app.run_webhook("build", {"goal": "x"})["ok"]
    assert not app.run_webhook("missing", {})["ok"]
