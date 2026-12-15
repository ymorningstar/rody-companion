"""The daemon's localhost bus: session wiring and the WebSocket server.

`RodySession.handle` is a pure-ish (async) request handler so it can be tested
without sockets. `BusServer` adds the authenticated WebSocket transport used by
the Tauri shell.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from . import bus
from .agent.ghost import GhostRehearsal
from .agent.planner import PlannedAction, parse_plan
from .agent.state_machine import AgentFSM, StepRecord
from .bus import BusAuth, Envelope
from .config import Settings, ROLE_NAMES
from .doctor import Doctor
from .errors import AuthError, RodyError
from .history import History
from .listening import ListeningController
from .memory.co_evolve import CoEvolution
from .memory.extractor import MemoryExtractor
from .memory.store import MemoryStore
from .memory.twin import Twin
from .mcp.connectors import FilesystemConnector
from .personas import PersonaRegistry
from .power import PowerController
from .proactive.cron import Scheduler
from .providers.gateway import Gateway
from .redact import Redactor
from .reflex import ReflexRouter, confirmation_for
from .sandbox import Sandbox
from .settings_live import LiveConfig, update_setting
from .skills_forge import load as load_skill
from .proactive.engine import ProactiveEngine, Signal
from .vision.blindfold import Blindfold
from .vision.marks import Mark
from .vision.region import RegionRequest
from .vision.observer import ScreenObserver

CLOSE_MALFORMED = bus.CLOSE_MALFORMED
CLOSE_UNAUTHORIZED = bus.CLOSE_UNAUTHORIZED


class RodySession:
    def __init__(
        self,
        *,
        settings: Settings,
        gateway: Gateway | None = None,
        memory: MemoryStore | None = None,
        twin: Twin | None = None,
        extractor: MemoryExtractor | None = None,
        power: PowerController | None = None,
        listening: ListeningController | None = None,
        observer: ScreenObserver | None = None,
        fsm: AgentFSM | None = None,
        history: History | None = None,
        registry: PersonaRegistry | None = None,
        sandbox: Sandbox | None = None,
        scheduler: Scheduler | None = None,
        config: LiveConfig | None = None,
        redactor: Redactor | None = None,
    ) -> None:
        settings.ensure_dirs()
        data = settings.data_dir
        self.settings = settings
        self.redactor = redactor or Redactor()
        self.gateway = gateway or Gateway(settings=settings, redactor=self.redactor)
        self.memory = memory or MemoryStore(settings.db_path)
        self.twin = twin or Twin(data / "USER_TWIN.json")
        self.extractor = extractor or MemoryExtractor(self.memory, self.twin, redactor=self.redactor, memory_md=data / "USER_MEMORY.md")
        self.power = power or PowerController(path=data / "power.json")
        self.listening = listening or ListeningController(config.listening_mode if config else "wake_word")
        self.observer = observer or ScreenObserver(threshold=settings.screen_threshold)
        self.fsm = fsm or AgentFSM()
        self.history = history or History(data / "history.db")
        self.registry = registry or PersonaRegistry(data / "PERSONAS.json")
        self.scheduler = scheduler or Scheduler(data / "cron.json")
        self.sandbox = sandbox or Sandbox(data / "sandbox", timeout_s=settings.sandbox_timeout_s, history=self.history)
        self.config = config or LiveConfig(data / "RODY_CONFIG.json")
        self.blindfold = Blindfold(list(settings.mask_patterns))
        self.reflex = ReflexRouter()
        self.co_evolve = CoEvolution(self.extractor)
        self.proactive = ProactiveEngine(
            enabled=settings.proactive,
            dnd=settings.dnd,
            cooldown_min=settings.nudge_cooldown_min,
            cooldown_fn=self.co_evolve.nudge_cooldown_minutes,
            power=self.power,
            listening=self.listening,
        )
        self.skills_dir = data / "skills"
        self.outbox: list[Envelope] = []

    # ── events ─────────────────────────────────────────────────────────────
    def emit(self, env: Envelope) -> None:
        self.outbox.append(env)

    def _drain(self) -> list[Envelope]:
        events, self.outbox = self.outbox, []
        return events

    def _power_allows(self, capability: str) -> bool:
        return self.power.allows(capability)

    # ── request dispatch ──────────────────────────────────────────────────
    async def handle(self, env: Envelope) -> list[Envelope]:
        if env.kind == "hello":
            return [bus.Envelope("hello.ack", {"ok": True, "protocol": 1, "session": "ready", "roles": list(ROLE_NAMES)})]
        if env.kind != "request":
            return []
        method = str(env.payload.get("method", ""))
        params = env.payload.get("params") or {}
        handler = getattr(self, f"_m_{method.replace('.', '_')}", None)
        if handler is None:
            return [bus.error(4040, f"unknown method {method}", id=env.id), *self._drain()]
        try:
            payload = await handler(params)
            return [bus.result(payload, id=env.id), *self._drain()]
        except RodyError as exc:
            return [bus.error(exc.code, str(exc), id=env.id), *self._drain()]
        except Exception as exc:  # pragma: no cover - defensive
            return [bus.error(5500, self.redactor.redact(str(exc)), id=env.id), *self._drain()]

    # ── methods ───────────────────────────────────────────────────────────
    async def _m_status(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {
            "version": "0.1.0",
            "power": self.power.snapshot(),
            "listening": {"mode": self.listening.mode, "snoozed_until_ms": self.listening.snoozed_until_ms},
            "gateway": self.gateway.describe(),
            "memory_count": self.memory.count(),
            "personas": [p.id for p in self.registry.list()],
            "agent": self.fsm.run.snapshot() if self.fsm.run else None,
        }

    async def _m_reflex_run(self, params: dict[str, Any]) -> dict[str, Any]:
        intent = self.reflex.match(str(params.get("text", "")))
        if intent is None:
            return {"matched": False}
        if intent.name in {"hibernate", "full_pause"}:
            state = "hibernate" if intent.name == "hibernate" else "full_pause"
            self.power.enter(state, by="voice")
            self.emit(bus.power(state, "voice"))
        elif intent.name in {"mode_wake", "mode_ambient"}:
            self.listening.set_mode("wake_word" if intent.name == "mode_wake" else "ambient", by="voice")
        elif intent.name == "snooze":
            self.listening.snooze(int(intent.args.get("minutes", "10")), now_ms=bus.now_ms())
        elif intent.name == "forget_last":
            removed = self.extractor.forget_last(1)
            self.emit(bus.memory("forgotten", removed))
        return {"matched": True, "intent": intent.name, "args": intent.args, "speak": confirmation_for(intent)}

    async def _m_chat_send(self, params: dict[str, Any]) -> dict[str, Any]:
        if not self._power_allows("mic"):
            raise RodyError("Rody is hibernating", hint="Press Ctrl+Alt+R to wake")
        text = str(params.get("text", "")).strip()
        role = str(params.get("role", "fast_voice"))
        result = await self.gateway.chat(role, [{"role": "user", "content": text}], max_tokens=int(params.get("max_tokens", 400)))
        self.extractor.absorb(text, source="user")
        self.history.record("task", text[:80] or "chat", body=result.text[:400], status="done")
        return {"text": result.text, "provider": result.provider, "model": result.model, "usage_tokens": result.usage_tokens}

    async def _m_power_set(self, params: dict[str, Any]) -> dict[str, Any]:
        state = self.power.enter(str(params.get("state", "active")), by=str(params.get("by", "orb")), now_ms=bus.now_ms())
        self.emit(bus.power(state, str(params.get("by", "orb"))))
        return self.power.snapshot()

    async def _m_power_wake(self, params: dict[str, Any]) -> dict[str, Any]:
        self.power.wake(by=str(params.get("by", "hotkey")), now_ms=bus.now_ms())
        self.emit(bus.power("active", str(params.get("by", "hotkey"))))
        return self.power.snapshot()

    async def _m_listening_set(self, params: dict[str, Any]) -> dict[str, Any]:
        mode = self.listening.set_mode(str(params.get("mode", "wake_word")), by=str(params.get("by", "hud")), now_ms=bus.now_ms())
        return {"mode": mode}

    async def _m_listening_snooze(self, params: dict[str, Any]) -> dict[str, Any]:
        until = self.listening.snooze(int(params.get("minutes", 30)), now_ms=bus.now_ms())
        return {"snoozed_until_ms": until}

    async def _m_memory_search(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"results": self.memory.search(str(params.get("query", "")), limit=int(params.get("limit", 5)))}

    async def _m_memory_add(self, params: dict[str, Any]) -> dict[str, Any]:
        note_id = self.memory.add(str(params.get("text", "")), kind=str(params.get("kind", "fact")))
        return {"id": note_id, "count": self.memory.count()}

    async def _m_memory_forget_last(self, params: dict[str, Any]) -> dict[str, Any]:
        removed = self.extractor.forget_last(int(params.get("count", 1)))
        self.emit(bus.memory("forgotten", removed))
        return {"removed": removed}

    async def _m_memory_purge(self, params: dict[str, Any]) -> dict[str, Any]:
        removed = self.extractor.forget_matching(str(params.get("text", "")))
        self.emit(bus.memory("forgotten", removed, str(params.get("text", ""))))
        return {"removed": removed}

    async def _m_memory_incognito(self, params: dict[str, Any]) -> dict[str, Any]:
        on = self.extractor.set_incognito(bool(params.get("on", True)))
        self.emit(bus.memory("incognito_on" if on else "incognito_off"))
        return {"incognito": on}

    async def _m_observer_observe(self, params: dict[str, Any]) -> dict[str, Any]:
        verdict = self.blindfold.classify(str(params.get("title", "")), str(params.get("process", "")))
        observation = self.observer.observe(
            int(params.get("phash", 0)),
            int(params.get("now_ms", bus.now_ms())),
            error_text=params.get("error_text"),
            forced=bool(params.get("forced")),
            blindfolded=verdict.sensitive,
            hibernating=not self.power.allows("capture"),
        )
        self.emit(bus.observation(observation.summary, observation.changed, observation.distance, observation.error_signature, observation.should_capture))
        return {
            "should_capture": observation.should_capture,
            "changed": observation.changed,
            "distance": observation.distance,
            "blindfold": verdict.kind,
            "proactive_candidate": observation.proactive_candidate,
            "summary": observation.summary,
        }

    async def _m_agent_start(self, params: dict[str, Any]) -> dict[str, Any]:
        run = self.fsm.start(str(params.get("goal", "")), now_ms=bus.now_ms())
        self.emit(bus.orb("thinking", "planning"))
        return run.snapshot()

    async def _m_agent_plan(self, params: dict[str, Any]) -> dict[str, Any]:
        raw = str(params.get("plan", ""))
        actions = parse_plan(raw, params.get("marks"))
        steps = [action.to_step(i) for i, action in enumerate(actions)]
        run = self.fsm.set_plan(steps)
        return run.snapshot()

    async def _m_agent_yield(self, params: dict[str, Any]) -> dict[str, Any]:
        run = self.fsm.human_yield(str(params.get("reason", "mouse_movement")), float(params.get("displacement_px", 0)), at_ms=bus.now_ms())
        self.emit(bus.yield_event(run.run_id, str(params.get("reason", "mouse_movement")), float(params.get("displacement_px", 0))))
        self.emit(bus.orb("listening", "human took over"))
        return run.snapshot()

    async def _m_agent_steer(self, params: dict[str, Any]) -> dict[str, Any]:
        if self.fsm.run and self.fsm.run.state != "paused_steer":
            self.fsm.pause_steer("user")
        run = self.fsm.steer(str(params.get("text", "")))
        return run.snapshot()

    async def _m_agent_resume(self, _params: dict[str, Any]) -> dict[str, Any]:
        run = self.fsm.resume()
        self.emit(bus.orb("thinking", "resumed"))
        return run.snapshot()

    async def _m_agent_abort(self, params: dict[str, Any]) -> dict[str, Any]:
        run = self.fsm.abort(str(params.get("reason", "user abort")))
        self.emit(bus.orb("dormant", "aborted"))
        return run.snapshot()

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
            self.emit,
            trust_yellow=bool(params.get("trust_yellow", self.config.get("trust_yellow"))),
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

    async def _m_voice_ptt(self, params: dict[str, Any]) -> dict[str, Any]:
        if not self._power_allows("mic"):
            raise RodyError("microphone is off (hibernate)")
        down = bool(params.get("down", True))
        self.emit(bus.orb("listening" if down else "thinking", "push-to-talk"))
        return {"listening": down}

    async def _m_proactive_evaluate(self, params: dict[str, Any]) -> dict[str, Any]:
        allowed = {"focus_app", "focus_s", "idle_s", "error_signature", "error_age_s", "error_repeats", "call_active", "media_playing", "now_ms"}
        signal = Signal(**{key: value for key, value in params.items() if key in allowed})
        nudge = self.proactive.evaluate(signal)
        if nudge is not None:
            self.emit(bus.proactive(nudge.nudge_id, nudge.title, nudge.body, nudge.source, nudge.confidence))
            return {"nudge": nudge.as_event()}
        return {"nudge": None}

    async def _m_annotate_screen(self, params: dict[str, Any]) -> dict[str, Any]:
        env = bus.annotate(
            list(params.get("annotations") or []),
            clear=bool(params.get("clear", False)),
            sticky=bool(params.get("sticky", False)),
            ttl_ms=params.get("ttl_ms", 6000),
            color=str(params.get("color", "#38e1ff")),
        )
        self.emit(env)
        return {"count": len(env.payload["annotations"]), "clear": env.payload["clear"]}

    async def _m_vision_region(self, params: dict[str, Any]) -> dict[str, Any]:
        request = RegionRequest.parse(params)
        prompt = request.prompt()
        self.history.record("task", "draw-to-ask", body=prompt[:400], status="pending", meta={"bbox": list(request.bbox)})
        return {**request.snapshot(), "prompt": prompt}

    async def _m_personas_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"personas": [p.as_dict() for p in self.registry.list()]}

    async def _m_personas_add(self, params: dict[str, Any]) -> dict[str, Any]:
        from .personas import new_persona

        persona = new_persona(str(params.get("name", "")), role=str(params.get("role", "")), prompt=str(params.get("prompt", "")))
        self.registry.add(persona)
        return {"persona": persona.as_dict()}

    async def _m_personas_delete(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"deleted": self.registry.delete(str(params.get("id", "")))}

    async def _m_agent_confirm(self, _params: dict[str, Any]) -> dict[str, Any]:
        run = self.fsm.confirm_ghost()
        self.emit(bus.orb("acting", "ghost confirmed"))
        return run.snapshot()

    async def _m_history_list(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"rows": self.history.recent(limit=int(params.get("limit", 30)), kind=params.get("kind"))}

    async def _m_skills_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        skills = []
        if self.skills_dir.exists():
            for manifest in sorted(self.skills_dir.glob("*/skill.json")):
                try:
                    skills.append(json.loads(manifest.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    continue
        return {"skills": skills}

    async def _m_scripts_run(self, params: dict[str, Any]) -> dict[str, Any]:
        if not self._power_allows("sandbox"):
            raise RodyError("sandbox is disabled in this power state")
        run = await self.sandbox.run(
            str(params.get("code", "")), lang=str(params.get("lang", "python")), name=str(params.get("name", "script"))
        )
        self.emit(bus.script(run.run_id, run.name, run.lang, run.status, run.exit_code, run.lines[-20:]))
        return run.snapshot()

    async def _m_scripts_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"runs": self.sandbox.list_runs()}

    async def _m_scripts_kill(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"killed": self.sandbox.kill(str(params.get("run_id", "")))}

    async def _m_cron_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"schedules": [entry.__dict__ for entry in self.scheduler.list()]}

    async def _m_cron_add(self, params: dict[str, Any]) -> dict[str, Any]:
        entry = self.scheduler.add(str(params.get("name", "task")), str(params.get("schedule", "")), str(params.get("command", "")))
        return entry.__dict__

    async def _m_doctor_run(self, _params: dict[str, Any]) -> dict[str, Any]:
        return Doctor(self.settings).run()

    async def _m_config_get(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"config": dict(self.config.data)}

    async def _m_config_update(self, params: dict[str, Any]) -> dict[str, Any]:
        return update_setting(self.config, str(params.get("key", "")), params.get("value"))

    async def _m_greeting(self, _params: dict[str, Any]) -> dict[str, Any]:
        from .greeting import compose_greeting

        state = self.fsm.run
        text = compose_greeting(
            twin_name=str(self.twin.data.get("name", "")),
            unresolved=state.pending if state else 0,
            cron_items=len(self.scheduler.list()),
            power_state=self.power.state,
            listening_mode=self.listening.mode,
        )
        return {"text": text}


class BusServer:
    def __init__(self, session: RodySession, auth: BusAuth, host: str = "127.0.0.1", port: int = 7431) -> None:
        self.session = session
        self.auth = auth
        self.host = host
        self.port = port
        self._server = None

    async def handler(self, websocket) -> None:
        try:
            first = await asyncio.wait_for(websocket.recv(), timeout=10)
            env = Envelope.from_json(first)
        except (TimeoutError, Exception):
            await websocket.close(code=CLOSE_MALFORMED, reason="bad handshake")
            return
        if env.kind != "hello" or not self.auth.verify(str(env.payload.get("token", ""))):
            await websocket.close(code=CLOSE_UNAUTHORIZED, reason="bad token")
            return
        await websocket.send(bus.Envelope("hello.ack", {"ok": True, "protocol": 1, "session": "ready"}).encode())
        try:
            async for raw in websocket:
                try:
                    env = Envelope.from_json(raw)
                except Exception:
                    await websocket.send(bus.error(4400, "malformed envelope").encode())
                    continue
                for reply in await self.session.handle(env):
                    await websocket.send(reply.encode())
        except Exception:  # pragma: no cover - transport close
            return

    async def start(self):
        from websockets.asyncio.server import serve

        self._server = await serve(self.handler, self.host, self.port)
        return self._server

    async def serve_forever(self) -> None:  # pragma: no cover - runtime
        server = await self.start()
        await server.serve_forever()

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
