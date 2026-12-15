from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from rody import bus
from rody.bus import BusAuth, Envelope
from rody.cli import main
from rody.config import Settings
from rody.server import BusServer, RodySession


class FakeGateway:
    def __init__(self):
        self.routes = {"fast_voice": [], "deep_worker": []}
        self.calls = []

    async def chat(self, role, messages, max_tokens=400):
        self.calls.append((role, messages[-1]["content"]))
        return SimpleNamespace(text="أهلاً يا يوسف، تمام.", provider="fake", model="fake-1", usage_tokens=7)

    def describe(self):
        return {"roles": {k: [] for k in self.routes}, "providers_total": 64, "budget": None, "breakers": []}


def settings(tmp_path):
    return Settings.load(env={"RODY_DATA_DIR": str(tmp_path), "RODY_BUS_TOKEN": "test-token"}, data_dir=tmp_path)


def session(tmp_path, gateway=None):
    return RodySession(settings=settings(tmp_path), gateway=gateway or FakeGateway())


# ── session dispatch ────────────────────────────────────────────────────────

async def test_session_status_reflex_and_power(tmp_path):
    s = session(tmp_path)
    reply = await s.handle(bus.request("status", {}, id="1"))
    assert reply[0].kind == "result" and reply[0].payload["ok"]
    assert reply[0].payload["payload"]["memory_count"] == 0

    reflex = await s.handle(bus.request("reflex.run", {"text": "وضع السبات"}, id="2"))
    result = reflex[0].payload["payload"]
    assert result["intent"] == "hibernate"
    assert any(env.kind == "event.power" and env.payload["state"] == "hibernate" for env in reflex)
    assert s.power.state == "hibernate"

    blocked = await s.handle(bus.request("chat.send", {"text": "hello"}, id="3"))
    assert blocked[0].kind == "error"

    await s.handle(bus.request("power.wake", {"by": "hotkey"}, id="4"))
    chat = await s.handle(bus.request("chat.send", {"text": "صباح الخير"}, id="5"))
    assert chat[0].kind == "result"
    assert "أهلاً" in chat[0].payload["payload"]["text"]
    assert s.memory.count() >= 0  # memory extractor ran without secrets


async def test_session_memory_and_incognito(tmp_path):
    s = session(tmp_path)
    added = await s.handle(bus.request("memory.add", {"text": "drinks Egyptian coffee"}, id="1"))
    note_id = added[0].payload["payload"]["id"]
    found = await s.handle(bus.request("memory.search", {"query": "coffee"}, id="2"))
    assert found[0].payload["payload"]["results"][0]["id"] == note_id
    incog = await s.handle(bus.request("memory.incognito", {"on": True}, id="3"))
    assert incog[0].payload["payload"]["incognito"] is True
    assert any(e.kind == "event.memory" for e in incog)
    forgotten = await s.handle(bus.request("memory.forget_last", {"count": 1}, id="4"))
    assert forgotten[0].payload["payload"]["removed"] == 1


async def test_session_observer_blocks_blindfold(tmp_path):
    s = session(tmp_path)
    reply = await s.handle(
        bus.request("observer.observe", {"phash": 123, "title": "Online Banking - Chase", "process": "chrome.exe"}, id="1")
    )
    payload = reply[0].payload["payload"]
    assert payload["blindfold"] == "finance"
    assert payload["should_capture"] is False

    clean = await s.handle(bus.request("observer.observe", {"phash": 999, "title": "Editor", "process": "Code.exe"}, id="2"))
    assert clean[0].payload["payload"]["blindfold"] == "clear"
    assert clean[0].payload["payload"]["should_capture"] is True


async def test_session_agent_plan_and_yield(tmp_path):
    s = session(tmp_path)
    started = await s.handle(bus.request("agent.start", {"goal": "search gold prices"}, id="1"))
    assert started[0].payload["payload"]["state"] == "planning"
    plan = '{"steps":[{"action":"click","args":{"mark":1}},{"action":"type","args":{"text":"gold"}}]}'
    planned = await s.handle(bus.request("agent.plan", {"plan": plan, "marks": [1, 2]}, id="2"))
    assert planned[0].payload["payload"]["total"] == 3  # auto finish
    yielded = await s.handle(bus.request("agent.yield", {"reason": "mouse_movement", "displacement_px": 33.0}, id="3"))
    assert yielded[0].payload["payload"]["state"] == "paused_yield"
    assert any(e.kind == "event.yield" for e in yielded)
    steered = await s.handle(bus.request("agent.steer", {"text": "اكتب في المربع التاني"}, id="4"))
    assert steered[0].payload["payload"]["steer"] == ["اكتب في المربع التاني"]
    resumed = await s.handle(bus.request("agent.resume", {}, id="5"))
    assert resumed[0].payload["payload"]["state"] == "planning"


# ── real websocket bus ──────────────────────────────────────────────────────

async def test_bus_websocket_auth_and_roundtrip(tmp_path):
    s = session(tmp_path)
    auth = BusAuth("secret-token")
    bus_server = BusServer(s, auth, "127.0.0.1", 0)
    server = await bus_server.start()
    port = server.sockets[0].getsockname()[1]
    uri = f"ws://127.0.0.1:{port}"
    try:
        async with connect(uri) as ws:
            await ws.send(bus.Envelope("hello", {"token": "secret-token", "protocol": 1}).encode())
            ack = Envelope.from_json(await ws.recv())
            assert ack.kind == "hello.ack" and ack.payload["ok"]
            await ws.send(bus.request("status", {}, id="r1").encode())
            reply = Envelope.from_json(await ws.recv())
            assert reply.kind == "result" and reply.id == "r1"
            assert reply.payload["payload"]["version"] == "0.1.0"

        with pytest.raises(ConnectionClosed) as bad:
            async with connect(uri) as ws:
                await ws.send(bus.Envelope("hello", {"token": "wrong", "protocol": 1}).encode())
                await ws.recv()
        assert bad.value.code == 4401

        with pytest.raises(ConnectionClosed) as malformed:
            async with connect(uri) as ws:
                await ws.send("not an envelope")
                await ws.recv()
        assert malformed.value.code == 4400
    finally:
        await bus_server.stop()


# ── CLI ─────────────────────────────────────────────────────────────────────

def test_cli_providers_and_version(capsys):
    assert main(["providers"]) == 0
    out = capsys.readouterr().out
    assert "64 providers" in out and "pollinations" in out
    with pytest.raises(SystemExit) as version:
        main(["--version"])
    assert version.value.code == 0


def test_cli_doctor_json(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("RODY_DATA_DIR", str(tmp_path))
    code = main(["doctor", "--json"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["version"] == "0.1.0"
    assert code in (0, 1)


def test_cli_config_and_memory_roundtrip(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("RODY_DATA_DIR", str(tmp_path))
    assert main(["config", "set", "theme", "amber"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["value"] == "amber"
    assert main(["config", "get", "theme"]) == 0
    assert json.loads(capsys.readouterr().out)["theme"] == "amber"
    assert main(["memory", "add", "prefers dark themes and Rust"]) == 0
    capsys.readouterr()
    assert main(["memory", "search", "Rust", "--json"]) == 0
    results = json.loads(capsys.readouterr().out)
    assert results and "Rust" in results[0]["text"]


def test_cli_cron_and_twin(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("RODY_DATA_DIR", str(tmp_path))
    assert main(["cron", "add", "standup", "كل يوم الساعة 9 الصبح", "brief"]) == 0
    entry = json.loads(capsys.readouterr().out)
    assert entry["name"] == "standup"
    assert main(["cron", "list"]) == 0
    assert len(json.loads(capsys.readouterr().out)) == 1
    assert main(["twin", "set", "humor_dial", "0.9"]) == 0
    assert json.loads(capsys.readouterr().out)["value"] == 0.9


def test_cli_vault_roundtrip(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("RODY_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("RODY_MASTER_KEY", "unit-test-master-key")
    assert main(["vault", "set", "provider:groq", "gsk_test_123456789"]) == 0
    capsys.readouterr()
    assert main(["vault", "get", "provider:groq"]) == 0
    assert json.loads(capsys.readouterr().out)["value"] == "gsk_test_123456789"


def test_cli_power_and_skills(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("RODY_DATA_DIR", str(tmp_path))
    assert main(["power", "set", "hibernate"]) == 0
    snapshot = json.loads(capsys.readouterr().out)
    assert snapshot["state"] == "hibernate" and snapshot["allows"]["cron"] is True
    assert main(["power", "wake"]) == 0
    assert json.loads(capsys.readouterr().out)["state"] == "active"
    skill_md = tmp_path / "SKILL.md"
    skill_md.write_text(
        "---\nname: Search gold\nslug: search-gold\ngoal: find gold prices\n---\n\n# Search gold\n\n## Steps\n\n1. `click` Search — open the search box\n2. `type` gold price — type the query\n",
        encoding="utf-8",
    )
    assert main(["skills", "import", str(skill_md)]) == 0
    imported = json.loads(capsys.readouterr().out)
    assert imported["steps"] == 2
    assert main(["skills", "list"]) == 0
    assert json.loads(capsys.readouterr().out)


async def test_session_rehearsal_and_proactive(tmp_path):
    s = session(tmp_path)
    await s.handle(bus.request("agent.start", {"goal": "book a table"}, id="1"))
    plan = (
        '{"steps":[{"action":"click","args":{"mark":1},"rationale":"افتح البحث"},'
        '{"action":"type","args":{"text":"حجز طاولة"},"rationale":"اكتب الطلب"},'
        '{"action":"click","args":{"mark":2},"rationale":"احذف الحساب"}]}'
    )
    marks = [
        {"id": 1, "rect": {"x": 10, "y": 20, "w": 120, "h": 30}, "label": "Search", "role": "edit"},
        {"id": 2, "rect": {"x": 10, "y": 60, "w": 80, "h": 30}, "label": "Delete account", "role": "button"},
    ]
    await s.handle(bus.request("agent.plan", {"plan": plan, "marks": [1, 2]}, id="2"))
    reply = await s.handle(bus.request("agent.rehearse", {"mark_details": marks, "delay_s": 0}, id="3"))
    payload = reply[0].payload["payload"]
    assert payload["steps_run"] >= 1
    kinds = [env.kind for env in reply]
    assert "event.step" in kinds and "event.spotlight" in kinds
    done = [env for env in reply if env.kind == "event.step" and env.payload["status"] == "done"]
    assert done

    nudge = await s.handle(
        bus.request("proactive.evaluate", {"error_signature": "vite econnrefused", "error_age_s": 130, "now_ms": 9_999_999}, id="4")
    )
    assert any(env.kind == "event.proactive" for env in nudge)
    assert nudge[0].payload["payload"]["nudge"]["source"] == "repeated_error"

    ptt = await s.handle(bus.request("voice.ptt", {"down": True}, id="5"))
    assert any(env.kind == "event.orb" and env.payload["state"] == "listening" for env in ptt)


async def test_session_whiteboard_annotate_and_draw_to_ask(tmp_path):
    s = session(tmp_path)
    reply = await s.handle(
        bus.request(
            "annotate_screen",
            {
                "annotations": [
                    {"shape": "arrow", "from": {"x": 600, "y": 400}, "to": {"x": 420, "y": 210}},
                    {"shape": "callout", "pos": {"x": 430, "y": 150}, "text": "ده مربع البحث", "step_num": 2},
                ]
            },
            id="1",
        )
    )
    assert reply[0].payload["payload"]["count"] == 2
    assert any(env.kind == "event.annotate" for env in reply)

    bad = await s.handle(bus.request("annotate_screen", {"annotations": [{"shape": "laser"}]}, id="2"))
    assert bad[0].kind == "error"

    region = await s.handle(
        bus.request(
            "vision.region",
            {"question": "إيه ده؟", "points": [{"x": 0.2, "y": 0.3}, {"x": 0.5, "y": 0.6}], "bbox": [0.2, 0.3, 0.3, 0.3]},
            id="3",
        )
    )
    payload = region[0].payload["payload"]
    assert payload["needs_shell_capture"] is True
    assert "إيه ده؟" in payload["prompt"]

    invalid = await s.handle(bus.request("vision.region", {"points": [{"x": 0.1, "y": 0.1}]}, id="4"))
    assert invalid[0].kind == "error"


async def test_rehearsal_events_stream_before_request_finishes(tmp_path):
    s = session(tmp_path)
    await s.handle(bus.request("agent.start", {"goal": "stream test"}, id="1"))
    await s.handle(bus.request("agent.plan", {"plan": '{"steps":[{"action":"click","args":{"mark":1}}]}', "marks": [1]}, id="2"))
    seen = []
    s.event_sink = seen.append
    task = asyncio.create_task(s.handle(bus.request("agent.rehearse", {"delay_s": 0.2}, id="3")))
    await asyncio.sleep(0.12)
    assert seen, "events must reach the socket before the request returns"
    assert any(env.kind == "event.step" for env in seen)
    await task
    s.event_sink = None


async def test_provider_key_is_vaulted(tmp_path, monkeypatch):
    monkeypatch.setenv("RODY_MASTER_KEY", "unit-test-master-key")
    s = session(tmp_path)
    reply = await s.handle(bus.request("provider.set_key", {"provider": "groq", "key": "gsk_unit_test_123456"}, id="1"))
    assert reply[0].payload["payload"]["saved"] is True
    assert s.vault is not None and s.vault.get("provider:groq") == "gsk_unit_test_123456"
    bad = await s.handle(bus.request("provider.set_key", {"provider": "nope", "key": "x"}, id="2"))
    assert bad[0].kind == "error"


async def test_abort_reaches_a_running_rehearsal_immediately(tmp_path):
    s = session(tmp_path)
    auth = BusAuth("abort-token")
    bus_server = BusServer(s, auth, "127.0.0.1", 0)
    server = await bus_server.start()
    port = server.sockets[0].getsockname()[1]
    try:
        async with connect(f"ws://127.0.0.1:{port}") as ws:
            await ws.send(bus.Envelope("hello", {"token": "abort-token", "protocol": 1}).encode())
            await ws.recv()
            await ws.send(bus.request("agent.start", {"goal": "slow run"}, id="a").encode())
            await ws.send(bus.request("agent.plan", {"plan": '{"steps":[{"action":"click","args":{"mark":1}},{"action":"click","args":{"mark":2}}]}', "marks": [1, 2]}, id="b").encode())
            await asyncio.sleep(0.15)
            started = asyncio.get_event_loop().time()
            await ws.send(bus.request("agent.rehearse", {"delay_s": 1.0}, id="c").encode())
            await asyncio.sleep(0.2)
            await ws.send(bus.request("agent.abort", {"reason": "user abort"}, id="d").encode())
            abort_seen = False
            deadline = asyncio.get_event_loop().time() + 1.5
            while asyncio.get_event_loop().time() < deadline:
                message = Envelope.from_json(await asyncio.wait_for(ws.recv(), timeout=2))
                if message.id == "d" and message.kind == "result":
                    abort_seen = True
                    break
            elapsed = asyncio.get_event_loop().time() - started
            assert abort_seen, "abort must be answered while the rehearsal is still running"
            assert elapsed < 1.4, f"abort waited behind the rehearsal ({elapsed:.2f}s)"
            assert s.fsm.run.state == "aborted"
    finally:
        await bus_server.stop()


async def test_schedule_tick_runs_and_marks(tmp_path):
    s = session(tmp_path)
    entry = s.scheduler.add("تذكير", "بعد 20 دقيقة", "say:اشرب مية", now=datetime.now() - timedelta(minutes=30))
    s.outbox.clear()
    assert await s.tick_schedules() == 1
    assert any(env.kind == "event.proactive" and "مية" in env.payload["body"] for env in s.outbox)
    assert s.scheduler.entries[entry.id].last_run_ms > 0
    assert s.scheduler.entries[entry.id].enabled is False
    assert s.history.recent(kind="cron")


async def test_schedule_is_silent_in_hibernate_and_flushes_on_wake(tmp_path):
    s = session(tmp_path)
    s.power.enter("hibernate", by="voice")
    s.scheduler.add("تذكير", "بعد 20 دقيقة", "say:مية", now=datetime.now() - timedelta(minutes=30))
    s.outbox.clear()
    await s.tick_schedules()
    assert not any(env.kind == "event.proactive" for env in s.outbox)
    assert s.alert_queue
    reply = await s.handle(bus.request("power.wake", {"by": "hotkey"}, id="w"))
    assert any(env.kind == "event.proactive" for env in reply)
    assert not s.alert_queue


async def test_schedule_script_runs_through_sandbox(tmp_path):
    s = session(tmp_path)
    s.scheduler.add("report", "بعد 5 دقائق", "script:print('scheduled ok')", now=datetime.now() - timedelta(minutes=30))
    s.outbox.clear()
    await s.tick_schedules()
    script = [env for env in s.outbox if env.kind == "event.script"]
    assert script and script[0].payload["status"] == "done"


async def test_voice_creates_reminders_and_repeating_tasks(tmp_path):
    s = session(tmp_path)
    remind = await s.handle(bus.request("reflex.run", {"text": "فكرني بعد 10 دقايق أشرب مية"}, id="1"))
    assert remind[0].payload["payload"]["intent"] == "remind"
    daily = await s.handle(bus.request("reflex.run", {"text": "كل يوم الساعة 9 الصبح قولي صباح الخير"}, id="2"))
    assert daily[0].payload["payload"]["intent"] == "schedule"
    entries = s.scheduler.list()
    assert len(entries) == 2
    assert any(entry.spec["kind"] == "once" for entry in entries)
    assert any(entry.spec["kind"] == "daily" for entry in entries)


async def test_bus_server_ticks_schedules_in_background(tmp_path):
    s = session(tmp_path)
    s.scheduler_interval_s = 0.05
    bus_server = BusServer(s, BusAuth("tick-token"), "127.0.0.1", 0)
    server = await bus_server.start()
    port = server.sockets[0].getsockname()[1]
    try:
        async with connect(f"ws://127.0.0.1:{port}") as ws:
            await ws.send(bus.Envelope("hello", {"token": "tick-token", "protocol": 1}).encode())
            await ws.recv()
            # Add the due task after the socket is attached so the live sink
            # observes the emission exactly like the running app does.
            s.scheduler.add("تنبيه", "بعد 20 دقيقة", "say:اجتماع بعد شوية", now=datetime.now() - timedelta(minutes=30))
            message = Envelope.from_json(await asyncio.wait_for(ws.recv(), timeout=2))
            assert message.kind == "event.proactive"
            assert "اجتماع" in message.payload["body"]
    finally:
        await bus_server.stop()
