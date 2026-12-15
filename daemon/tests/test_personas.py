from __future__ import annotations

import json

import pytest

from rody.personas import DEFAULT_PERSONAS, Persona, PersonaRegistry, new_persona


def test_default_crew_is_stable_and_ordered(tmp_path):
    registry = PersonaRegistry(tmp_path / "PERSONAS.json")
    assert [p.id for p in registry.list()] == ["rody", "ahmed", "nour"]
    assert registry.voice_for("rody", "online")["voice"] == "ar-EG-ShakirNeural"
    assert registry.voice_for("nour", "missing-tier")  # falls back, never crashes


def test_custom_persona_persists_and_validates(tmp_path):
    path = tmp_path / "PERSONAS.json"
    registry = PersonaRegistry(path)
    persona = new_persona("Salma", role="QA", prompt="You are Salma, meticulous.")
    registry.add(persona)
    assert path.exists()
    reloaded = PersonaRegistry(path)
    assert reloaded.get("salma").role_specialty == "QA"

    with pytest.raises(ValueError):
        registry.add(Persona(id="Bad ID", name="X", personality_prompt="x"))
    with pytest.raises(ValueError):
        registry.delete("rody")
    with pytest.raises(KeyError):
        registry.update("salma", nope=True)


def test_persona_update_and_language_prompts(tmp_path):
    registry = PersonaRegistry(tmp_path / "PERSONAS.json")
    updated = registry.update("ahmed", humor_dial=0.9, gender="male")
    assert updated.humor_dial == 0.9
    assert "Egyptian Arabic" in updated.speech_prompt("ar-EG")
    assert "conversational English" in updated.speech_prompt("en")
    assert "same language" in updated.speech_prompt("auto")


def test_corrupt_persona_file_never_crashes_boot(tmp_path):
    path = tmp_path / "PERSONAS.json"
    path.write_text("{ not json", encoding="utf-8")
    registry = PersonaRegistry(path)
    assert {p.id for p in registry.list()} == {p.id for p in DEFAULT_PERSONAS} | {"rody", "ahmed", "nour"}


def test_persona_as_dict_round_trips(tmp_path):
    registry = PersonaRegistry(tmp_path / "PERSONAS.json")
    payload = json.loads(json.dumps(registry.get("nour").as_dict()))
    assert payload["id"] == "nour" and payload["humor_dial"] == 0.6
