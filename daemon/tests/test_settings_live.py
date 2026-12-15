from __future__ import annotations

import json

import pytest

from rody.errors import ConfigError
from rody.settings_live import LiveConfig, update_from_voice, update_setting


def test_defaults_are_english_first_and_typed(tmp_path):
    config = LiveConfig(tmp_path / "RODY_CONFIG.json")
    assert config.ui_language == "en"
    assert config.speech_language == "en"
    assert config.get("orb_size") == 60
    assert config.get("reply_output") == "both"


def test_language_switches_are_independent_and_synced(tmp_path):
    config = LiveConfig(tmp_path / "cfg.json")
    update_setting(config, "ui_language", "ar")
    assert config.ui_language == "ar" and config.speech_language == "en"
    update_setting(config, "speech_language", "ar-EG")
    assert config.data["language"] == "ar-EG"
    update_setting(config, "language", "en")
    assert config.speech_language == "en"
    assert update_setting(config, "ui_language", "klingon")["value"] == "en"


def test_numeric_clamps_boolean_and_enum_rejection(tmp_path):
    config = LiveConfig()
    assert update_setting(config, "orb_size", 999)["value"] == 120
    assert update_setting(config, "opacity", 0.1)["value"] == 0.35
    assert update_setting(config, "dnd", "yes")["value"] is True
    with pytest.raises(ConfigError):
        config.update("theme", "neon")
    with pytest.raises(ConfigError):
        config.update("unknown_key", 1)


def test_persistence_round_trip_and_voice_updates(tmp_path):
    path = tmp_path / "cfg.json"
    config = LiveConfig(path)
    config.update("ui_language", "ar")
    config.update("orb_size", 80)
    reloaded = LiveConfig(path)
    assert reloaded.ui_language == "ar" and reloaded.get("orb_size") == 80
    assert json.loads(path.read_text(encoding="utf-8"))["ui_language"] == "ar"

    changed = update_from_voice(config, "كبر الكورة شوية")
    assert changed["orb_size"] == 92
    assert update_from_voice(config, "speak English")["speech_language"] == "en"


def test_invalid_file_values_are_ignored(tmp_path):
    path = tmp_path / "cfg.json"
    path.write_text(json.dumps({"orb_size": 9999, "theme": "bogus", "dnd": True}), encoding="utf-8")
    config = LiveConfig(path)
    assert config.get("orb_size") == 120  # clamped into the validated range
    assert config.get("theme") == "midnight"  # unknown enum is rejected
    assert config.get("dnd") is True
