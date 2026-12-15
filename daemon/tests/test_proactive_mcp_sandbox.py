from __future__ import annotations

import sys
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from rody.errors import McpError, SandboxError, ToolNotAllowed
from rody.listening import ListeningController
from rody.mcp.client import McpClient
from rody.mcp.connectors import CalendarConnector, FilesystemConnector, WebSearchConnector
from rody.memory.co_evolve import CoEvolution
from rody.memory.extractor import MemoryExtractor
from rody.memory.store import MemoryStore
from rody.memory.twin import Twin
from rody.power import HIBERNATE, PowerController
from rody.proactive.cron import Scheduler, next_run, parse_schedule
from rody.proactive.engine import ProactiveEngine, Signal
from rody.sandbox import Sandbox
from rody.skills_forge import (
    RecordedStep,
    dry_run,
    export_skill_md,
    forge,
    import_skill_md,
    load,
    save,
)

# ── proactive ───────────────────────────────────────────────────────────────

def engine(**kwargs):
    return ProactiveEngine(**kwargs)


def test_proactive_thresholds_and_cooldown():
    p = engine(cooldown_min=10)
    assert p.evaluate(Signal()) is None
    nudge = p.evaluate(Signal(error_signature="vite econnrefused", error_age_s=130, now_ms=1000))
    assert nudge and nudge.source == "repeated_error" and nudge.confidence > 0.7
    # Cooldown blocks the next one.
    assert p.evaluate(Signal(error_signature="vite econnrefused", error_age_s=200, now_ms=2000)) is None
    assert p.evaluate(Signal(idle_s=80 * 60, now_ms=11 * 60_000)).source == "idle_break"
    assert p.evaluate(Signal(focus_app="Code", focus_s=26 * 60, now_ms=22 * 60_000)).source == "focus_shift"


def test_proactive_suppressions(tmp_path):
    power = PowerController()
    listening = ListeningController("wake_word")
    p = engine(power=power, listening=listening)
    Signal(error_signature="boom", error_age_s=200, now_ms=1000)
    assert p.evaluate(Signal(error_signature="boom", error_age_s=200, call_active=True, now_ms=1000)) is None
    assert p.evaluate(Signal(error_signature="boom", error_age_s=200, media_playing=True, now_ms=1000)) is None
    assert p.evaluate(Signal(error_signature="boom", error_age_s=200, now_ms=1000, call_active=False)) is not None
    power.enter(HIBERNATE, by="voice")
    assert p.evaluate(Signal(error_signature="boom", error_age_s=200, now_ms=10 * 60_000)) is None
    power.wake("hotkey")
    listening.snooze(30, now_ms=0)
    assert p.evaluate(Signal(error_signature="boom", error_age_s=200, now_ms=20 * 60_000)) is None


def test_proactive_uses_backoff(tmp_path):
    co = CoEvolution(MemoryExtractor(MemoryStore(tmp_path / "m.db"), Twin(tmp_path / "t.json")))
    co.record_nudge("dismissed")
    co.record_nudge("dismissed")
    p = engine(cooldown_fn=co.nudge_cooldown_minutes)
    assert p.evaluate(Signal(idle_s=80 * 60, now_ms=1)) is not None
    # 40-minute backoff blocks a nudge at 30 minutes.
    assert p.evaluate(Signal(idle_s=80 * 60, now_ms=30 * 60_000)) is None
    assert p.evaluate(Signal(idle_s=80 * 60, now_ms=41 * 60_000)) is not None


# ── cron ────────────────────────────────────────────────────────────────────

def test_cron_parsing_arabic_and_english():
    daily = parse_schedule("كل يوم الساعة 9 الصبح")
    assert daily.kind == "daily" and daily.hour == 9
    evening = parse_schedule("every day at 9 pm")
    assert evening.hour == 21
    weekly = parse_schedule("كل يوم الاتنين الساعة 10 بالليل")
    assert weekly.kind == "weekly" and weekly.weekday == 0 and weekly.hour == 22
    interval = parse_schedule("كل 15 دقيقة")
    assert interval.kind == "interval" and interval.minutes == 15
    assert parse_schedule("كل ساعة").minutes == 60
    assert parse_schedule("every hour").minutes == 60
    assert parse_schedule("اعمل حاجة") is None


def test_next_run_semantics():
    base = datetime(2026, 12, 15, 10, 30)  # a Tuesday
    assert next_run(parse_schedule("every 15 minutes"), base) == base + timedelta(minutes=15)
    daily = next_run(parse_schedule("every day at 9 am"), base)
    assert daily.date() == base.date() + timedelta(days=1)
    weekly = next_run(parse_schedule("every monday at 8 am"), base)
    assert weekly.weekday() == 0 and weekly.hour == 8
    assert weekly > base


def test_scheduler_persists_and_fires(tmp_path):
    path = tmp_path / "cron.json"
    sched = Scheduler(path)
    entry = sched.add("morning brief", "كل يوم الساعة 9 الصبح", "brief", now=datetime(2026, 12, 15, 8, 0))
    assert sched.list()[0].id == entry.id
    due_at = entry.next_run_ms + 1000
    assert [e.id for e in sched.due(due_at)] == [entry.id]
    sched.mark_run(entry.id, now_ms=due_at)
    assert sched.due(due_at + 1000) == []
    reopened = Scheduler(path)
    assert reopened.list()[0].last_run_ms == due_at
    assert reopened.set_enabled(entry.id, False)
    assert reopened.due(due_at + 10 ** 9) == []
    assert reopened.remove(entry.id)


# ── MCP ─────────────────────────────────────────────────────────────────────

async def test_mcp_stdio_handshake_and_redaction():
    server = Path(__file__).parent / "fixtures" / "mcp_echo_server.py"
    async with McpClient([sys.executable, str(server)], timeout=15) as client:
        assert client.server_info["name"] == "echo"
        assert sorted(t.name for t in client.tools) == ["echo", "leak"]
        result = await client.call_tool("echo", {"text": "مرحبا"})
        assert "مرحبا" in result
        leaked = await client.call_tool("leak", {})
        assert "sk-abcdefghijklmnopqrstuvwx" not in leaked
        assert "[REDACTED]" in leaked
        with pytest.raises(McpError):
            await client.call_tool("missing", {})


# ── connectors ──────────────────────────────────────────────────────────────

def test_filesystem_connector_jail_and_secrets(tmp_path):
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "todo.md").write_text("buy milk", encoding="utf-8")
    (tmp_path / ".env").write_text("SECRET=1", encoding="utf-8")
    conn = FilesystemConnector(tmp_path)
    assert "buy milk" in conn.read_text("notes/todo.md")
    with pytest.raises(ToolNotAllowed):
        conn.read_text("../outside.txt")
    with pytest.raises(ToolNotAllowed):
        conn.read_text(".env")
    with pytest.raises(ToolNotAllowed):
        conn.read_text(str(tmp_path / "notes" / "todo.md"))
    items = conn.list_dir("notes")
    assert items[0]["name"] == "todo.md"
    written = conn.write_text("notes/new.md", "hello")
    assert written.read_text(encoding="utf-8") == "hello"


def test_calendar_ics_parsing():
    ics = "\r\n".join([
        "BEGIN:VCALENDAR",
        "BEGIN:VEVENT",
        "UID:abc-123",
        "SUMMARY:Standup with the team",
        "DTSTART:20261215T090000",
        "DTEND:20261215T091500",
        "LOCATION:Discord",
        "END:VEVENT",
        "END:VCALENDAR",
    ])
    events = CalendarConnector().parse_ics(ics)
    assert len(events) == 1
    event = events[0]
    assert event.summary == "Standup with the team"
    assert event.start.startswith("2026-12-15T09:00")
    assert event.location == "Discord"


def test_web_search_parser():
    html = (
        '<a class="result__a" href="https://example.com/a">Example <b>A</b></a>'
        '<a class="result__snippet" href="#">A snippet</a>'
        '<a class="result__a" href="https://example.com/b">Example B</a>'
    )
    results = WebSearchConnector.parse_results(html)
    assert results[0]["url"] == "https://example.com/a"
    assert results[0]["title"] == "Example A"
    assert results[0]["snippet"] == "A snippet"
    assert len(results) == 2


# ── sandbox ─────────────────────────────────────────────────────────────────

async def test_sandbox_runs_real_python_and_captures(tmp_path):
    sandbox = Sandbox(tmp_path / "ws", timeout_s=10)
    run = await sandbox.run("print('hello from rody')", name="hello")
    assert run.status == "done" and run.exit_code == 0
    assert "hello from rody" in run.lines
    assert Path(run.path).exists()
    failed = await sandbox.run("raise SystemExit(3)", name="fail")
    assert failed.status == "failed" and failed.exit_code == 3


async def test_sandbox_lint_blocks_syntax_errors(tmp_path):
    sandbox = Sandbox(tmp_path / "ws")
    run = await sandbox.run("def broken(: pass", name="broken")
    assert run.status == "failed"
    assert any("lint" in line for line in run.lines)


async def test_sandbox_timeout_and_environ_strip(tmp_path, monkeypatch):
    monkeypatch.setenv("RODY_SECRET_TOKEN", "must-not-leak")
    sandbox = Sandbox(tmp_path / "ws", timeout_s=1)
    slow = await sandbox.run("import time; time.sleep(5)", name="slow")
    assert slow.status == "timeout"
    env_probe = await sandbox.run(
        "import os; print(os.environ.get('RODY_SECRET_TOKEN', 'missing'))", name="env"
    )
    assert env_probe.lines == ["missing"]


async def test_sandbox_output_cap_and_name_sanitising(tmp_path):
    sandbox = Sandbox(tmp_path / "ws", max_output_bytes=500)
    code = "print('x' * 200)\n" * 50
    run = await sandbox.run(code, name="../../evil")
    assert run.truncated
    assert len("\n".join(run.lines).encode()) <= 500
    assert run.name == "evil"
    assert Path(run.path).resolve().is_relative_to((tmp_path / "ws").resolve())


async def test_sandbox_rejects_unknown_language(tmp_path):
    sandbox = Sandbox(tmp_path / "ws")
    with pytest.raises(SandboxError):
        await sandbox.run("echo hi", lang="ruby")


# ── skill forge ─────────────────────────────────────────────────────────────

class FakeRuntime:
    def __init__(self):
        self.calls = []

    def click(self, target):
        self.calls.append(("click", target))
        return True

    def type_text(self, text):
        self.calls.append(("type", text))
        return True

    def key(self, keys):
        self.calls.append(("key", keys))
        return True

    def wait(self, ms):
        self.calls.append(("wait", ms))
        return True

    def open(self, app):
        self.calls.append(("open", app))
        return True


def test_forge_generates_runnable_skill():
    steps = [
        RecordedStep("open", {"app": "code"}, "افتح المحرر", target_name=""),
        RecordedStep("click", {"name": "Search"}, "ادخل على البحث", target_name="Search"),
        RecordedStep("type", {"text": "print('hello')"}, "اكتب الكود"),
        RecordedStep("key", {"keys": "Ctrl+S"}, "احفظ"),
    ]
    skill = forge("Hello World in VS Code", "open the editor and save a hello script", steps, known_elements={"Search"})
    assert skill.status == "saved"
    assert "def run(runtime)" in skill.script
    compile(skill.script, "<test>", "exec")
    runtime = FakeRuntime()
    results = dry_run(skill, runtime)
    assert len(results) == 4
    assert runtime.calls[0] == ("open", "code")
    assert ("click", "Search") in runtime.calls
    assert ("type", "print('hello')") in runtime.calls


def test_forge_demotes_unknown_elements_to_draft():
    steps = [RecordedStep("click", {"name": "Ghost button"}, "غير موجود", target_name="Ghost button")]
    skill = forge("ghost", "click a thing", steps, known_elements={"Search", "Submit"})
    assert skill.status == "draft"


def test_skill_save_load_and_markdown_roundtrip(tmp_path):
    steps = [RecordedStep("click", {"name": "Search"}, "بحث", target_name="Search"),
             RecordedStep("type", {"text": "rody"}, "اكتب")]
    skill = forge("Search Rody", "search for rody", steps)
    target = save(skill, tmp_path / "skills")
    for filename in ("SKILL.md", "workflow.yaml", "run.py", "skill.json"):
        assert (target / filename).exists()
    loaded = load(tmp_path / "skills", skill.slug)
    assert loaded and loaded.name == "Search Rody" and loaded.step_count == 2
    markdown = export_skill_md(skill)
    imported = import_skill_md(markdown)
    assert imported.name == "Search Rody"
    assert imported.goal == "search for rody"
    assert [step.action for step in imported.steps] == ["click", "type"]
    assert imported.status == "imported"


def test_one_shot_delays_arabic_and_english(tmp_path):
    now = datetime(2026, 12, 15, 10, 0)
    ar = parse_schedule("بعد 20 دقيقة", now)
    assert ar.kind == "once" and ar.at_ms == int((now + timedelta(minutes=20)).timestamp() * 1000)
    en = parse_schedule("after 1 hour", now)
    assert en.kind == "once" and en.minutes == 60
    words = parse_schedule("فكرني بعد نص ساعة", now)
    assert words.kind == "once" and words.minutes == 30
    tonight = parse_schedule("النهاردة الساعة 10 بليل مرة واحدة", now)
    assert tonight.kind == "once" and tonight.hour == 22
    assert next_run(ar, now) == datetime.fromtimestamp(ar.at_ms / 1000)
    sched = Scheduler(tmp_path / "cron.json")
    entry = sched.add("تذكير", "بعد 10 دقائق", "say:اشرب مية", now=now)
    assert entry.next_run_ms > 0
    sched.mark_run(entry.id, now_ms=int((now + timedelta(minutes=11)).timestamp() * 1000))
    assert sched.entries[entry.id].enabled is False
    assert sched.due(int((now + timedelta(days=1)).timestamp() * 1000)) == []
