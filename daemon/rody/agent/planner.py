"""Planner prompt construction and strict parsing of model plans.

Models are asked for one JSON object per step. Parsing strips code fences,
validates every action against the executor's action space, and rejects a plan
that references a mark which does not exist — a hallucinated click is worse
than a failed plan.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from ..errors import RodyError
from .risk import classify
from .state_machine import StepRecord

ACTIONS = {"click", "type", "key", "scroll", "focus", "open", "wait", "finish"}

FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)

SYSTEM_PROMPT = """You are Rody, a Windows computer-use agent. You see the desktop through
numbered Set-of-Mark badges over UIAutomation elements and a screenshot.

Rules:
- Reply with ONE JSON object: {"steps": [{"action": ..., "args": {...}, "rationale": "..."}]}
- Actions: click(mark), type(text[, mark]), key(keys), scroll(direction,amount),
  focus(window), open(app), wait(ms), finish(summary).
- Use only mark ids present in the legend. Never invent coordinates.
- Write rationale in the user's language (Egyptian Arabic preferred).
- Prefer the smallest safe plan; stop at finish().
"""


class PlanError(RodyError):
    code = 5062


@dataclass
class PlannedAction:
    action: str
    args: dict[str, Any]
    rationale: str = ""
    risk: str = ""
    raw: dict[str, Any] = field(default_factory=dict)

    def to_step(self, index: int) -> StepRecord:
        return StepRecord(index=index, action=self.action, args=dict(self.args), risk=self.risk or classify(self.action, text=str(self.args.get("text", ""))), rationale=self.rationale)


def _strip_fence(raw: str) -> str:
    match = FENCE.search(raw)
    if match:
        return match.group(1).strip()
    start = raw.find("{")
    end = raw.rfind("}")
    if start >= 0 and end > start:
        return raw[start : end + 1]
    raise PlanError("no JSON object found in the model reply")


def _validate(action: dict[str, Any], mark_ids: set[int] | None) -> PlannedAction:
    name = str(action.get("action") or action.get("name") or "").strip().lower()
    if name not in ACTIONS:
        raise PlanError(f"unknown action {name!r}")
    args = action.get("args") or action.get("arguments") or {}
    if not isinstance(args, dict):
        raise PlanError("args must be an object")
    rationale = str(action.get("rationale") or "")
    risk = str(action.get("risk") or "")

    if name == "click":
        mark = args.get("mark")
        try:
            mark = int(mark)  # type: ignore[arg-type]
        except (TypeError, ValueError) as exc:
            raise PlanError("click needs an integer mark") from exc
        if mark_ids is not None and mark not in mark_ids:
            raise PlanError(f"click references unknown mark {mark}")
        args["mark"] = mark
    elif name == "type":
        if "text" not in args or not isinstance(args["text"], str):
            raise PlanError("type needs text")
        if "mark" in args:
            try:
                args["mark"] = int(args["mark"])
            except (TypeError, ValueError) as exc:
                raise PlanError("type mark must be an integer") from exc
            if mark_ids is not None and args["mark"] not in mark_ids:
                raise PlanError(f"type references unknown mark {args['mark']}")
    elif name == "key":
        if not str(args.get("keys") or "").strip():
            raise PlanError("key needs keys")
    elif name == "open":
        if not str(args.get("app") or args.get("target") or "").strip():
            raise PlanError("open needs an app")
    elif name == "wait":
        try:
            args["ms"] = max(100, min(30_000, int(args.get("ms", 500))))
        except (TypeError, ValueError) as exc:
            raise PlanError("wait ms must be an integer") from exc
    elif name == "scroll":
        direction = str(args.get("direction", "down")).lower()
        if direction not in {"up", "down", "left", "right"}:
            raise PlanError("scroll direction must be up/down/left/right")
        args["direction"] = direction

    computed_risk = risk if risk in {"green", "yellow", "red"} else classify(
        name, text=str(args.get("text", "")), keys=str(args.get("keys", ""))
    )
    return PlannedAction(action=name, args=args, rationale=rationale, risk=computed_risk, raw=action)


def parse_plan(raw: str, mark_ids: Sequence[int] | None = None) -> list[PlannedAction]:
    payload = _strip_fence(raw)
    try:
        data = json.loads(payload)
    except json.JSONDecodeError as exc:
        raise PlanError(f"invalid plan JSON: {exc}") from exc
    steps = data.get("steps") if isinstance(data, dict) else data
    if not isinstance(steps, list) or not steps:
        raise PlanError("plan needs a non-empty steps list")
    if len(steps) > 25:
        raise PlanError("plan exceeds 25 steps")
    allowed = set(int(m) for m in mark_ids) if mark_ids is not None else None
    parsed = [_validate(step, allowed) for step in steps if isinstance(step, dict)]
    if len(parsed) != len(steps):
        raise PlanError("every step must be an object")
    if parsed[-1].action != "finish" and len(parsed) < 25:
        parsed.append(PlannedAction("finish", {}, "done", "green"))
    return parsed


def build_messages(
    goal: str,
    *,
    legend: str,
    history: str = "",
    steer: Sequence[str] = (),
    screen_summary: str = "",
    persona_prompt: str = "",
) -> list[dict[str, str]]:
    system = SYSTEM_PROMPT
    if persona_prompt:
        system += f"\nPersona: {persona_prompt}\n"
    user = [f"Goal: {goal}"]
    if legend:
        user.append(f"Marks:\n{legend}")
    if screen_summary:
        user.append(f"Screen: {screen_summary}")
    if history:
        user.append(f"History:\n{history}")
    if steer:
        user.append("User steering:\n" + "\n".join(f"- {s}" for s in steer))
    user.append("Return the plan JSON now.")
    return [{"role": "system", "content": system}, {"role": "user", "content": "\n\n".join(user)}]
