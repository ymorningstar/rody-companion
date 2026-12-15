from __future__ import annotations

import json

import pytest

from conftest import EXAMPLES
from rody.agent.planner import PlanError, build_messages, parse_plan
from rody.agent.risk import GREEN, RED, YELLOW, classify, needs_confirmation
from rody.agent.state_machine import (
    ABORTED,
    DONE,
    GHOST_REVIEW,
    PAUSED_STEER,
    PAUSED_YIELD,
    STEP,
    AgentFSM,
    InvalidTransition,
    StepRecord,
)
from rody.redact import Redactor
from rody.vision.blindfold import Blindfold
from rody.vision.clipboard import ClipResult, ClipboardReader
from rody.vision.marks import UIElement, annotate_image, build_marks, legend
from rody.vision.observer import ScreenObserver, normalize_error


# ── blindfold parity ────────────────────────────────────────────────────────

def test_blindfold_matches_shared_corpus():
    cases = json.loads((EXAMPLES / "privacy_cases.json").read_text(encoding="utf-8"))
    for case in cases:
        blind = Blindfold(case["patterns"])
        verdict = blind.classify(case["title"], case["process"])
        assert verdict.kind == case["expected"], case["name"]
        assert blind.capture_allowed(case["title"], case["process"]) == (case["expected"] == "clear")


def test_blindfold_custom_patterns_and_boundaries():
    blind = Blindfold(["payroll"])
    assert blind.classify("Company payroll dashboard", "chrome.exe").kind == "custom_pattern"
    assert blind.classify("Bankruptcy notes", "notepad.exe").kind == "clear"
    assert blind.classify("mybank.com/login", "chrome.exe").kind == "finance"


# ── marks ───────────────────────────────────────────────────────────────────

def el(name, role, rect, enabled=True, offscreen=False):
    return UIElement(name=name, role=role, rect=rect, enabled=enabled, offscreen=offscreen)


def test_marks_filter_dedupe_cap_and_order():
    elements = [
        el("Search", "EditControl", (100, 100, 300, 40)),
        el("", "edit", (100, 100, 300, 40)),  # exact duplicate wrapper
        el("Sign in", "button", (100, 200, 120, 40)),
        el("Back", "button", (500, 100, 60, 40)),
        el("Disabled", "button", (100, 300, 80, 40), enabled=False),
        el("Offscreen", "button", (100, 400, 80, 40), offscreen=True),
        el("Paragraph", "text", (100, 500, 500, 100)),  # not interactive
        el("Zero", "button", (0, 0, 0, 0)),
    ]
    marks = build_marks(elements)
    assert len(marks) == 3
    assert [m.id for m in marks] == [1, 2, 3]
    # Reading order: same row (y≈100) → x order Search(100) then Back(500), then Sign in.
    assert [m.label for m in marks][0] == "Search"
    assert "Search (edit)" in legend(marks)
    assert marks[0].as_payload()["rect"] == {"x": 100, "y": 100, "w": 300, "h": 40}
    assert marks[0].center == (250.0, 120.0)


def test_marks_cap_at_sixty():
    elements = [el(f"B{i}", "button", (i * 10, 0, 8, 8)) for i in range(80)]
    marks = build_marks(elements)
    assert len(marks) == 60
    assert marks[-1].id == 60


def test_annotate_draws_badges():
    from PIL import Image

    img = Image.new("RGB", (400, 300), (20, 20, 20))
    marks = build_marks([el("Go", "button", (50, 60, 100, 40))])
    out = annotate_image(img, marks)
    assert out.size == img.size
    assert out.getpixel((50, 60)) != (20, 20, 20)  # bracket drawn
    assert out.getpixel((52, 62)) != (20, 20, 20)  # badge drawn
    assert img.getpixel((50, 60)) == (20, 20, 20), "original untouched"


# ── observer ────────────────────────────────────────────────────────────────

def test_error_signature_normalisation():
    a = normalize_error("Error: ECONNREFUSED 127.0.0.1:5173 at C:\\app\\vite.config.ts:42")
    b = normalize_error("error econnrefused 127.0.0.1:9999 at C:\\other\\config.ts:99")
    assert a == b
    assert normalize_error("") == ""


def test_observer_first_change_interval_and_forced():
    obs = ScreenObserver(threshold=6, min_interval_ms=1000)
    first = obs.observe(0x1234, 0)
    assert first.should_capture and first.reason == "first"
    # A wildly different hash before the interval: no upload.
    second = obs.observe(0xFFFF, 500)
    assert not second.should_capture
    # Same difference after the interval: upload.
    third = obs.observe(0xFFFF, 1600)
    assert third.should_capture and third.changed
    forced = obs.observe(0xFFFF, 1700, forced=True)
    assert forced.should_capture and forced.reason == "forced"


def test_observer_blindfold_and_hibernate_stop_everything():
    obs = ScreenObserver()
    obs.observe(1, 0)
    blind = obs.observe(2, 2000, blindfolded=True)
    assert not blind.should_capture and blind.reason == "blindfolded"
    sleep = obs.observe(3, 3000, hibernating=True)
    assert not sleep.should_capture and sleep.reason == "hibernating"


def test_observer_persistent_error_becomes_nudge_candidate():
    obs = ScreenObserver(error_persist_ms=90_000)
    assert not obs.observe(1, 0, error_text="Vite proxy ECONNREFUSED 5173").proactive_candidate
    assert not obs.observe(1, 30_000, error_text="Vite proxy ECONNREFUSED 5173").proactive_candidate
    candidate = obs.observe(1, 91_000, error_text="Vite proxy ECONNREFUSED 5173")
    assert candidate.proactive_candidate
    assert "نفس الخطأ" in candidate.summary
    # A different error resets the clock.
    reset = obs.observe(1, 100_000, error_text="TypeError cannot read x")
    assert not reset.proactive_candidate


# ── clipboard ───────────────────────────────────────────────────────────────

class FakeClipboard:
    def __init__(self, text):
        self.text = text

    def read_text(self):
        return self.text


def test_clipboard_is_gated_and_redacted():
    reader = ClipboardReader(redactor=Redactor(["super-secret-value"]), backend=FakeClipboard("token=super-secret-value"))
    blocked = reader.read("Online Banking - Chase", "chrome.exe")
    assert not blocked.allowed and blocked.reason.startswith("blindfold")
    allowed = reader.read("Editor", "Code.exe")
    assert allowed.allowed and "super-secret-value" not in allowed.text
    empty = ClipboardReader(backend=FakeClipboard("")).read("x", "y")
    assert not empty.allowed and empty.reason == "empty"


# ── agent FSM ───────────────────────────────────────────────────────────────

def steps(n=2):
    return [StepRecord(i, "click", {"mark": i + 1}, "green") for i in range(n)]


def test_agent_happy_path_and_illegal_transitions():
    fsm = AgentFSM()
    with pytest.raises(InvalidTransition):
        fsm.pause_steer()
    run = fsm.start("open youtube", now_ms=100)
    assert run.state == "planning"
    fsm.set_plan(steps(2))
    assert run.state == STEP
    fsm.mark_running()
    run = fsm.complete_step()
    assert run.cursor == 1
    fsm.mark_running()
    run = fsm.complete_step()
    assert run.state == DONE
    with pytest.raises(InvalidTransition):
        fsm.complete_step()


def test_agent_steer_and_resume_preserve_history():
    fsm = AgentFSM()
    fsm.start("book a table")
    fsm.set_plan(steps(3))
    fsm.pause_steer("voice: لا استنى اكتب في المربع التاني")
    fsm.steer("لا استنى اكتب في المربع التاني")
    assert fsm.run.state == PAUSED_STEER
    assert fsm.run.steer_messages == ["لا استنى اكتب في المربع التاني"]
    fsm.resume()
    assert fsm.run.state == "planning"
    assert fsm.run.cursor == 0, "the plan restarts from a fresh plan"
    assert any(entry[1] == "paused_steer" for entry in fsm.run.history)


def test_agent_human_yield_and_abort():
    fsm = AgentFSM()
    fsm.start("fill the form")
    fsm.set_plan(steps(2))
    fsm.mark_running()
    fsm.human_yield("mouse_movement", 31.5, at_ms=900)
    assert fsm.run.state == PAUSED_YIELD
    assert fsm.run.yields[0]["displacement_px"] == 31.5
    fsm.resume_yield()
    assert fsm.run.state == "planning"
    fsm.abort("user said stop")
    assert fsm.run.state == ABORTED
    assert fsm.run.history[-1][0] == "planning"


def test_agent_ghost_review_confirmation():
    fsm = AgentFSM()
    fsm.start("send email")
    fsm.set_plan(steps(1))
    fsm.ghost_review()
    assert fsm.run.state == GHOST_REVIEW
    fsm.confirm_ghost()
    assert fsm.run.state == STEP
    fsm.ghost_review()
    fsm.reject_ghost()
    assert fsm.run.state == PAUSED_STEER


def test_agent_step_failure_aborts():
    fsm = AgentFSM()
    fsm.start("x")
    fsm.set_plan(steps(2))
    fsm.mark_running()
    run = fsm.complete_step(success=False, error="element vanished")
    assert run.state == ABORTED and run.error == "element vanished"


# ── risk ────────────────────────────────────────────────────────────────────

def test_risk_gate_levels_and_confirmation():
    assert classify("focus") == GREEN
    assert classify("click", target_name="Next page") == GREEN
    assert classify("click", target_name="Submit order") == YELLOW
    assert classify("type", text="hello") == YELLOW
    assert classify("delete") == RED
    assert classify("click", target_name="حذف الحساب") == RED
    assert classify("type", text="rm -rf /") == RED
    assert classify("key", keys="Ctrl+Alt+Del") == RED
    assert classify("key", keys="Ctrl+S") == YELLOW
    assert classify("teleport") == RED
    assert needs_confirmation(RED, trust_yellow=True) is True
    assert needs_confirmation(YELLOW, trust_yellow=True) is False
    assert needs_confirmation(YELLOW, trust_yellow=False) is True
    assert needs_confirmation(GREEN) is False


# ── planner ─────────────────────────────────────────────────────────────────

def test_plan_parsing_valid_fenced_and_auto_finish():
    raw = '```json\n{"steps":[{"action":"click","args":{"mark":2},"rationale":"افتح البحث"},{"action":"type","args":{"text":"أسعار الذهب"}}]}\n```'
    plan = parse_plan(raw, mark_ids=[1, 2, 3])
    assert [p.action for p in plan] == ["click", "type", "finish"]
    assert plan[0].risk == GREEN and plan[1].risk == YELLOW
    assert plan[0].to_step(0).index == 0


def test_plan_parsing_rejects_bad_inputs():
    with pytest.raises(PlanError):
        parse_plan("no json here")
    with pytest.raises(PlanError):
        parse_plan('{"steps":[]}')
    with pytest.raises(PlanError):
        parse_plan('{"steps":[{"action":"teleport"}]}', mark_ids=[1])
    with pytest.raises(PlanError):
        parse_plan('{"steps":[{"action":"click","args":{"mark":99}}]}', mark_ids=[1])
    with pytest.raises(PlanError):
        parse_plan('{"steps":[{"action":"type","args":{}}]}')
    with pytest.raises(PlanError):
        parse_plan('{"steps":[{"action":"wait","args":{"ms":"later"}}]}')


def test_planner_messages_include_goal_legend_and_steer():
    msgs = build_messages(
        "احجز طاولة",
        legend="1. Search (edit)\n2. Book (button)",
        history="clicked search",
        steer=["اكتب في المربع التاني"],
        screen_summary="Chrome, booking page",
    )
    assert msgs[0]["role"] == "system" and "Rody" in msgs[0]["content"]
    joined = msgs[1]["content"]
    assert "احجز طاولة" in joined and "1. Search" in joined
    assert "اكتب في المربع التاني" in joined
