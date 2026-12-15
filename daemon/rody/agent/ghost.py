"""Ghost rehearsal: run a plan without touching the desktop.

The spotlight draws the bracket, the exact text and the trajectory; the risk
gate runs for real; Red steps are never dispatched without an explicit
confirmation callback. This is what `docs/demo.gif` exercises, and what a
cautious user turns on before letting Rody type anywhere.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from ..bus import spotlight
from ..bus import step as step_event
from ..errors import RiskBlocked
from ..vision.marks import Mark
from .planner import PlannedAction
from .risk import classify, needs_confirmation
from .state_machine import ABORTED, AgentFSM, StepRecord

Emit = Callable[[object], None]


@dataclass
class GhostOutcome:
    run_id: str
    steps_run: int = 0
    skipped: int = 0
    aborted: bool = False
    notes: list[str] = field(default_factory=list)


class GhostRehearsal:
    def __init__(
        self,
        fsm: AgentFSM,
        emit: Emit,
        *,
        trust_yellow: bool = True,
        confirm_red: Callable[[PlannedAction], bool] | None = None,
        delay_s: float = 0.5,
    ) -> None:
        self.fsm = fsm
        self.emit = emit
        self.trust_yellow = trust_yellow
        self.confirm_red = confirm_red or (lambda _action: False)
        self.delay_s = max(0.0, delay_s)

    def _mark_payload(self, marks: Sequence[Mark], mark_id: int | None) -> list[dict[str, object]]:
        if mark_id is None:
            return []
        for mark in marks:
            if mark.id == mark_id:
                return [mark.as_payload()]
        return []

    async def run(self, actions: Sequence[PlannedAction], marks: Sequence[Mark] = ()) -> GhostOutcome:
        run = self.fsm.run
        if run is None or run.state not in {"step"}:
            raise RiskBlocked("a rehearsal needs a planned run in the step state")
        plan: list[StepRecord] = []
        for index, action in enumerate(actions):
            risk = action.risk or classify(action.action, text=str(action.args.get("text", "")), keys=str(action.args.get("keys", "")))
            plan.append(StepRecord(index=index, action=action.action, args=dict(action.args), risk=risk, rationale=action.rationale))
        self.fsm.run.plan = plan  # type: ignore[union-attr]
        self.fsm.run.cursor = 0  # type: ignore[union-attr]
        outcome = GhostOutcome(run_id=run.run_id)

        for index, record in enumerate(plan):
            if self.fsm.run.state in {ABORTED, "paused_steer", "paused_yield"}:  # type: ignore[union-attr]
                outcome.aborted = True
                break
            if self.fsm.run.state != "step":  # type: ignore[union-attr]
                break
            self.fsm.run.cursor = index  # type: ignore[union-attr]
            if needs_confirmation(record.risk, trust_yellow=self.trust_yellow) and not self.confirm_red(
                PlannedAction(record.action, record.args, record.rationale, record.risk)
            ):
                record.status = "skipped"
                outcome.skipped += 1
                self.emit(
                    step_event(
                        run.run_id,
                        index,
                        len(plan),
                        record.action,
                        record.risk,
                        "skipped",
                        rationale=f"requires confirmation · {record.rationale}",
                    )
                )
                outcome.notes.append(f"step {index} skipped: {record.risk} needs confirmation")
                continue

            record.status = "running"
            mark_id = record.args.get("mark") if record.action in {"click", "type"} else None
            mark_value = int(mark_id) if isinstance(mark_id, int) else None
            self.emit(
                step_event(
                    run.run_id,
                    index,
                    len(plan),
                    record.action,
                    record.risk,
                    "running",
                    rationale=record.rationale,
                    mark=mark_value,
                )
            )
            payload = self._mark_payload(marks, mark_value)
            if payload:
                self.emit(spotlight(payload, ttl_ms=4000))
            if self.delay_s:
                await asyncio.sleep(self.delay_s)
            if self.fsm.run.state in {ABORTED, "paused_steer", "paused_yield"}:  # type: ignore[union-attr]
                outcome.aborted = True
                break
            record.status = "done"
            outcome.steps_run += 1
            self.emit(
                step_event(
                    run.run_id,
                    index,
                    len(plan),
                    record.action,
                    record.risk,
                    "done",
                    rationale=record.rationale,
                    mark=mark_value,
                )
            )
        self.fsm.run.cursor = min(outcome.steps_run + outcome.skipped, len(plan))  # type: ignore[union-attr]
        return outcome
