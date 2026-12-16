"""Agent handlers: the goal loop, shell bridge, confirmation and handoff.

The loop itself lives in `agent/loop.py`; this mixin is the session-facing
surface the HUD, the mobile remote and tests call.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

from . import bus
from .agent.ghost import GhostRehearsal
from .agent.loop import AgentLoop
from .agent.planner import PlannedAction, parse_plan
from .errors import RodyError
from .i18n import translate
from .session_api import SessionView
from .vision.marks import Mark


class AgentHandlers(SessionView):
    # ── shell bridge ───────────────────────────────────────────────────────
    def emit_card(self, spec: dict[str, Any]) -> None:
        kind = str(spec.get("kind", "voice"))
        actions = spec.get("actions")
        if actions is None:
            if kind == "ghost":
                actions = [
                    {"id": "confirm", "label": translate(self.ui_language(), "card.confirm"), "intent": "confirm"},
                    {"id": "reject", "label": translate(self.ui_language(), "card.reject"), "intent": "reject"},
                ]
            elif kind == "handoff":
                actions = [
                    {"id": "open", "label": translate(self.ui_language(), "card.open_watch"), "intent": "open_command_center"},
                    {"id": "handback", "label": translate(self.ui_language(), "card.hand_back"), "intent": "hand_back"},
                ]
            else:
                actions = [{"id": "dismiss", "label": translate(self.ui_language(), "card.ok"), "intent": "dismiss"}]
        self.emit(
            bus.card(
                kind,
                str(spec.get("title", "")),
                str(spec.get("body", "")),
                risk=spec.get("risk"),
                actions=actions,
            )
        )

    async def request_shell(self, command: str, args: dict[str, Any] | None = None, *, timeout: float = 20.0) -> dict[str, Any]:
        """Emit one tagged native action and await the shell's real result."""
        if not self._shell_attached:
            raise RodyError("native shell is not attached")
        request_id = f"sh-{uuid.uuid4().hex[:8]}"
        loop = asyncio.get_running_loop()
        future: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._shell_waiters[request_id] = future
        self.emit(bus.shell_exec(command, {**(args or {}), "_request_id": request_id}))
        try:
            return await asyncio.wait_for(future, timeout=max(1.0, timeout))
        finally:
            self._shell_waiters.pop(request_id, None)

    def device_busy(self) -> bool:
        return bool(self.agent_loop and self.agent_loop.running) or bool(self.loop_running)

    async def wait_confirmation(self, timeout: float = 120.0) -> bool:
        self.confirm_event.clear()
        try:
            await asyncio.wait_for(self.confirm_event.wait(), timeout=timeout)
            return True
        except TimeoutError:
            return False

    # ── desktop run lifecycle ──────────────────────────────────────────────
    async def _m_agent_reset(self, _params: dict[str, Any]) -> dict[str, Any]:
        self.agent_loop.cancel()
        self.fsm.run = None
        self.loop_running = False
        self.emit(bus.orb("dormant", "reset"))
        return {"reset": True}

    async def _m_agent_start(self, params: dict[str, Any]) -> dict[str, Any]:
        goal = str(params.get("goal", "")).strip()
        if not goal:
            raise RodyError("a goal is required")
        if self.fsm.run is not None and self.fsm.run.active and self.fsm.run.goal != goal:
            self.fsm.abort("new goal")
            self.fsm.run = None
        run = self.fsm.start(goal, now_ms=bus.now_ms())
        self.emit(bus.orb("thinking", "planning"))
        started = bool(params.get("run", True)) and (self._shell_attached or params.get("force"))
        if started:
            self.agent_loop.start(goal)
        return {**run.snapshot(), "loop_running": started}

    async def _m_agent_plan(self, params: dict[str, Any]) -> dict[str, Any]:
        raw = str(params.get("plan", ""))
        actions = parse_plan(raw, params.get("marks"))
        steps = [action.to_step(i) for i, action in enumerate(actions)]
        run = self.fsm.set_plan(steps)
        return run.snapshot()

    async def _m_agent_status(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {
            "agent": self.fsm.run.snapshot() if self.fsm.run else None,
            "loop_running": self.device_busy(),
            "shell_attached": bool(self._shell_attached),
        }

    async def _m_agent_yield(self, params: dict[str, Any]) -> dict[str, Any]:
        run = self.fsm.run
        if run is None or run.state in {"done", "aborted", "paused_yield", "paused_handoff"}:
            # Human motion while Rody is idle is normal, never an error.
            return {"yielded": False, "state": "idle"}
        run = self.fsm.human_yield(str(params.get("reason", "mouse_movement")), float(params.get("displacement_px", 0)), at_ms=bus.now_ms())
        self.emit(bus.yield_event(run.run_id, str(params.get("reason", "mouse_movement")), float(params.get("displacement_px", 0))))
        self.emit(bus.orb("listening", "human took over"))
        return {**run.snapshot(), "yielded": True}

    async def _m_agent_steer(self, params: dict[str, Any]) -> dict[str, Any]:
        text = str(params.get("text", ""))
        run = self.fsm.run
        if run is None:
            raise RodyError("no active run")
        if run.state == "step":
            run = self.fsm.pause_steer("user")
        if run.state == "paused_steer":
            run = self.fsm.steer(text)
        else:
            run.steer_messages.append(text)
        self.resume_event.set()
        return run.snapshot()

    async def _m_agent_resume(self, params: dict[str, Any]) -> dict[str, Any]:
        run = self.fsm.run
        if run is None:
            raise RodyError("no active run")
        if run.state in {"paused_steer", "paused_yield"}:
            run = self.fsm.resume()
        self.resume_event.set()
        self.emit(bus.orb("thinking", "resumed"))
        if not self.device_busy() and self._shell_attached:
            self.agent_loop.start(run.goal)
        return run.snapshot()

    async def _m_agent_abort(self, params: dict[str, Any]) -> dict[str, Any]:
        run = self.fsm.run
        if run is None or run.state in {"done", "aborted"}:
            # A stray global abort hotkey while idle must be a silent no-op.
            return {"aborted": False, "state": "idle"}
        run = self.fsm.abort(str(params.get("reason", "user abort")))
        self.agent_loop.cancel()
        self.confirm_event.set()
        self.resume_event.set()
        self.hand_back_event.set()
        self.emit(bus.orb("dormant", "aborted"))
        return run.snapshot()

    async def _m_agent_confirm(self, _params: dict[str, Any]) -> dict[str, Any]:
        run = self.fsm.run
        if run is None:
            raise RodyError("no active run")
        if run.state == "ghost_review":
            run = self.fsm.confirm_ghost()
        self.confirm_event.set()
        self.emit(bus.orb("acting", "confirmed"))
        return run.snapshot()

    async def _m_agent_hand_back(self, _params: dict[str, Any]) -> dict[str, Any]:
        run = self.fsm.run
        if run is None:
            raise RodyError("no active run")
        if run.state == "paused_handoff":
            run = self.fsm.hand_back()
        self.hand_back_event.set()
        self.emit(bus.orb("acting", "hand back"))
        return run.snapshot()

    async def _m_agent_handoff(self, params: dict[str, Any]) -> dict[str, Any]:
        run = self.fsm.run
        if run is None:
            raise RodyError("no active run")
        if run.state != "paused_handoff":
            run = self.fsm.hand_off(str(params.get("reason", "login_required")))
        self.emit_card(
            {
                "kind": "handoff",
                "title": translate(self.ui_language(), "handoff.title"),
                "body": translate(self.ui_language(), "handoff.body", detail=str(params.get("detail", ""))),
            }
        )
        return run.snapshot()

    async def _m_agent_step_result(self, params: dict[str, Any]) -> dict[str, Any]:
        self._shell_attached = True
        request_id = params.get("_request_id")
        payload = {
            "ok": bool(params.get("ok", False)),
            "result": params.get("result"),
            "error": str(params.get("error", "")),
        }
        if request_id and str(request_id) in self._shell_waiters:
            future = self._shell_waiters[str(request_id)]
            if not future.done():
                future.set_result(payload)
        self.history.record(
            "task",
            f"shell:{params.get('command', '')}",
            body=str(params.get("error", ""))[:300],
            status="done" if params.get("ok") else "failed",
        )
        return {"recorded": True}

    async def _m_agent_rehearse(self, params: dict[str, Any]) -> dict[str, Any]:
        raw = str(params.get("plan", ""))
        marks_param = params.get("marks")
        if raw:
            actions = parse_plan(raw, marks_param)
        elif self.fsm.run and self.fsm.run.plan:
            actions = [PlannedAction(step.action, dict(step.args), step.rationale, step.risk) for step in self.fsm.run.plan]
        else:
            raise RodyError("nothing to rehearse: call agent.plan first")
        marks = []
        for item in params.get("mark_details", []) or []:
            rect = item.get("rect") or {}
            marks.append(
                Mark(
                    id=int(item.get("id", 0)),
                    rect=(float(rect.get("x", 0)), float(rect.get("y", 0)), float(rect.get("w", 0)), float(rect.get("h", 0))),
                    label=str(item.get("label", "")),
                    role=str(item.get("role", "")),
                )
            )
        ghost = GhostRehearsal(
            self.fsm,
            self.emit,  # type: ignore[arg-type]
            trust_yellow=bool(self.config.get("trust_yellow")),
            delay_s=float(params.get("delay_s", 0.5)),
        )
        outcome = await ghost.run(actions, marks)
        self.emit(bus.orb("dormant", "rehearsal complete"))
        return {
            "run_id": outcome.run_id,
            "steps_run": outcome.steps_run,
            "skipped": outcome.skipped,
            "aborted": outcome.aborted,
            "notes": outcome.notes,
        }

    async def _m_agent_execute(self, params: dict[str, Any]) -> dict[str, Any]:
        run = self.fsm.run
        if run is None or not run.plan:
            raise RodyError("nothing to execute")
        emitted = 0
        for record in run.plan:
            if record.action == "type" and record.args.get("text"):
                self.emit(bus.shell_exec("type_text", {"text": str(record.args["text"]), "cps": self.settings.typing_cps}))
                emitted += 1
            elif record.action == "click" and record.args.get("mark") is not None:
                rect = self._active_marks.get(str(record.args["mark"])) or {}
                if isinstance(rect, dict):
                    x = float(rect.get("x", 0)) + float(rect.get("w", 0)) / 2
                    y = float(rect.get("y", 0)) + float(rect.get("h", 0)) / 2
                    self.emit(bus.shell_exec("mouse_click", {"x": x, "y": y}))
                    emitted += 1
            elif record.action == "key" and record.args.get("keys"):
                self.emit(bus.shell_exec("press_hotkey", {"keys": str(record.args["keys"])}))
                emitted += 1
            elif record.action == "open" and (record.args.get("app") or record.args.get("target")):
                self.emit(bus.shell_exec("open_app", {"target": str(record.args.get("app") or record.args.get("target"))}))
                emitted += 1
            elif record.action == "focus" and record.args.get("window"):
                self.emit(bus.shell_exec("focus_window", {"title": str(record.args["window"])}))
                emitted += 1
            elif record.action == "scroll":
                direction = str(record.args.get("direction", "down"))
                self.emit(bus.shell_exec("mouse_scroll", {"delta_y": -600 if direction == "down" else 600}))
                emitted += 1
        return {"emitted": emitted}

    async def _m_agent_observe(self, params: dict[str, Any]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        if self._shell_attached:
            try:
                result = await self.request_shell("capture_phash", {}, timeout=10)
            except RodyError:
                result = {}
        window = self._active_window or {}
        return await self._m_observer_observe(
            {
                "phash": int(result.get("hash", params.get("phash", 0)) or 0),
                "title": window.get("title", params.get("title", "")),
                "process": window.get("process", params.get("process", "")),
                "forced": bool(params.get("forced", True)),
            }
        )


def _agent_loop_factory(session: Any) -> AgentLoop:
    return AgentLoop(session)
