from __future__ import annotations

import math

import pytest

from rody.errors import PowerStateError
from rody.listening import AmbientSignal, ListeningController
from rody.power import ACTIVE, FULL_PAUSE, HIBERNATE, PowerController
from rody.reflex import ReflexRouter, confirmation_for, parse_duration_minutes
from rody.tts_router import calibrate, infer_mood_from_tags, parse_reply, prepare, strip_tags
from rody.voice.aec import EchoGuard
from rody.voice.pipeline import LatencyLedger, sentence_stream
from rody.voice.segmenter import Chunk, detect_lang, normalize, split_sentences
from rody.voice.tts import AudioChunk, Speaker, probe_engines, select_tier
from rody.voice.vad import EnergyVad, rms
from rody.voice.wake import WakeMatcher, normalize_speech

# ── segmenter ────────────────────────────────────────────────────────────────

def test_normalize_strips_markdown_digits_tatweel():
    text = "**أهلاً** `code` [docs](https://x.y) ١٢٣ دقـيقة…"
    out = normalize(text)
    assert "**" not in out and "`" not in out and "https://" not in out
    assert "123" in out
    assert "ـ" not in out
    assert "..." in out


def test_split_respects_sentence_and_length():
    text = "أول جملة قصيرة. " + "جملة طويلة جدا " * 12 + "؟ آخر سؤال"
    chunks = split_sentences(text, max_chars=100)
    assert chunks
    assert all(len(c.text) <= 100 for c in chunks), [len(c.text) for c in chunks]
    assert all(isinstance(c, Chunk) for c in chunks)
    assert chunks[0].lang == "ar"


def test_language_detection_and_mixed():
    assert detect_lang("افتح VS Code") == "mixed"
    assert detect_lang("مرحبا يا صديقي") == "ar"
    assert detect_lang("hello world") == "en"
    assert split_sentences("") == []


# ── vad ─────────────────────────────────────────────────────────────────────

def frame(amplitude: int, n: int = 320) -> list[int]:
    return [int(amplitude * math.sin(2 * math.pi * 440 * i / 16000)) for i in range(n)]


def test_rms_and_energy_vad_events():
    assert rms([0] * 320) == 0.0
    vad = EnergyVad(threshold=0.015, hangover_ms=300, min_speech_ms=100)
    assert vad.feed([0] * 320, 0) is None
    start = vad.feed(frame(6000), 100)
    assert start and start.kind == "start"
    assert vad.feed(frame(6000), 200) is None
    assert vad.feed([0] * 320, 300) is None  # inside hangover
    end = vad.feed([0] * 320, 600)
    assert end and end.kind == "end"
    vad.reset()
    assert not vad.speaking


def test_vad_suppresses_short_blips():
    vad = EnergyVad(hangover_ms=100, min_speech_ms=200)
    assert vad.feed(frame(6000), 0).kind == "start"
    # Silence immediately: segment shorter than min_speech_ms → no end event.
    assert vad.feed([0] * 320, 110) is None
    assert vad.feed([0] * 320, 220) is None


# ── wake ────────────────────────────────────────────────────────────────────

def test_wake_matcher_arabic_diacritics_and_phrases():
    matcher = WakeMatcher()
    hit = matcher.match("يا رُودِي افتح جوجل")
    assert hit and hit.remainder == "افتح جوجل"
    assert matcher.match("رودى") is not None  # alef maqsura normalised
    assert matcher.match("رودي") is not None
    assert matcher.match("Hey Rody, open Chrome").remainder == "open chrome"
    assert matcher.match("الرودي مش موجود") is None
    assert normalize_speech("يَا رُودِيّ!!") == "يا رودي"


# ── echo guard ──────────────────────────────────────────────────────────────

def test_echo_guard_blocks_self_interruptions_on_speakers():
    guard = EchoGuard(output_mode="speakers", margin=2.0, floor=0.02, tail_ms=250)
    guard.speak_start(1000, envelope_rms=0.10)
    # Loud-ish ambient picks up but is below 0.20 → suppressed during playback.
    assert not guard.may_barge_in(1100, 0.12)
    assert guard.self_echo_risk(1100, 0.12)
    # A strong near-field spike still interrupts.
    assert guard.may_barge_in(1200, 0.30)
    # Wake-word always wins.
    assert guard.may_barge_in(1200, 0.01, explicit_wake=True)
    guard.speak_end(1300)
    assert guard.may_barge_in(1400, 0.05)  # tail ended at 1550? still in window
    assert not guard.may_barge_in(1500, 0.01)
    assert guard.may_barge_in(1600, 0.05)


def test_echo_guard_headphones_uses_floor():
    guard = EchoGuard(output_mode="headphones", floor=0.02)
    guard.speak_start(0, 0.1)
    assert guard.may_barge_in(10, 0.02)
    assert not guard.may_barge_in(10, 0.01)


# ── tts router ──────────────────────────────────────────────────────────────

def test_emotion_tags_stripped_for_edge_and_kept_for_chatterbox():
    text = "أنا زعلان شوية [sigh] بس هحلها [laugh]"
    online = prepare(text, "empathetic_sad", "online", humor_dial=0.8)
    assert "[sigh]" not in online.text and "[laugh]" not in online.text
    assert online.mood == "empathetic_sad"
    assert online.params["rate"] == "-12%"
    cloning = prepare(text, "empathetic_sad", "cloning", humor_dial=0.8)
    assert "[sigh]" in cloning.text
    assert cloning.params["exaggeration"] == pytest.approx(0.35)


def test_humor_dial_and_stress_calibration():
    assert calibrate("excited", humor_dial=0.2) == "neutral"
    assert calibrate("playful", humor_dial=0.5) == "playful"
    assert calibrate("excited", humor_dial=0.9) == "excited"
    assert calibrate("playful", humor_dial=0.9, stressed=True) == "serious"
    assert calibrate("empathetic_sad", humor_dial=0.9, stressed=True) == "empathetic_sad"


def test_parse_reply_and_tag_inference():
    assert parse_reply({"spoken_reply": "تمام", "mood": "playful"}) == ("تمام", "playful")
    assert parse_reply({"spoken_reply": "تمام", "mood": "angry"}) == ("تمام", "neutral")
    assert parse_reply("plain") == ("plain", "neutral")
    assert infer_mood_from_tags("حصل خير [sigh]") == "empathetic_sad"
    assert infer_mood_from_tags("[laugh] jokes", declared="serious") == "serious"
    assert strip_tags("a [laugh] b") == "a b"


# ── speaker / tiers ─────────────────────────────────────────────────────────

class RecordingSink:
    def __init__(self):
        self.chunks: list[tuple[bytes, str]] = []
        self.stops = 0

    def write(self, data, mime):
        self.chunks.append((data, mime))

    def stop(self):
        self.stops += 1

    def close(self):
        pass


class FakeEngine:
    def __init__(self, tier="online"):
        self.tier = tier
        self.calls: list[tuple[str, dict]] = []

    async def synthesize(self, text, lang, params):
        self.calls.append((text, dict(params)))
        return AudioChunk(b"pcm", "audio/pcm", text, self.tier, lang)

    def close(self):
        pass


async def test_speaker_streams_sentences_and_interrupts():
    engine = FakeEngine("online")
    sink = RecordingSink()
    speaker = Speaker(engine, sink, EchoGuard())
    count = await speaker.say("الجملة الأولى. والجملة التانية [laugh] أهم.", lang="ar")
    assert count == 2
    await speaker.stop()
    assert len(sink.chunks) == 2
    assert all("[laugh]" not in call[0] for call in engine.calls)
    assert speaker.spoken_chunks == 2
    generation = speaker.interrupt()
    assert generation == 1 and sink.stops == 1
    before = len(engine.calls)
    await speaker.say("جملة جديدة.")
    speaker.interrupt()
    await speaker.stop()
    assert len(engine.calls) >= before


async def test_speaker_keeps_tags_for_cloning_tier():
    engine = FakeEngine("cloning")
    speaker = Speaker(engine, RecordingSink(), EchoGuard())
    await speaker.say("هههه [laugh] تمام.", lang="ar")
    await speaker.stop()
    assert any("[laugh]" in text for text, _ in engine.calls)
    assert engine.calls[0][1]["exaggeration"] >= 0.5


def test_tier_selection():
    available = {"cloning": False, "streaming": True, "online": True}
    assert select_tier("auto", available) == "streaming"
    assert select_tier("online", available) == "online"
    assert select_tier("cloning", available) == "streaming"  # unavailable → next best
    assert set(probe_engines()) == {"cloning", "streaming", "online"}


# ── pipeline ────────────────────────────────────────────────────────────────

async def test_sentence_stream_yields_while_generating():
    async def tokens():
        for piece in ["الفكرة ", "الأولى. ", "وبعدين ", "التانية! ", "وآخر حاجة"]:
            yield piece

    out = [s async for s in sentence_stream(tokens(), max_chars=100)]
    assert out == ["الفكرة الأولى.", "وبعدين التانية!", "وآخر حاجة"]


def test_latency_ledger_budget():
    ledger = LatencyLedger(budget_ms=800)
    ledger.mark("vad", 320)
    ledger.mark("stt", 240)
    ledger.first_audio(round(ledger.since_start_ms(), 2))
    ledger.first_audio_ms = 640.0
    assert ledger.within_budget
    report = ledger.report()
    assert report["first_audio_ms"] == 640.0
    assert report["stages"][0] == {"stage": "vad", "ms": 320}
    ledger2 = LatencyLedger()
    ledger2.first_audio(1200)
    assert not ledger2.within_budget


# ── reflex ──────────────────────────────────────────────────────────────────

def test_reflex_arabic_and_english_commands():
    router = ReflexRouter()
    assert router.match("افتح جوجل").name == "open_app"
    assert router.match("افتح جوجل").args["target"] == "جوجل"
    assert router.match("open VS Code").name == "open_app"
    assert router.match("وطي الصوت").name == "volume_down"
    assert router.match("علّي الصوت").name == "volume_up"
    assert router.match("استنى").name == "stop"
    assert router.match("stop").name == "stop"
    assert router.match("اعمل سكرين شوت").name == "screenshot"
    assert router.match("وضع السبات").name == "hibernate"
    assert router.match("إيقاف كامل").name == "full_pause"
    assert router.match("خليك بالاسم بس").name == "mode_wake"
    assert router.match("اسمعني طول الوقت وبادر").name == "mode_ambient"
    assert router.match("انسى الكلام ده").name == "forget_last"
    assert router.match("حالك").name == "status"
    assert router.match("أنا حاسس إني تعبان شوية") is None


def test_reflex_snooze_durations():
    router = ReflexRouter()
    intent = router.match("اسكت لمدة ساعة")
    assert intent and intent.name == "snooze" and intent.args["minutes"] == "60"
    assert router.match("snooze for 10 minutes").args["minutes"] == "10"
    assert parse_duration_minutes("نص ساعة") == 30
    assert parse_duration_minutes("ربع ساعة") == 15
    assert parse_duration_minutes("5 دقايق") == 5
    assert parse_duration_minutes("ساعتين") == 120
    assert router.match("اسكت").name == "stop"
    assert "دقيقة" in confirmation_for(router.match("اسكت لمدة 10 دقايق"))


# ── listening ───────────────────────────────────────────────────────────────

def test_listening_modes_and_transcription_policy():
    ctl = ListeningController("wake_word")
    assert ctl.should_transcribe(has_wake=False) is False
    assert ctl.should_transcribe(has_wake=True) is True
    ctl.set_mode("ambient")
    assert ctl.should_transcribe(has_wake=False) is True
    ctl.set_mode("hibernate")
    assert not ctl.microphone_on
    assert not ctl.should_transcribe(has_wake=True)
    with pytest.raises(ValueError):
        ctl.set_mode("yelling")


def test_ambient_gate_suppression_and_intervention():
    ctl = ListeningController("ambient")
    question = AmbientSignal("هل ده صح؟", is_question=True)
    assert ctl.tact_gate(question).intervene
    on_call = AmbientSignal("هل ده صح؟", is_question=True, focused_on_call=True)
    assert not ctl.tact_gate(on_call).intervene
    chatter = AmbientSignal("بفكر بصوت عالي في حاجة")
    assert not ctl.tact_gate(chatter).intervene
    frustrated = AmbientSignal("مش راضي يشتغل خالص", is_frustrated=True)
    assert ctl.tact_gate(frustrated).intervene
    ctl.snooze(30, now_ms=0)
    assert not ctl.tact_gate(question, now_ms=1000).intervene
    assert ctl.is_snoozed(1000)
    assert not ctl.is_snoozed(31 * 60_000)


def test_wake_mode_ignores_ambient_gate():
    ctl = ListeningController("wake_word")
    decision = ctl.tact_gate(AmbientSignal("هل ده صح؟", is_question=True))
    assert decision.reason == "not_ambient"


# ── power ───────────────────────────────────────────────────────────────────

def test_power_matrix_and_wake_rules(tmp_path):
    power = PowerController(path=tmp_path / "power.json")
    assert all(power.allows(c) for c in ("mic", "capture", "cron"))
    power.enter(HIBERNATE, by="voice")
    assert not power.allows("mic") and not power.allows("capture")
    assert power.allows("cron") and power.allows("sandbox") and power.allows("mcp")
    with pytest.raises(PowerStateError):
        power.enter(ACTIVE, by="voice")
    assert power.wake("hotkey") == ACTIVE
    power.enter(FULL_PAUSE, by="hotkey")
    assert not any(power.allows(c) for c in ("mic", "capture", "cron", "mcp", "sandbox"))
    with pytest.raises(PowerStateError):
        power.wake("voice")
    # Persistence restores the sleeping state after a crash.
    power.enter(HIBERNATE, by="voice")
    restored = PowerController(path=tmp_path / "power.json")
    assert restored.state == HIBERNATE
    assert restored.snapshot()["allows"]["cron"] is True
