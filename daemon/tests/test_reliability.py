from __future__ import annotations

import io
import wave
from datetime import datetime

import pytest

from rody.autostart import VALUE_NAME, Autostart
from rody.config import Settings
from rody.cue import CuePlayer, cue_duration_ms, synth_cue
from rody.doctor import Doctor
from rody.errors import ConfigError
from rody.greeting import compose_greeting, time_bucket
from rody.settings_live import LiveConfig, update_from_voice, update_setting
from rody.telegram_bridge import TelegramBridge, decrypt_payload, encrypt_payload, parse_command
from rody.vram_governor import VramGovernor, VramSample

# ── VRAM governor ───────────────────────────────────────────────────────────

def test_profile_selection_and_live_headroom():
    assert VramGovernor.choose_profile(has_cuda=False, vram_mb=0, ram_mb=16000) == "cpu-gaming-lite"
    assert VramGovernor.choose_profile(has_cuda=True, vram_mb=6144, ram_mb=16000) == "rtx-6gb-balanced"
    assert VramGovernor.choose_profile(has_cuda=True, vram_mb=12288, ram_mb=32000) == "high-vram"
    gov = VramGovernor("rtx-6gb-balanced")
    sample = VramSample(gpu_total_mb=6144, gpu_used_mb=5800, ram_total_mb=16000, ram_used_mb=9000)
    action = gov.observe(sample)
    assert action["action"] == "switch_cpu"
    healthy = gov.observe(VramSample(gpu_total_mb=6144, gpu_used_mb=2000, ram_total_mb=16000, ram_used_mb=4000))
    assert healthy["action"] == "none"
    telemetry = gov.telemetry()
    assert telemetry["gpu_total_mb"] == 6144 and telemetry["profile"] == "rtx-6gb-balanced"


def test_cuda_oom_falls_back_instead_of_crashing():
    gov = VramGovernor("high-vram")
    result = gov.on_cuda_oom()
    assert result["action"] == "switch_cpu"
    assert gov.profile == "cpu-gaming-lite"
    assert gov.telemetry()["fallbacks"] == 1


# ── live config ─────────────────────────────────────────────────────────────

def test_live_config_validation_and_persistence(tmp_path):
    path = tmp_path / "RODY_CONFIG.json"
    cfg = LiveConfig(path)
    assert cfg.get("theme") == "midnight"
    assert cfg.update("orb_size", 999) == 120
    assert cfg.update("opacity", 0.1) == 0.35
    assert cfg.update("theme", "amber") == "amber"
    with pytest.raises(ConfigError):
        cfg.update("theme", "rainbow")
    with pytest.raises(ConfigError):
        cfg.update("not_a_setting", 1)
    assert cfg.update("proactive", "false") is False
    reloaded = LiveConfig(path)
    assert reloaded.get("orb_size") == 120 and reloaded.get("theme") == "amber"


def test_voice_customisation_maps_to_settings(tmp_path):
    cfg = LiveConfig(tmp_path / "c.json")
    start = cfg.get("orb_size")
    changes = update_from_voice(cfg, "كبر الكورة شوية")
    assert changes["orb_size"] == start + 12
    assert update_from_voice(cfg, "خليك بالاسم بس")["listening_mode"] == "wake_word"
    assert update_from_voice(cfg, "اسمعني طول الوقت وبادر")["listening_mode"] == "ambient"
    assert update_from_voice(cfg, "خلي الثيم أغمق")["theme"] == "midnight"
    assert update_from_voice(cfg, "النهاردة جميل") == {}
    result = update_setting(cfg, "humor_dial", 0.9)
    assert result["value"] == 0.9 and "config" in result


# ── doctor ──────────────────────────────────────────────────────────────────

def test_doctor_reports_actionable_checks(tmp_path):
    settings = Settings.load(env={"OPENROUTER_API_KEY": "sk-or-test", "RODY_DATA_DIR": str(tmp_path)}, data_dir=tmp_path)
    report = Doctor(settings, env={"OPENROUTER_API_KEY": "sk-or-test"}).run()
    assert set(report["summary"]) == {"ok", "warn", "fail"}
    checks = {c["name"]: c for c in report["checks"]}
    assert checks["python"]["status"] == "ok"
    assert checks["providers"]["status"] == "ok"
    assert "open_router" in checks["providers"]["detail"]
    assert checks["pkg:edge_tts"]["status"] in {"ok", "warn"}
    assert report["recommended_profile"] in {"cpu-gaming-lite", "rtx-6gb-balanced", "high-vram"}
    import json

    json.dumps(report)  # --json must serialise
    text = Doctor(settings, env={}).text_report()
    assert "Rody doctor" in text and "recommended profile" in text


def test_doctor_without_keys_suggests_a_fix(tmp_path):
    settings = Settings.load(env={"RODY_DATA_DIR": str(tmp_path)}, data_dir=tmp_path)
    report = Doctor(settings, env={}).run()
    providers = next(c for c in report["checks"] if c["name"] == "providers")
    assert providers["status"] == "warn"
    assert "Pollinations" in providers["fix"]


# ── autostart ───────────────────────────────────────────────────────────────

class FakeRegistry:
    def __init__(self):
        self.values = {}

    def read(self, name):
        return self.values.get(name)

    def write(self, name, value):
        self.values[name] = value

    def delete(self, name):
        self.values.pop(name, None)


def test_autostart_user_scope():
    registry = FakeRegistry()
    auto = Autostart(registry)
    assert auto.status()["enabled"] is False
    assert auto.enable('"python.exe" -m rody serve')
    status = auto.status()
    assert status["enabled"] and "rody serve" in status["command"]
    assert registry.values[VALUE_NAME].endswith("serve")
    assert auto.disable()
    assert auto.status()["enabled"] is False
    assert Autostart.default_command().endswith("serve")


# ── greeting ────────────────────────────────────────────────────────────────

def test_greeting_composition():
    assert time_bucket(8) == "morning" and time_bucket(23) == "night"
    text = compose_greeting(
        now=datetime(2026, 12, 15, 8, 0), twin_name="Youssif", unresolved=2, ready_gifts=1,
        cron_items=3, listening_mode="ambient",
    )
    assert "Good morning Youssif" in text
    assert "gift" in text and "2" in text and "3" in text
    assert "listen" in text
    sleep = compose_greeting(now=datetime(2026, 12, 15, 23, 0), power_state="hibernate")
    assert "Ctrl+Alt+R" in sleep
    arabic = compose_greeting(
        now=datetime(2026, 12, 15, 8, 0), twin_name="يوسف", unresolved=2, ready_gifts=1,
        cron_items=3, listening_mode="ambient", language="ar",
    )
    assert "صباح الخير يا يوسف" in arabic and "هبادر" in arabic


# ── cues ────────────────────────────────────────────────────────────────────

def test_cues_are_real_short_wavs_and_respect_mutes():
    data = synth_cue("done")
    with wave.open(io.BytesIO(data), "rb") as wav:
        frames = wav.getnframes()
        rate = wav.getframerate()
        assert wav.getnchannels() == 1 and wav.getsampwidth() == 2
    duration_ms = frames / rate * 1000
    assert duration_ms <= 40
    assert cue_duration_ms("error") <= 40
    player = CuePlayer()
    assert player.play("listening", power_state="hibernate") is None
    assert player.play("listening", dnd=True) is None
    assert player.play("listening", snoozed=True) is None
    assert player.play("listening") is not None
    assert player.played == ["listening"]


# ── bridge ──────────────────────────────────────────────────────────────────

class FakeTransport:
    def __init__(self):
        self.sent = []

    async def send_message(self, chat_id, text):
        self.sent.append((chat_id, text))
        return True

    async def get_updates(self, offset):
        return []


def bridge(handlers=None):
    key = b"k" * 32
    transport = FakeTransport()
    calls = []

    async def kill(args):
        calls.append(("kill", args))
        return f"killed {args[0]}"

    handlers = {"kill": kill, **(handlers or {})}
    b = TelegramBridge(key=key, allowed_chats={"42"}, transport=transport, handlers=handlers, rate_limit_s=0)
    b.enable(True)
    b.calls = calls
    return b, transport


def update(chat, text):
    return {"update_id": 1, "message": {"chat": {"id": chat}, "text": text}}


async def test_bridge_encrypts_replies_and_uses_allowlist():
    b, transport = bridge()
    assert await b.handle_update(update(99, "status")) is None  # unknown chat
    assert await b.handle_update(update(42, "rm -rf /")) == "unknown command"
    reply = await b.handle_update(update(42, "kill s-123"))
    assert reply == "killed s-123" and b.calls == [("kill", ["s-123"])]
    chat_id, payload = transport.sent[-1]
    assert chat_id == "42"
    assert decrypt_payload(b.key, payload) == "killed s-123"
    assert encrypt_payload(b.key, "x") != encrypt_payload(b.key, "x")  # random nonces
    with pytest.raises(ValueError):
        decrypt_payload(b.key, payload[:-4] + "AAAA")


async def test_bridge_refuses_wake_and_rate_limits():
    b, _transport = bridge()
    reply = await b.handle_update(update(42, "wake"))
    assert reply and "refused" in reply
    b.rate_limit_s = 100
    assert await b.handle_update(update(42, "status")) is None  # rate limited
    assert parse_command("wake") is not None
    assert parse_command("hibernate now") is not None
    assert parse_command("open banking") is None
