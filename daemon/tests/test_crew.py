from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from rody.council import Council
from rody.errors import SkillError
from rody.orchestrator import AVENUES, Orchestrator, heuristic_plan
from rody.personas import Persona, PersonaRegistry, new_persona
from rody.self_evolve import Gift, NightShiftExplorer, SelfEvolution

# ── personas ────────────────────────────────────────────────────────────────

def test_persona_registry_defaults_and_voices(tmp_path):
    registry = PersonaRegistry(tmp_path / "PERSONAS.json")
    ids = [p.id for p in registry.list()]
    assert ids == ["rody", "ahmed", "nour"]
    assert registry.voice_for("rody", "online")["voice"] == "ar-EG-ShakirNeural"
    assert registry.voice_for("nour", "cloning")["reference"].endswith("nour.wav")
    # Unknown tier falls back instead of crashing speech.
    assert registry.voice_for("ahmed", "nope")["voice"]


def test_persona_add_persist_and_guards(tmp_path):
    path = tmp_path / "PERSONAS.json"
    registry = PersonaRegistry(path)
    custom = new_persona("Salma", role="QA engineer", prompt="You are Salma, a meticulous tester.")
    registry.add(custom)
    assert registry.get(custom.id).name == "Salma"
    reloaded = PersonaRegistry(path)
    assert reloaded.get("salma").role_specialty == "QA engineer"
    with pytest.raises(ValueError):
        registry.add(custom)
    with pytest.raises(ValueError):
        registry.delete("rody")
    assert registry.delete("salma")


def test_persona_validation():
    reg = PersonaRegistry()
    with pytest.raises(ValueError):
        reg.add(Persona(id="Bad ID", name="x", personality_prompt="y"))
    with pytest.raises(ValueError):
        reg.add(Persona(id="okay", name="", personality_prompt="y"))


# ── council ─────────────────────────────────────────────────────────────────

class FakeGateway:
    def __init__(self, delay: float = 0.001):
        self.calls = 0
        self.delay = delay

    async def chat(self, role, messages, max_tokens=100):
        self.calls += 1
        await asyncio.sleep(self.delay)
        system = messages[0]["content"]
        name = "Rody" if "You are Rody" in system else "Ahmed" if "You are Ahmed" in system else "Nour"
        return SimpleNamespace(text=json.dumps({"spoken_reply": f"{name}: رأيي في الموضوع", "mood": "playful"}))


class FakeSpeaker:
    def __init__(self):
        self.said = []
        self.interrupts = 0

    async def say(self, text, persona=None, mood="neutral", humor_dial=0.5):
        self.said.append((persona, text, mood))
        return 1

    def interrupt(self):
        self.interrupts += 1


async def test_council_turns_parallel_think_sequential_speak():
    speaker = FakeSpeaker()
    council = Council(PersonaRegistry(), FakeGateway(), speaker)
    events = []
    turns = await council.run("Rust vs TypeScript for the gateway", ["rody", "ahmed", "nour"], rounds=2, on_event=events.append)
    assert len(turns) == 6
    assert [t.persona_id for t in turns[:3]] == ["rody", "ahmed", "nour"]
    assert [p for p, _t, _m in speaker.said] == [t.persona_id for t in turns]
    assert all(m == "playful" for *_rest, m in speaker.said)
    phases = [e["phase"] for e in events]
    assert phases[0] == "start" and phases[-1] == "end"
    assert phases.count("turn") == 6


async def test_council_barge_in_stops_mid_debate():
    speaker = FakeSpeaker()
    council = Council(PersonaRegistry(), FakeGateway(delay=0.05), speaker)
    task = asyncio.create_task(council.run("topic", ["rody", "ahmed", "nour"], rounds=3))
    await asyncio.sleep(0.06)
    council.barge_in()
    turns = await task
    assert council.interrupted
    assert speaker.interrupts == 1
    assert len(turns) < 9


async def test_council_skips_failed_persona():
    class FlakyGateway(FakeGateway):
        async def chat(self, role, messages, max_tokens=100):
            if "Ahmed" in messages[0]["content"]:
                raise RuntimeError("provider down")
            return await super().chat(role, messages, max_tokens)

    turns = await Council(PersonaRegistry(), FlakyGateway()).run("topic", ["rody", "ahmed", "nour"])
    assert [t.persona_id for t in turns] == ["rody", "nour"]


# ── orchestrator ────────────────────────────────────────────────────────────

def test_heuristic_plan_covers_avenues_and_asks_when_vague():
    plan = heuristic_plan("build me something")
    assert plan.questions
    assert {item.avenue for item in plan.plan} == {"tool", "uia", "sandbox"}
    assert all(item.avenue in AVENUES for item in plan.plan)
    rich = heuristic_plan("build a pricing dashboard from the orders CSV and deploy a preview")
    assert rich.questions == []


async def test_orchestrator_plan_and_checkpoint_resume(tmp_path):
    state_path = tmp_path / "STATE.json"

    class PlanGateway:
        async def chat(self, role, messages, max_tokens=700):
            assert role == "deep_worker"
            return SimpleNamespace(
                text='```json\n{"questions": [], "steps": ['
                '{"avenue": "research", "action": "read the docs"},'
                '{"avenue": "sandbox", "action": "write the parser and tests"},'
                '{"avenue": "uia", "action": "open the dashboard"}]}\n```'
            )

    orch = Orchestrator(state_path, PlanGateway())
    state = await orch.plan("build the pricing dashboard")
    assert [item.avenue for item in state.plan] == ["research", "sandbox", "uia"]
    assert state.pending == 3
    orch.checkpoint(state, 0, artifact="notes.md")
    # Simulated crash: a fresh instance resumes with completed work intact.
    resumed = Orchestrator(state_path).resume()
    assert resumed is not None
    assert resumed.completed == [0]
    assert resumed.pending == 2
    assert resumed.artifacts == ["notes.md"]
    orch.checkpoint(resumed, 1)
    assert resumed.completed == [0, 1]


async def test_orchestrator_falls_back_without_gateway(tmp_path):
    class BrokenGateway:
        async def chat(self, role, messages, max_tokens=700):
            raise RuntimeError("no key")

    orch = Orchestrator(tmp_path / "STATE.json", BrokenGateway())
    state = await orch.plan("do something useful on this machine")
    assert state.plan and state.plan[0].avenue == "tool"


# ── night shift ─────────────────────────────────────────────────────────────

def test_night_shift_respects_allowlist_and_secrets(tmp_path):
    allowed = tmp_path / "notes"
    allowed.mkdir()
    (allowed / "ideas.md").write_text("build a dashboard", encoding="utf-8")
    (allowed / ".env").write_text("OPENAI_API_KEY=sk-abcdefghijklmnop123456", encoding="utf-8")
    (allowed / "logo.png").write_bytes(b"\x89PNG")
    outside = tmp_path / "outside.md"
    outside.write_text("must not be read", encoding="utf-8")
    gifts_dir = tmp_path / "gifts"
    explorer = NightShiftExplorer([allowed], gifts_dir)
    assert explorer.collect() == []  # disabled until opted in
    explorer.enable(True)
    context = explorer.collect()
    names = {Path(item["path"]).name for item in context}
    assert names == {"ideas.md"}
    gift = explorer.build_gift(context)
    target = explorer.save(gift)
    assert (target / "index.html").exists()
    html = (target / "index.html").read_text(encoding="utf-8")
    assert "ideas.md" in html
    assert "sk-abcdefghijklmnop" not in html
    assert explorer.list_gifts()[0]["accepted"] is False


def test_gift_accept_copies_with_backup(tmp_path):
    explorer = NightShiftExplorer([tmp_path], tmp_path / "gifts")
    explorer.enable(True)
    gift = Gift(slug="gift-abc", title="Dashboard", summary="x", files={"index.html": "<h1>new</h1>"})
    explorer.save(gift)
    destination = tmp_path / "dest"
    destination.mkdir()
    (destination / "index.html").write_text("old", encoding="utf-8")
    applied = explorer.accept("gift-abc", destination)
    assert (destination / "index.html").read_text(encoding="utf-8") == "<h1>new</h1>"
    assert (destination / "index.html.bak").read_text(encoding="utf-8") == "old"
    assert applied and explorer.list_gifts()[0]["accepted"] is True


# ── self evolution ──────────────────────────────────────────────────────────

async def test_self_evolution_applies_only_on_green(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    calls = []

    async def green(command):
        calls.append(command)
        return True, "ok"

    evo = SelfEvolution(root, green, gates=[["pytest"], ["tsc"]])
    result = await evo.propose("add plugin", {"plugins/demo/plugin.py": "VALUE = 1\n"}, branch_slug="self-evo/demo")
    assert result["status"] == "applied"
    assert (root / "plugins/demo/plugin.py").exists()
    assert [c[0] for c in calls] == ["pytest", "tsc"]
    assert evo.rollback("self-evo/demo")


async def test_self_evolution_rolls_back_on_red(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()

    async def red(command):
        return False, "assertion failed"

    evo = SelfEvolution(root, red, gates=[["pytest"]])
    result = await evo.propose("bad plugin", {"plugins/bad/plugin.py": "BROKEN\n"})
    assert result["status"] == "rolled_back"
    assert not (root / "plugins/bad/plugin.py").exists()


async def test_self_evolution_rejects_path_escape(tmp_path):
    evo = SelfEvolution(tmp_path / "repo", lambda cmd: asyncio.sleep(0, result=(True, "")), gates=[])
    with pytest.raises(SkillError):
        await evo.propose("escape", {"../outside.py": "x = 1\n"})
