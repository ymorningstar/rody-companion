from __future__ import annotations

import asyncio
import json
import urllib.error
import urllib.request
from types import SimpleNamespace

from rody import bus
from rody.config import Settings
from rody.listening import ListeningController
from rody.power import PowerController
from rody.remote import RemoteApp
from rody.server import RodySession
from rody.voice.loop import VoiceLoop
from rody.voice.stt import Transcript


class ContextGateway:
    def __init__(self, reply: str):
        self.reply = reply
        self.calls = []

    async def chat(self, role, messages, max_tokens=400):
        self.calls.append((role, list(messages)))
        return SimpleNamespace(text=self.reply, provider="fake", model="fake-1", usage_tokens=11)

    def describe(self):
        return {"roles": {}, "providers_total": 64, "budget": None, "breakers": []}


def session(tmp_path, gateway):
    settings = Settings.load(env={"RODY_DATA_DIR": str(tmp_path)}, data_dir=tmp_path)
    return RodySession(settings=settings, gateway=gateway)


async def test_chat_uses_persona_memory_twin_and_speech_tags(tmp_path):
    gateway = ContextGateway(
        json.dumps({"spoken_reply": "بص، افتح [POINT:el=1:مربع البحث] واكتب سؤالك.", "mood": "playful"})
    )
    s = session(tmp_path, gateway)
    s.twin.update("name", "يوسف")
    s.twin.update("communication_style", "Egyptian Arabic, short")
    s.memory.add("prefers dark themes", kind="fact")
    marks = [{"id": 1, "rect": {"x": 100, "y": 200, "w": 300, "h": 44}, "label": "Search", "role": "edit"}]

    reply = await s.handle(bus.request("chat.send", {"text": "I prefer dark themes", "role": "fast_voice", "marks": marks}, id="1"))
    assert reply[0].kind == "result"
    payload = reply[0].payload["payload"]
    assert "[POINT" not in payload["text"]
    assert "مربع البحث" not in payload["text"], "labels live on the board, not in speech"
    assert payload["mood"] == "playful"
    assert payload["annotations"] >= 1
    kinds = [env.kind for env in reply]
    assert "event.annotate" in kinds and "event.speech" in kinds
    assert any(env.kind == "event.orb" and env.payload["state"] == "speaking" for env in reply)
    annotation = next(env for env in reply if env.kind == "event.annotate")
    shapes = {item["shape"] for item in annotation.payload["annotations"]}
    assert {"circle", "callout"} <= shapes
    assert any(item.get("text") == "مربع البحث" for item in annotation.payload["annotations"])

    _role, messages = gateway.calls[0]
    joined = "\n".join(message["content"] for message in messages)
    assert "Egyptian Arabic" in joined
    assert "dark themes" in joined
    assert "Youssif" not in joined  # names are not injected into provider context
    assert "you are rody" in joined.lower() or "You are Rody" in joined


async def test_form_mapper_is_safe(tmp_path):
    s = session(tmp_path, ContextGateway("{}"))
    s.twin.update("name", "Youssif Abdelfattah")
    fields = [
        {"name": "fullname", "label": "Full name"},
        {"name": "email", "label": "Email"},
        {"name": "phone", "label": "Phone"},
        {"name": "pwd", "label": "Password", "field_type": "password"},
    ]
    reply = await s.handle(bus.request("forms.plan", {"fields": fields, "facts": {"email": "not-an-email"}}, id="1"))
    passenger = reply[0].payload["payload"]
    assert passenger["refused"] == ["Password"]
    assert any("Email" in item for item in passenger["missing"])
    assert passenger["filled"]
    assert passenger["narration"]


async def test_video_window_and_vision_frame(tmp_path):
    s = session(tmp_path, ContextGateway("{}"))
    reply = await s.handle(
        bus.request(
            "video.context",
            {
                "now_s": 100,
                "seconds": 30,
                "segments": [[10, 20, "old"], [80, 90, "recent"], [95, 105, "now"], [200, 210, "future"]],
            },
            id="1",
        )
    )
    payload = reply[0].payload["payload"]
    assert [segment[2] for segment in payload["segments"]] == ["recent", "now"]
    assert payload["label"].startswith("[70s")

    frame = await s.handle(bus.request("vision.frame", {"width": 3840, "height": 2160}, id="2"))
    resized = frame[0].payload["payload"]
    assert (resized["width"], resized["height"]) == (1568, 882)
    assert resized["aspect"] == "16:9"


async def test_council_runs_over_the_wire(tmp_path):
    class PersonaGateway(ContextGateway):
        async def chat(self, role, messages, max_tokens=400):
            system = messages[0]["content"]
            name = "Rody" if "You are Rody" in system else "Ahmed" if "You are Ahmed" in system else "Nour"
            return SimpleNamespace(
                text=json.dumps({"spoken_reply": f"{name}: رأيي", "mood": "neutral"}),
                provider="fake",
                model="fake",
                usage_tokens=5,
            )

    s = session(tmp_path, PersonaGateway("{}"))
    reply = await s.handle(bus.request("council.run", {"topic": "Rust ولا TS؟", "rounds": 1}, id="1"))
    turns = reply[0].payload["payload"]["turns"]
    assert [turn["persona"] for turn in turns] == ["rody", "ahmed", "nour"]
    assert sum(1 for env in reply if env.kind == "event.council") >= 5


def _get(url, headers=None):
    request = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


def _post(url, payload, headers=None):
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", **(headers or {})},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8")


async def test_mobile_remote_fails_closed_and_renders_qr(tmp_path):
    app = RemoteApp(lambda method, params: {"method": method, "params": params})
    info = app.start(asyncio.get_running_loop())
    base = f"http://127.0.0.1:{app.port}"
    try:
        assert info["qr_svg"].startswith("<svg")
        assert len(str(info["pin"])) == 6
        assert "t=" in str(info["url"])

        status, _ = await asyncio.to_thread(_get, f"{base}/")
        assert status == 401
        status, _ = await asyncio.to_thread(_get, f"{base}/?t=wrong")
        assert status == 401
        status, page = await asyncio.to_thread(_get, f"{base}/?t={app.token}")
        assert status == 200 and "PIN" in page

        status, _ = await asyncio.to_thread(
            _post, f"{base}/api/command?t={app.token}", {"method": "status", "pin": "000000"}
        )
        assert status == 401
        status, body = await asyncio.to_thread(
            _post,
            f"{base}/api/command?t={app.token}",
            {"method": "status", "params": {}, "pin": app.pin},
        )
        assert status == 200
        assert json.loads(body)["result"]["method"] == "status"
        status, _ = await asyncio.to_thread(
            _post,
            f"{base}/api/command?t={app.token}",
            {"method": "shell.exec", "params": {}, "pin": app.pin},
        )
        assert status == 403
    finally:
        app.stop()


async def test_session_remote_info_starts_a_real_http_endpoint(tmp_path):
    s = session(tmp_path, ContextGateway("{}"))
    reply = await s.handle(bus.request("remote.info", {}, id="1"))
    info = reply[0].payload["payload"]
    assert info["running"] is True
    assert info["qr_svg"].startswith("<svg")
    await s.handle(bus.request("remote.stop", {}, id="2"))


async def test_voice_loop_probes_gracefully_and_transcribes_with_fakes(tmp_path):
    settings = Settings.load(env={"RODY_DATA_DIR": str(tmp_path)}, data_dir=tmp_path)
    power = PowerController()
    listening = ListeningController("wake_word")
    loop = VoiceLoop(power=power, listening=listening, settings=settings)
    status = loop.probe()
    assert set(status.components) >= {"audio", "stt", "online_voice"}
    started = await loop.start()
    assert started.running in (True, False)  # never raises when extras are missing

    class FakeSTT:
        def transcribe(self, audio, language=None):
            return Transcript("رودي افتح جوجل", "ar", 0.9, 1.0)

    heard: list[tuple[str, str]] = []

    async def on_transcript(text, lang):
        heard.append((text, lang))

    fast = VoiceLoop(
        power=power,
        listening=listening,
        settings=settings,
        on_transcript=on_transcript,
        stream_factory=lambda cb: SimpleNamespace(start=lambda: None, stop=lambda: None, close=lambda: None),
        stt=FakeSTT(),
    )
    await fast.start()
    fast._transcribe(b"pcm")
    await asyncio.sleep(0.05)
    assert heard and heard[0][0] == "افتح جوجل"


async def test_shell_exec_builder_and_step_results(tmp_path):
    env = bus.shell_exec("type_text", {"text": "مرحبا", "cps": 40})
    assert env.kind == "event.shell_exec"
    assert bus.Envelope.from_json(env.encode()).payload["command"] == "type_text"
    try:
        bus.shell_exec("")
    except Exception as exc:
        assert "command" in str(exc)
    else:
        raise AssertionError("empty shell commands must be rejected")

    s = session(tmp_path, ContextGateway("{}"))
    ack = await s.handle(bus.request("agent.step_result", {"command": "type_text", "ok": True}, id="1"))
    assert ack[0].payload["payload"]["recorded"] is True
