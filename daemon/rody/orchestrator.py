"""First-principles orchestrator with crash-safe checkpoints.

Rody does not ship a recipe per request. Given any goal it plans across four
avenues — existing tools/extensions it can recommend, UIA+ browser
collaboration, composed code in the sandbox, and research — asks clarifying
questions when the goal is vague, and writes STATE.json after every completed
step so a crash resumes exactly where it stopped.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .agent.planner import FENCE

AVENUES = ("tool", "uia", "sandbox", "research")

PLAN_PROMPT = """You are Rody's long-horizon orchestrator. Plan the smallest path to the
user's goal across these avenues:
- tool: an existing CLI/extension/package Rody should find and recommend or install
- uia: drive an app or browser with UIAutomation + Set-of-Mark
- sandbox: compose multi-file code with tests inside the sandbox
- research: read documentation / search before acting

Reply as JSON: {"questions": [...], "steps": [{"avenue": "...", "action": "...", "detail": "..."}]}
Ask at most two questions, and only when the goal is genuinely ambiguous.
"""


@dataclass
class PlanItem:
    avenue: str
    action: str
    detail: str = ""
    status: str = "pending"


@dataclass
class GoalState:
    run_id: str
    goal: str
    plan: list[PlanItem] = field(default_factory=list)
    completed: list[int] = field(default_factory=list)
    artifacts: list[str] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)
    updated_ms: int = 0

    def snapshot(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def pending(self) -> int:
        return len(self.plan) - len(self.completed)


def heuristic_plan(goal: str) -> GoalState:
    """A real deterministic plan for when no model is configured."""
    run_id = f"goal-{uuid.uuid4().hex[:6]}"
    vague = len(goal.split()) < 4
    questions = ["إيه النتيجة اللي عايزها بالظبط؟", "في أداة معينة بتحب تستخدمها؟"] if vague else []
    plan = [
        PlanItem("tool", "search existing tools/extensions", f"look for a vetted tool that already solves: {goal}"),
        PlanItem("uia", "drive the relevant app or browser", "use UIA + Set-of-Mark to operate the real interface"),
        PlanItem("sandbox", "compose code and tests if no tool fits", "write the smallest working solution inside the sandbox"),
    ]
    return GoalState(run_id=run_id, goal=goal, plan=plan, questions=questions, updated_ms=int(time.time() * 1000))


class Orchestrator:
    def __init__(self, state_path: Path | str, gateway: Any = None, history: Any = None) -> None:
        self.state_path = Path(state_path)
        self.gateway = gateway
        self.history = history

    def load(self) -> GoalState | None:
        if not self.state_path.exists():
            return None
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            plan = [PlanItem(**item) for item in data.get("plan", [])]
            return GoalState(
                run_id=data["run_id"],
                goal=data["goal"],
                plan=plan,
                completed=list(data.get("completed", [])),
                artifacts=list(data.get("artifacts", [])),
                questions=list(data.get("questions", [])),
                updated_ms=int(data.get("updated_ms", 0)),
            )
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def save(self, state: GoalState) -> GoalState:
        state.updated_ms = int(time.time() * 1000)
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        tmp.write_text(json.dumps(state.snapshot(), ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.state_path)
        return state

    def parse_plan(self, goal: str, raw: str) -> GoalState:
        match = FENCE.search(raw)
        payload = match.group(1).strip() if match else raw[raw.find("{") : raw.rfind("}") + 1]
        try:
            data = json.loads(payload)
        except ValueError:
            data = {}
        steps = data.get("steps") if isinstance(data, dict) else None
        if not isinstance(steps, list) or not steps:
            return self.save(heuristic_plan(goal))
        plan: list[PlanItem] = []
        for step in steps[:12]:
            if not isinstance(step, dict):
                continue
            avenue = str(step.get("avenue", "")).lower()
            if avenue not in AVENUES:
                continue
            plan.append(PlanItem(avenue, str(step.get("action", ""))[:200], str(step.get("detail", ""))[:400]))
        if not plan:
            return self.save(heuristic_plan(goal))
        questions = [str(q)[:200] for q in (data.get("questions") or [])][:2]
        state = GoalState(
            run_id=f"goal-{uuid.uuid4().hex[:6]}",
            goal=goal,
            plan=plan,
            questions=questions,
            updated_ms=int(time.time() * 1000),
        )
        return self.save(state)

    async def plan(self, goal: str, context: str = "") -> GoalState:
        goal = goal.strip()
        if not goal:
            raise ValueError("a goal is required")
        if self.gateway is None:
            return self.save(heuristic_plan(goal))
        messages = [
            {"role": "system", "content": PLAN_PROMPT},
            {"role": "user", "content": f"Goal: {goal}\nContext:\n{context or '(none)'}"},
        ]
        try:
            result = await self.gateway.chat("deep_worker", messages, max_tokens=700)
        except Exception:
            return self.save(heuristic_plan(goal))
        return self.parse_plan(goal, getattr(result, "text", ""))

    def checkpoint(self, state: GoalState, index: int, artifact: str | None = None) -> GoalState:
        if index not in state.completed:
            state.completed.append(index)
        if 0 <= index < len(state.plan):
            state.plan[index].status = "done"
        if artifact and artifact not in state.artifacts:
            state.artifacts.append(artifact)
        if self.history is not None:
            self.history.record(
                "task", state.goal,
                body=state.plan[index].action if 0 <= index < len(state.plan) else "",
                ref=state.run_id, status="done",
            )
        return self.save(state)

    def finish(self, state: GoalState) -> GoalState:
        state.plan = [item for item in state.plan]
        return self.save(state)

    def resume(self) -> GoalState | None:
        state = self.load()
        if state is None:
            return None
        if state.pending <= 0:
            return state
        return state
