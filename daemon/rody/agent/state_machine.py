"""Interruptible computer-use run state machine.

`IDLE → PLANNING → STEP → (GHOST_REVIEW) → … → DONE`, with three ways to stop
mid-flight: steer (user edits the goal), human yield (physical mouse/keyboard)
and abort. Every illegal transition raises, so the HUD can never show a run in
a state the executor did not actually reach.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field

from ..errors import RodyError

IDLE = "idle"
PLANNING = "planning"
STEP = "step"
PAUSED_STEER = "paused_steer"
PAUSED_YIELD = "paused_yield"
PAUSED_HANDOFF = "paused_handoff"
GHOST_REVIEW = "ghost_review"
DONE = "done"
ABORTED = "aborted"

ACTIVE = frozenset({PLANNING, STEP, PAUSED_STEER, PAUSED_YIELD, PAUSED_HANDOFF, GHOST_REVIEW})

TRANSITIONS: dict[str, frozenset[str]] = {
    IDLE: frozenset({PLANNING}),
    PLANNING: frozenset({STEP, DONE, PAUSED_HANDOFF, ABORTED}),
    STEP: frozenset({STEP, DONE, PAUSED_STEER, PAUSED_YIELD, PAUSED_HANDOFF, GHOST_REVIEW, ABORTED}),
    GHOST_REVIEW: frozenset({STEP, PAUSED_STEER, ABORTED}),
    PAUSED_STEER: frozenset({PLANNING, STEP, ABORTED}),
    PAUSED_YIELD: frozenset({PLANNING, STEP, PAUSED_STEER, PAUSED_HANDOFF, ABORTED}),
    # A human handoff is never auto-resolved: only the user hands back.
    PAUSED_HANDOFF: frozenset({PLANNING, STEP, ABORTED}),
    DONE: frozenset({PLANNING}),
    ABORTED: frozenset({PLANNING}),
}


class InvalidTransition(RodyError):
    code = 5061


@dataclass
class StepRecord:
    index: int
    action: str
    args: dict[str, object]
    risk: str
    status: str = "pending"  # pending | running | done | failed | skipped | yielded
    rationale: str = ""


@dataclass
class AgentRun:
    run_id: str
    goal: str
    state: str = PLANNING
    plan: list[StepRecord] = field(default_factory=list)
    cursor: int = 0
    steer_messages: list[str] = field(default_factory=list)
    yields: list[dict[str, object]] = field(default_factory=list)
    history: list[tuple[str, str, str]] = field(default_factory=list)
    created_ms: int = 0
    finished_ms: int = 0
    error: str = ""

    @property
    def active(self) -> bool:
        return self.state in ACTIVE

    @property
    def total_steps(self) -> int:
        return len(self.plan)

    @property
    def pending(self) -> int:
        return max(0, self.total_steps - self.cursor)

    def snapshot(self) -> dict[str, object]:
        return {
            "run_id": self.run_id,
            "goal": self.goal,
            "state": self.state,
            "cursor": self.cursor,
            "total": self.total_steps,
            "steer": list(self.steer_messages),
            "yields": list(self.yields),
            "error": self.error,
        }


class AgentFSM:
    def __init__(self) -> None:
        self.run: AgentRun | None = None

    # ── helpers ────────────────────────────────────────────────────────────
    def _require(self) -> AgentRun:
        if self.run is None:
            raise InvalidTransition("no active run")
        return self.run

    def _go(self, to: str, reason: str = "") -> AgentRun:
        run = self._require()
        if to not in TRANSITIONS.get(run.state, frozenset()):
            raise InvalidTransition(f"illegal agent transition {run.state} -> {to}")
        run.history.append((run.state, to, reason))
        run.state = to
        return run

    # ── lifecycle ──────────────────────────────────────────────────────────
    def start(self, goal: str, run_id: str | None = None, now_ms: int | None = None) -> AgentRun:
        if self.run is not None and self.run.active:
            raise InvalidTransition("a run is already active")
        run_id = run_id or f"run-{uuid.uuid4().hex[:8]}"
        now_ms = int(time.time() * 1000) if now_ms is None else now_ms
        self.run = AgentRun(run_id=run_id, goal=goal, created_ms=now_ms)
        return self.run

    def set_plan(self, steps: list[StepRecord]) -> AgentRun:
        run = self._go(STEP, "plan ready")
        run.plan = steps
        run.cursor = 0
        return run

    def current_step(self) -> StepRecord | None:
        run = self._require()
        if 0 <= run.cursor < len(run.plan):
            return run.plan[run.cursor]
        return None

    def mark_running(self) -> StepRecord:
        step = self.current_step()
        if step is None:
            raise InvalidTransition("no step to run")
        step.status = "running"
        return step

    def complete_step(self, success: bool = True, error: str = "") -> AgentRun:
        run = self._require()
        if run.state != STEP:
            raise InvalidTransition(f"cannot complete a step from {run.state}")
        step = self.current_step()
        if step is not None:
            step.status = "done" if success else "failed"
        if not success:
            run.error = error
            run.state = ABORTED
            run.history.append((STEP, ABORTED, error or "step failed"))
            run.finished_ms = int(time.time() * 1000)
            return run
        run.cursor += 1
        if run.cursor >= run.total_steps:
            run.state = DONE
            run.history.append((STEP, DONE, "plan complete"))
            run.finished_ms = int(time.time() * 1000)
        return run

    # ── interruptions ──────────────────────────────────────────────────────
    def pause_steer(self, reason: str = "user") -> AgentRun:
        return self._go(PAUSED_STEER, reason)

    def steer(self, text: str) -> AgentRun:
        run = self._require()
        if run.state != PAUSED_STEER:
            raise InvalidTransition("steer only while paused for steering")
        run.steer_messages.append(text)
        return run

    def resume(self) -> AgentRun:
        run = self._require()
        if run.state not in {PAUSED_STEER, PAUSED_YIELD}:
            raise InvalidTransition(f"cannot resume from {run.state}")
        return self._go(PLANNING, "resume")

    def human_yield(self, reason: str, displacement_px: float = 0.0, at_ms: int = 0) -> AgentRun:
        run = self._require()
        if run.state not in {STEP, PLANNING, GHOST_REVIEW}:
            raise InvalidTransition(f"cannot yield from {run.state}")
        run.yields.append({"reason": reason, "displacement_px": displacement_px, "at_ms": at_ms})
        return self._go(PAUSED_YIELD, reason)

    def resume_yield(self) -> AgentRun:
        run = self._require()
        if run.state != PAUSED_YIELD:
            raise InvalidTransition("not paused by a human yield")
        return self._go(PLANNING, "human stood down")

    # ── explicit human handoff (login / 2FA / CAPTCHA) ────────────────────
    def hand_off(self, reason: str = "login_required") -> AgentRun:
        """Stop at a human-only gate. Rody never solves CAPTCHAs, 2FA or passkeys."""
        run = self._require()
        if run.state not in {STEP, PLANNING, PAUSED_YIELD}:
            raise InvalidTransition(f"cannot hand off from {run.state}")
        run.yields.append({"reason": reason, "displacement_px": 0.0, "at_ms": int(time.time() * 1000)})
        return self._go(PAUSED_HANDOFF, reason)

    def hand_back(self) -> AgentRun:
        """The user finished the manual step and gave control back."""
        run = self._require()
        if run.state != PAUSED_HANDOFF:
            raise InvalidTransition("nothing is waiting for a hand back")
        return self._go(PLANNING, "human handed back")

    # ── ghost rehearsal ────────────────────────────────────────────────────
    def ghost_review(self) -> AgentRun:
        return self._go(GHOST_REVIEW, "awaiting confirmation")

    def confirm_ghost(self) -> AgentRun:
        if self._require().state != GHOST_REVIEW:
            raise InvalidTransition("no ghost preview awaiting confirmation")
        return self._go(STEP, "confirmed")

    def reject_ghost(self, reason: str = "user rejected") -> AgentRun:
        return self._go(PAUSED_STEER, reason)

    def abort(self, reason: str = "aborted") -> AgentRun:
        run = self._require()
        if run.state not in ACTIVE:
            raise InvalidTransition(f"cannot abort from {run.state}")
        previous = run.state
        run.state = ABORTED
        run.error = reason
        run.history.append((previous, ABORTED, reason))
        run.finished_ms = int(time.time() * 1000)
        return run
