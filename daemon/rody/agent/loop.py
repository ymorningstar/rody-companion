"""The closed-loop computer-use executor.

One goal, observed and acted end-to-end:

1. read the live desktop (active window + UIAutomation Set-of-Mark),
2. ask the planner model for a JSON plan over those marks,
3. gate every step through the 3-tier risk engine and the ghost rehearsal,
4. dispatch tagged Win32 actions to the shell and await the real result,
5. verify the screen again, and loop until `finish`.

Goals that are not UI-shaped (build/file/research/dev) route through the
long-horizon `Orchestrator`, combining MCP tools, the sandbox and research with
crash-safe `STATE.json` checkpoints. Plan steps are delegated across the crew
(Rody, Ahmed, Nour) with role attribution on the council stream.

Human-only gates (login, 2FA, CAPTCHA, passkeys) always pause into
`PAUSED_HANDOFF`; Rody never solves or bypasses them.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

from .. import bus
from ..i18n import translate
from ..orchestrator import Orchestrator, PlanItem
from ..vision.marks import capture_live_marks, legend
from .planner import PlannedAction, build_messages, parse_plan
from .risk import RED, classify, needs_confirmation
from .shadow_browser import looks_like_human_gate
from .state_machine import PAUSED_HANDOFF, PAUSED_STEER, PAUSED_YIELD, STEP, AgentFSM

DESKTOP_WORDS = re.compile(
    r"(click|type|drag|browser|website|web page|window|desktop|app\b|open |fill|form|"
    r"book|order|login|log in|search the web|navigate|screenshot|"
    r"اضغط|اكتب|افتح|موقع|متصفح|املا|املأ|احجز|ابحث|اسحب|نافذة|تطبيق|سكرين)",
    re.IGNORECASE,
)
RESEARCH_WORDS = re.compile(r"(research|compare|find out|read docs|search for|ابحث عن|قارن|اقرا)", re.IGNORECASE)
CODE_WORDS = re.compile(r"(build|code|script|refactor|test|file|directory|repo|bug|"
                        r"ابني|كود|سكريبت|ملف|مجلد|ريبو|برمج)", re.IGNORECASE)

CREW = ("rody", "ahmed", "nour")


class AgentLoop:
    def __init__(self, session: Any) -> None:
        self.session = session
        self.task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self._handoff_reason = ""

    # ── lifecycle ──────────────────────────────────────────────────────────
    def start(self, goal: str) -> None:
        self.cancel()
        self._stop.clear()
        self.task = asyncio.create_task(self._run(goal), name="rody-agent-loop")

    def cancel(self) -> None:
        if self.task is not None and not self.task.done():
            self.task.cancel()
        self.task = None

    @property
    def running(self) -> bool:
        return self.task is not None and not self.task.done()

    async def _run(self, goal: str) -> None:
        try:
            if self._is_desktop_goal(goal):
                await self.run_desktop(goal)
            else:
                await self.run_long_horizon(goal)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # pragma: no cover - surfaced to the HUD
            self.session.emit(bus.error(5510, f"agent loop: {exc}"))
            self.session.emit(bus.orb("dormant", "agent loop failed"))
        finally:
            self.session.loop_running = False

    # ── helpers ────────────────────────────────────────────────────────────
    @staticmethod
    def _is_desktop_goal(goal: str) -> bool:
        if CODE_WORDS.search(goal) and not DESKTOP_WORDS.search(goal):
            return False
        return bool(DESKTOP_WORDS.search(goal))

    def _language(self) -> str:
        return getattr(self.session, "ui_language", lambda: "en")()

    def _speech_language(self) -> str:
        return getattr(self.session, "speech_language", lambda: "en")()

    def _persona_prompt(self) -> str:
        try:
            persona = self.session.registry.get("rody")
        except (KeyError, AttributeError):
            return ""
        return persona.speech_prompt(self._speech_language())

    def _gate(self, text: str) -> bool:
        if looks_like_human_gate(text):
            self._handoff_reason = "login_required"
            return True
        return False

    async def _window(self) -> dict[str, Any]:
        try:
            return await self.session.request_shell("get_active_window", {}, timeout=5.0)
        except Exception:
            return {}

    async def _marks(self) -> list:
        marks = capture_live_marks()
        return marks

    async def _wait_or_stop(self, delay: float) -> bool:
        try:
            await asyncio.wait_for(self._stop.wait(), timeout=max(0.0, delay))
            return True
        except TimeoutError:
            return False

    # ── desktop execution ──────────────────────────────────────────────────
    async def _request_handoff(self, reason: str, detail: str = "") -> None:
        self.session.emit(bus.orb("listening", "handing over"))
        self.session.emit_card(
            {
                "kind": "handoff",
                "title": translate(self._language(), "handoff.title"),
                "body": translate(self._language(), "handoff.body", detail=detail or reason),
            }
        )

    async def _plan(self, goal: str, marks: list, screen: str, steer: list[str]) -> list[PlannedAction]:
        messages = build_messages(
            goal,
            legend=legend(marks),
            steer=steer,
            screen_summary=screen,
            persona_prompt=self._persona_prompt(),
        )
        result = await self.session.gateway.chat("planner", messages, max_tokens=700)
        return parse_plan(getattr(result, "text", ""), [m.id for m in marks])

    def _mark_point(self, marks: list, mark_id: Any) -> tuple[float, float] | None:
        for mark in marks:
            if mark.id == int(mark_id):
                x, y, w, h = mark.rect
                return x + w / 2, y + h / 2
        return None

    async def run_desktop(self, goal: str) -> dict[str, Any]:
        session = self.session
        fsm: AgentFSM = session.fsm
        session.loop_running = True
        self._boot_run(goal)
        for _attempt in range(3):
            window = await self._window()
            title = str(window.get("title", ""))
            process = str(window.get("process", ""))
            verdict = session.blindfold.classify(title, process)
            if verdict.sensitive:
                await self._request_handoff("blindfold", translate(self._language(), "handoff.private"))
                return {"state": PAUSED_HANDOFF}
            if self._gate(title):
                await self._request_handoff(self._handoff_reason, title)
                return {"state": PAUSED_HANDOFF}
            marks = await self._marks()
            try:
                actions = await self._plan(goal, marks, f"{title} ({process})", list(fsm.run.steer_messages) if fsm.run else [])
            except Exception as exc:
                session.emit(bus.error(5062, f"planner: {exc}"))
                return {"state": "aborted", "error": str(exc)}
            fsm.set_plan([action.to_step(i) for i, action in enumerate(actions)])
            outcome = await self._execute_plan(actions, marks)
            if outcome.get("state") == "replan":
                continue
            return outcome
        return {"state": "aborted", "error": "plan did not stabilise"}

    def _boot_run(self, goal: str) -> None:
        fsm: AgentFSM = self.session.fsm
        if fsm.run is None or fsm.run.state not in {"planning", STEP, PAUSED_STEER, PAUSED_YIELD, PAUSED_HANDOFF}:
            fsm.run = None
            fsm.start(goal, now_ms=bus.now_ms())
        self.session.emit(bus.orb("thinking", "planning"))

    async def _execute_plan(self, actions: list[PlannedAction], marks: list) -> dict[str, Any]:
        session = self.session
        fsm: AgentFSM = session.fsm
        run = fsm.run
        assert run is not None
        for index, action in enumerate(actions):
            if self._stop.is_set():
                session.emit(bus.orb("dormant", "stopped"))
                return {"state": "aborted"}
            if run.state == PAUSED_YIELD:
                await self._await_resume()
            if run.state == PAUSED_HANDOFF:
                await self._await_hand_back()
                return {"state": "replan"}
            if action.action == "finish":
                fsm.complete_step()
                session.emit(bus.orb("dormant", "done"))
                return {"state": "done", "summary": action.rationale}
            if action.action == "click":
                label = self._mark_label(marks, action.args.get("mark"))
                if self._gate(label or ""):
                    fsm.hand_off(self._handoff_reason)
                    await self._request_handoff(self._handoff_reason, label or "")
                    await self._await_hand_back()
                    return {"state": "replan"}
            risk = action.risk or classify(action.action, text=str(action.args.get("text", "")), keys=str(action.args.get("keys", "")))
            if needs_confirmation(risk, trust_yellow=bool(session.config.get("trust_yellow"))):
                confirmed = await self._confirm_step(action, index, len(actions))
                if not confirmed:
                    fsm.abort("rejected rehearsal")
                    session.emit(bus.orb("dormant", "rejected"))
                    return {"state": "aborted"}
            run.cursor = index
            record = fsm.mark_running()
            session.emit(bus.step(run.run_id, index, len(actions), record.action, risk, "running", rationale=record.rationale))
            ok, error = await self._dispatch(action, marks)
            fsm.complete_step(success=ok, error=error)
            session.emit(bus.step(run.run_id, index, len(actions), record.action, risk, "done" if ok else "failed", rationale=record.rationale, error=error or None))
            if not ok:
                session.emit(bus.error(5511, f"step failed: {error}"))
                return {"state": "aborted", "error": error}
            window = await self._window()
            if self._gate(str(window.get("title", ""))):
                fsm.hand_off("login_required")
                await self._request_handoff("login_required", str(window.get("title", "")))
                await self._await_hand_back()
                return {"state": "replan"}
            if run.state in {PAUSED_STEER, PAUSED_YIELD}:
                return {"state": "replan"}
        if run.state == STEP:
            fsm.complete_step()
        session.emit(bus.orb("dormant", "done"))
        return {"state": "done"}

    def _mark_label(self, marks: list, mark_id: Any) -> str | None:
        for mark in marks:
            if mark.id == int(mark_id):
                return mark.label
        return None

    async def _confirm_step(self, action: PlannedAction, index: int, total: int) -> bool:
        session = self.session
        session.emit(bus.orb("nudge", "awaiting confirmation"))
        session.emit_card(
            {
                "kind": "ghost",
                "title": translate(self._language(), "handoff.confirm_title"),
                "body": f"{action.action} · {action.rationale or action.risk}",
                "risk": action.risk or RED,
                "confirm": True,
            }
        )
        return await session.wait_confirmation(timeout=120.0)

    async def _await_resume(self) -> None:
        session = self.session
        try:
            await session.resume_event.wait()
        finally:
            session.resume_event.clear()

    async def _await_hand_back(self) -> None:
        session = self.session
        session.loop_running = False
        try:
            await session.hand_back_event.wait()
        finally:
            session.hand_back_event.clear()
        session.loop_running = True

    async def _dispatch(self, action: PlannedAction, marks: list) -> tuple[bool, str]:
        name = action.action
        args = dict(action.args)
        if name == "click":
            point = self._mark_point(marks, args.get("mark"))
            if point is None:
                return False, f"mark {args.get('mark')} is not on screen"
            return await self._shell("mouse_click", {"x": point[0], "y": point[1], "button": args.get("button", "left"), "double": bool(args.get("double", False))})
        if name == "type":
            text = str(args.get("text", ""))
            if args.get("mark") is not None:
                point = self._mark_point(marks, args.get("mark"))
                if point is None:
                    return False, f"mark {args.get('mark')} is not on screen"
                ok, error = await self._shell("mouse_click", {"x": point[0], "y": point[1]})
                if not ok:
                    return ok, error
            return await self._shell("type_text", {"text": text, "cps": getattr(self.session.settings, "typing_cps", 40)})
        if name == "key":
            return await self._shell("press_hotkey", {"keys": str(args.get("keys", ""))})
        if name == "scroll":
            direction = str(args.get("direction", "down"))
            delta = int(args.get("amount", 600)) or 600
            return await self._shell("mouse_scroll", {"x": None, "y": None, "delta_y": -delta if direction == "down" else delta})
        if name == "focus":
            return await self._shell("focus_window", {"title": str(args.get("window", ""))})
        if name == "open":
            return await self._shell("open_app", {"target": str(args.get("app") or args.get("target") or "")})
        if name == "wait":
            await asyncio.sleep(min(30.0, max(0.1, int(args.get("ms", 500)) / 1000)))
            return True, ""
        return False, f"unsupported action {name}"

    async def _shell(self, command: str, args: dict[str, Any]) -> tuple[bool, str]:
        try:
            result = await self.session.request_shell(command, args, timeout=25.0)
        except Exception as exc:
            return False, str(exc)
        if not isinstance(result, dict):
            return True, ""
        if result.get("ok") is False:
            return False, str(result.get("error", "native action failed"))
        return True, ""

    # ── long-horizon orchestration ─────────────────────────────────────────
    async def run_long_horizon(self, goal: str) -> dict[str, Any]:
        session = self.session
        session.loop_running = True
        orchestrator: Orchestrator = session.orchestrator
        state = orchestrator.load()
        if state is None or not state.plan or state.pending <= 0:
            context = await self._research_context(goal)
            state = await orchestrator.plan(goal, context=context)
        if state.questions:
            session.emit_card({"kind": "voice", "title": goal, "body": " ".join(state.questions)})
        council_id = f"crew-{state.run_id}"
        session.emit(bus.council(council_id, goal, list(CREW), "start"))
        for index, item in enumerate(state.plan):
            if index in state.completed:
                continue
            owner = CREW[index % len(CREW)]
            session.emit(bus.council(council_id, goal, list(CREW), "turn", speaker=owner, text=f"{item.avenue}: {item.action}"))
            artifact = await self._execute_avenue(item)
            orchestrator.checkpoint(state, index, artifact)
        session.emit(bus.council(council_id, goal, list(CREW), "end"))
        session.emit(bus.orb("dormant", "orchestration complete"))
        session.emit_card(
            {
                "kind": "voice",
                "title": translate(self._language(), "handoff.crew_done"),
                "body": translate(self._language(), "handoff.crew_body", count=len(state.completed), artifacts=len(state.artifacts)),
            }
        )
        session.loop_running = False
        return {"state": "done", "goal": state.goal, "completed": len(state.completed), "artifacts": state.artifacts}

    async def _research_context(self, goal: str) -> str:
        if not RESEARCH_WORDS.search(goal):
            return ""
        try:
            results = await self.session.web_search.search(goal, limit=5)
        except Exception as exc:
            return f"research unavailable: {exc}"
        return "\n".join(f"- {item['title']}: {item['snippet'][:160]}" for item in results)

    async def _execute_avenue(self, item: PlanItem) -> str | None:
        session = self.session
        avenue = item.avenue
        try:
            if avenue == "research":
                results = await session.web_search.search(item.detail or item.action, limit=5)
                return f"research: {len(results)} results"
            if avenue == "sandbox":
                if session.gateway is None:
                    return None
                prompt = [
                    {"role": "system", "content": "Return only one fenced Python code block that solves the task and prints its result. No prose."},
                    {"role": "user", "content": f"{item.action}\n{item.detail}"},
                ]
                result = await session.gateway.chat("deep_worker", prompt, max_tokens=900)
                code = _fenced_code(getattr(result, "text", ""))
                if not code:
                    return None
                run = await session.sandbox.run(code, lang="python", name=f"goal-{item.avenue}")
                session.emit(bus.script(run.run_id, run.name, run.lang, run.status, run.exit_code, run.lines[-20:]))
                return f"sandbox:{run.run_id}:{run.status}"
            if avenue == "tool":
                return await self._use_tool(item)
            if avenue == "uia":
                result = await self.run_desktop(item.detail or item.action)
                return f"uia:{result.get('state')}"
        except Exception as exc:
            session.emit(bus.error(5512, f"{avenue}: {exc}"))
            return None
        return None

    async def _use_tool(self, item: PlanItem) -> str | None:
        session = self.session
        tools = await session.list_tools()
        if not tools:
            return "tool:no mcp servers"
        words = set(re.findall(r"[a-z]{4,}", (item.action + " " + item.detail).lower()))
        for server, tool in tools:
            if words & set(re.findall(r"[a-z]{4,}", tool.name.lower())):
                output = await session.call_tool(server, tool.name, {})
                return f"tool:{server}/{tool.name}:{output[:80]}"
        return "tool:searched"


def _fenced_code(text: str) -> str:
    match = re.search(r"```(?:python)?\s*(.*?)```", text, re.DOTALL)
    return match.group(1).strip() if match else ""


__all__ = ["AgentLoop"]
