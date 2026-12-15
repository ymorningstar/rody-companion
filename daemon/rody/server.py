"""The daemon's localhost bus: session wiring and the WebSocket server.

`RodySession.handle` is a pure-ish (async) request handler so it can be tested
without sockets. `BusServer` adds the authenticated WebSocket transport used by
the Tauri shell.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from dataclasses import asdict
from typing import Any

from . import bus
from .agent.ghost import GhostRehearsal
from .agent.planner import PlannedAction, parse_plan
from .agent.state_machine import AgentFSM
from .bus import BusAuth, Envelope
from .config import ROLE_NAMES, Settings
from .doctor import Doctor
from .errors import RodyError
from .history import History
from .listening import ListeningController
from .memory.co_evolve import CoEvolution
from .memory.extractor import MemoryExtractor
from .memory.store import MemoryStore
from .memory.twin import Twin
from .personas import PersonaRegistry
from .power import PowerController
from .proactive.cron import Scheduler, parse_schedule
from .proactive.engine import ProactiveEngine, Signal
from .providers.catalog import BY_ID
from .providers.gateway import Gateway
from .redact import Redactor
from .reflex import ReflexRouter, confirmation_for, parse_duration_minutes
from .remote import RemoteApp
from .sandbox import Sandbox
from .secrets import master_secret
from .settings_live import LiveConfig, update_setting
from .talk_stream import TalkStreamer
from .tts_router import parse_reply
from .vault import Vault
from .vision.blindfold import Blindfold
from .vision.clipboard import ClipboardReader
from .vision.forms import FormField, plan_form
from .vision.framing import VideoWindow, aspect_of, resize_for_vision
from .vision.marks import Mark
from .vision.observer import ScreenObserver
from .vision.region import RegionRequest
from .voice.loop import VoiceLoop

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
        self.memory = memory or MemoryStore(settings.db_path)  # type: ignore[arg-type]
        self.twin = twin or Twin(data / "USER_TWIN.json")
        self.extractor = extractor or MemoryExtractor(self.memory, self.twin, redactor=self.redactor, memory_md=data / "USER_MEMORY.md")
        self.power = power or PowerController(path=data / "power.json")
        self.listening = listening or ListeningController(config.listening_mode if config else "wake_word")  # type: ignore[attr-defined]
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
        # The vault is opened lazily: the first provider key, not app launch,
        # is what may touch the Windows Credential Manager.
        self.vault = None
        self.scheduler_interval_s = 2.0
        self.alert_queue: list[dict[str, Any]] = []
        self.remote: RemoteApp | None = None
        self._active_marks: dict[str, Any] = {}
        self.voice: VoiceLoop | None = None
        self.outbox: list[Envelope] = []
        #: When the WebSocket server is attached, events are pushed the moment
        #: they happen instead of waiting for the request to finish.
        self.event_sink = None

    # ── events ─────────────────────────────────────────────────────────────
    def emit(self, env: Envelope) -> None:
        self.outbox.append(env)
        sink = self.event_sink
        if sink is not None:
            with contextlib.suppress(Exception):  # pragma: no cover - transport teardown
                sink(env)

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
        raw_text = str(params.get("text", ""))
        intent = self.reflex.match(raw_text)
        if intent is None:
            spoken = raw_text.lower()
            if any(word in spoken for word in ("فكرني", "ذكرني", "remind me")):
                minutes = parse_duration_minutes(raw_text) or 10
                entry = self.scheduler.add("تذكير", f"بعد {minutes} دقيقة", f"say:{raw_text}")
                return {
                    "matched": True,
                    "intent": "remind",
                    "schedule": entry.__dict__,
                    "speak": f"تمام، هفكرك بعد {minutes} دقيقة.",
                }
            spec = parse_schedule(raw_text)
            if spec is not None and any(word in spoken for word in ("كل", "يوم", "every", "daily", "اسبوع", "أسبوع", "بعد", "once", "مرة واحدة", "مره واحده")):
                entry = self.scheduler.add(raw_text[:50], raw_text, f"say:{raw_text}")
                return {
                    "matched": True,
                    "intent": "schedule",
                    "schedule": entry.__dict__,
                    "speak": f"تمام، عملت موعد: {spec.describe()}.",
                }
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

    def _resolve_mark(self, element_id: str) -> dict | None:
        marks = self._active_marks or {}
        rect = marks.get(str(element_id))
        return rect

    async def _m_chat_send(self, params: dict[str, Any]) -> dict[str, Any]:
        if not self._power_allows("mic"):
            raise RodyError("Rody is hibernating", hint="Press Ctrl+Alt+R to wake")
        text = str(params.get("text", "")).strip()
        role = str(params.get("role", "fast_voice"))
        persona_id = str(params.get("persona", "rody"))
        try:
            persona = self.registry.get(persona_id)
        except KeyError:
            persona = self.registry.get("rody")
        self._active_marks = {
            str(item.get("id")): item.get("rect")
            for item in (params.get("marks") or [])
            if isinstance(item, dict) and item.get("id") is not None
        }
        facts = self.memory.search(text, limit=4)
        context = "\n".join(f"- {fact['text']}" for fact in facts)  # type: ignore[attr-defined]
        style = str(self.twin.data.get("communication_style", ""))
        history = [m for m in (params.get("history") or []) if isinstance(m, dict) and m.get("content")][-10:]
        messages = [
            {"role": "system", "content": persona.personality_prompt},
            {"role": "system", "content": f"User style: {style}\nKnown context:\n{context or '(none)'}"},
            *[{"role": str(m.get("role", "user")), "content": str(m.get("content", ""))} for m in history],
            {"role": "user", "content": text},
        ]
        self.emit(bus.orb("thinking", "chat"))
        result = await self.gateway.chat(role, messages, max_tokens=int(params.get("max_tokens", 400)))
        spoken, mood = parse_reply(result.text)
        if not spoken:
            spoken = result.text
        streamer = TalkStreamer(self._resolve_mark)
        annotations: list[dict[str, Any]] = []
        parts: list[str] = []
        for event in streamer.feed(spoken) + streamer.flush():
            if event.kind == "speech":
                parts.append(event.text)
            elif event.annotation:
                annotations.append(event.annotation)
        cleaned = " ".join(part.strip() for part in parts if part.strip()).strip() or spoken
        if annotations:
            self.emit(bus.annotate(annotations, ttl_ms=int(params.get("annotation_ttl_ms", 8000))))
        self.emit(bus.speech("chunk", cleaned[:500], persona=persona.id))
        self.emit(bus.orb("speaking", "reply"))
        self.extractor.absorb(text, source="user")
        self.history.record("task", text[:80] or "chat", body=cleaned[:400], status="done")
        return {
            "text": cleaned,
            "mood": mood,
            "persona": persona.id,
            "provider": result.provider,
            "model": result.model,
            "usage_tokens": result.usage_tokens,
            "annotations": len(annotations),
        }

    async def _m_forms_plan(self, params: dict[str, Any]) -> dict[str, Any]:
        fields = [
            FormField(
                name=str(item.get("name", "")),
                label=str(item.get("label", "")),
                field_type=str(item.get("field_type", "text")),
                required=bool(item.get("required", True)),
            )
            for item in (params.get("fields") or [])
            if isinstance(item, dict)
        ]
        facts = {str(key): str(value) for key, value in dict(params.get("facts") or {}).items()}
        facts.update({key: value for key, value in self.twin.data.items() if isinstance(value, str) and value})
        plan = plan_form(fields, facts)
        return {**asdict(plan), "ready": plan.ready, "narration": plan.narration()}

    async def _m_video_context(self, params: dict[str, Any]) -> dict[str, Any]:
        window = VideoWindow(now_s=float(params.get("now_s", 0)), seconds=float(params.get("seconds", 30)))
        segments = [
            (float(item[0]), float(item[1]), str(item[2]))
            for item in (params.get("segments") or [])
            if isinstance(item, (list, tuple)) and len(item) >= 3
        ]
        kept = window.filter(segments)
        return {"label": window.label(), "segments": [list(item) for item in kept]}

    async def _m_vision_frame(self, params: dict[str, Any]) -> dict[str, Any]:
        width = int(params.get("width", 0))
        height = int(params.get("height", 0))
        resized = resize_for_vision(width, height, int(params.get("max_edge", 1568)))
        return {"width": resized[0], "height": resized[1], "aspect": aspect_of(width, height)}

    async def _m_council_run(self, params: dict[str, Any]) -> dict[str, Any]:
        from .council import Council

        council = Council(self.registry, self.gateway)
        turns = await council.run(
            str(params.get("topic", "")),
            [str(p) for p in (params.get("personas") or ["rody", "ahmed", "nour"])],
            rounds=max(1, min(3, int(params.get("rounds", 1)))),
            on_event=lambda payload: self.emit(bus.Envelope("event.council", payload)),
        )
        return {"turns": [{"persona": turn.persona_id, "name": turn.name, "text": turn.text, "mood": turn.mood} for turn in turns]}

    async def _m_clipboard_read(self, params: dict[str, Any]) -> dict[str, Any]:
        reader = ClipboardReader(self.blindfold, self.redactor)
        result = reader.read(str(params.get("title", "")), str(params.get("process", "")))
        return {"allowed": result.allowed, "text": result.text, "reason": result.reason, "redactions": result.redactions}

    async def _m_memory_list(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"rows": self.memory.list(kind=params.get("kind"), limit=int(params.get("limit", 50)))}

    async def _m_twin_get(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"twin": dict(self.twin.data)}

    async def _m_remote_info(self, _params: dict[str, Any]) -> dict[str, Any]:
        if self.remote is None:
            self.remote = RemoteApp(self._remote_command)
        loop = asyncio.get_running_loop()
        return self.remote.start(loop)

    async def _m_remote_stop(self, _params: dict[str, Any]) -> dict[str, Any]:
        if self.remote is not None:
            self.remote.stop()
        return {"stopped": True}

    def _remote_command(self, method: str, params: dict[str, Any]):
        async def run() -> dict[str, Any]:
            replies = await self.handle(bus.request(method, params))
            for reply in replies:
                if reply.kind == "result":
                    return dict(reply.payload.get("payload") or {})
                if reply.kind == "error":
                    return {"error": reply.payload.get("message")}
            return {}

        return run()

    async def _m_power_set(self, params: dict[str, Any]) -> dict[str, Any]:
        state = self.power.enter(str(params.get("state", "active")), by=str(params.get("by", "orb")), now_ms=bus.now_ms())
        self.emit(bus.power(state, str(params.get("by", "orb"))))
        return self.power.snapshot()

    async def _m_power_wake(self, params: dict[str, Any]) -> dict[str, Any]:
        self.power.wake(by=str(params.get("by", "hotkey")), now_ms=bus.now_ms())
        self.emit(bus.power("active", str(params.get("by", "hotkey"))))
        self.flush_alerts(bus.now_ms())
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

    async def _m_agent_reset(self, _params: dict[str, Any]) -> dict[str, Any]:
        self.fsm.run = None
        self.emit(bus.orb("dormant", "reset"))
        return {"reset": True}

    async def start_voice(self) -> dict[str, Any]:
        if self.voice is None:
            self.voice = VoiceLoop(
                power=self.power,
                listening=self.listening,
                settings=self.settings,
                on_transcript=self._voice_transcript,
                on_state=lambda state: self.emit(bus.orb("listening" if state == "listening_started" else "thinking", "voice")),
            )
        return (await self.voice.start()).snapshot()

    async def _voice_transcript(self, text: str, lang: str) -> None:
        self.emit(bus.transcript(text, lang=lang, final=True, confidence=0.8))
        await self.handle(bus.request("chat.send", {"text": text, "role": "fast_voice"}))

    async def _m_voice_status(self, _params: dict[str, Any]) -> dict[str, Any]:
        if self.voice is None:
            self.voice = VoiceLoop(power=self.power, listening=self.listening, settings=self.settings)
        return self.voice.probe().snapshot()

    async def _m_voice_start(self, _params: dict[str, Any]) -> dict[str, Any]:
        return await self.start_voice()

    async def _m_voice_stop(self, _params: dict[str, Any]) -> dict[str, Any]:
        if self.voice is None:
            return {"running": False}
        return (await self.voice.stop()).snapshot()

    async def _m_agent_step_result(self, params: dict[str, Any]) -> dict[str, Any]:
        self.history.record(
            "task",
            f"shell:{params.get('command', '')}",
            body=str(params.get("error", ""))[:300],
            status="done" if params.get("ok") else "failed",
        )
        return {"recorded": True}

    async def _m_vision_phash(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            phash = int(params.get("hash", 0))
        except (TypeError, ValueError) as exc:
            raise RodyError("invalid phash") from exc
        merged = {"phash": phash}
        for key in ("title", "process", "error_text"):
            if key in params:
                merged[key] = params[key]
        return await self._m_observer_observe(merged)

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
                self.emit(bus.shell_exec("mouse_click", {"mark": record.args["mark"]}))
                emitted += 1
        return {"emitted": emitted}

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
            self.emit,  # type: ignore[arg-type]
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

    async def _m_provider_set_key(self, params: dict[str, Any]) -> dict[str, Any]:
        provider = str(params.get("provider", "")).strip()
        key = str(params.get("key", "")).strip()
        if provider not in BY_ID:
            raise RodyError(f"unknown provider {provider!r}")
        if not key:
            raise RodyError("a key is required")
        if self.vault is None:
            self.vault = Vault(self.settings.data_dir / "vault.json", master_secret(self.settings.data_dir).value)  # type: ignore[assignment]
            if getattr(self.gateway, "vault", None) is None:
                self.gateway.vault = self.vault
        self.vault.set(f"provider:{provider}", key)  # type: ignore[attr-defined]
        self.redactor.add_secret(key)
        return {"provider": provider, "saved": True}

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

    async def _m_cron_run(self, params: dict[str, Any]) -> dict[str, Any]:
        entry = next((item for item in self.scheduler.list() if item.id == params.get("id")), None)
        if entry is None:
            raise RodyError("unknown schedule")
        await self.execute_schedule(entry, bus.now_ms())
        return {"ran": entry.id, "status": "ok"}

    async def _m_cron_remove(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"removed": self.scheduler.remove(str(params.get("id", "")))}

    async def _m_cron_toggle(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"enabled": self.scheduler.set_enabled(str(params.get("id", "")), bool(params.get("enabled", True)))}

    async def _m_doctor_run(self, _params: dict[str, Any]) -> dict[str, Any]:
        return Doctor(self.settings).run()

    async def _m_config_get(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"config": dict(self.config.data)}

    async def _m_config_update(self, params: dict[str, Any]) -> dict[str, Any]:
        return update_setting(self.config, str(params.get("key", "")), params.get("value"))

    async def execute_schedule(self, entry: Any, now_ms: int) -> str:
        """Run one scheduled task. Silent during hibernate; alerts queue."""
        command = str(entry.command or "").strip()
        status = "done"
        text = ""
        if command.startswith("script:"):
            run = await self.sandbox.run(command[len("script:"):].strip(), name=entry.name)
            status = run.status
            self.emit(bus.script(run.run_id, run.name, run.lang, run.status, run.exit_code, run.lines[-20:]))
            text = f"script {entry.name}: {run.status}"
        else:
            text = command[len("say:"):].strip() if command.startswith("say:") else command
        if text:
            alert = {
                "nudge_id": f"nudge-{entry.id}-{now_ms}",
                "title": entry.name,
                "body": text,
                "source": "schedule",
                "confidence": 1.0,
            }
            can_speak = self.power.allows("proactive") and not self.settings.dnd and not self.listening.is_snoozed(now_ms)
            if can_speak:
                self.emit(bus.proactive(**alert))
            else:
                self.alert_queue.append(alert)
        self.scheduler.mark_run(entry.id, now_ms)
        self.history.record("cron", entry.name, body=text[:300], ref=entry.id, status=status)
        return status

    async def tick_schedules(self, now_ms: int | None = None) -> int:
        now_ms = bus.now_ms() if now_ms is None else now_ms
        ran = 0
        for entry in self.scheduler.due(now_ms):  # type: ignore[attr-defined]
            await self.execute_schedule(entry, now_ms)
            ran += 1
        return ran

    def flush_alerts(self, now_ms: int) -> int:
        if not (self.power.allows("proactive") and not self.settings.dnd):
            return 0
        flushed = 0
        while self.alert_queue:
            alert = self.alert_queue.pop(0)
            self.emit(bus.proactive(**alert))
            flushed += 1
        return flushed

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
        except Exception:
            await websocket.close(code=CLOSE_MALFORMED, reason="bad handshake")
            return
        if env.kind != "hello" or not self.auth.verify(str(env.payload.get("token", ""))):
            await websocket.close(code=CLOSE_UNAUTHORIZED, reason="bad token")
            return

        outbox: asyncio.Queue[Envelope | None] = asyncio.Queue()

        async def sender() -> None:
            while True:
                item = await outbox.get()
                if item is None:
                    return
                try:
                    await websocket.send(item.encode())
                except Exception:  # pragma: no cover - peer gone
                    return

        send_task = asyncio.create_task(sender())
        self.session.event_sink = outbox.put_nowait  # type: ignore[assignment]
        outbox.put_nowait(bus.Envelope("hello.ack", {"ok": True, "protocol": 1, "session": "ready"}))
        tasks: set[asyncio.Task] = set()

        async def dispatch(env: Envelope) -> None:
            # Requests run concurrently so Abort/Pause/Annotate land while a
            # long automation step or speech turn is still in flight.
            try:
                for reply in await self.session.handle(env):
                    if reply.kind in {"result", "error"}:
                        outbox.put_nowait(reply)
            except Exception as exc:  # pragma: no cover - defensive
                outbox.put_nowait(bus.error(5500, str(exc), id=env.id))

        try:
            async for raw in websocket:
                try:
                    env = Envelope.from_json(raw)
                except Exception:
                    outbox.put_nowait(bus.error(4400, "malformed envelope"))
                    continue
                task = asyncio.create_task(dispatch(env))
                tasks.add(task)
                task.add_done_callback(tasks.discard)
        except Exception:  # pragma: no cover - transport close
            pass
        finally:
            self.session.event_sink = None
            for task in tasks:
                task.cancel()
            outbox.put_nowait(None)
            try:
                await asyncio.wait_for(send_task, timeout=2)
            except (TimeoutError, asyncio.CancelledError):
                send_task.cancel()

    async def start(self):
        from websockets.asyncio.server import serve

        self._server = await serve(self.handler, self.host, self.port)
        with contextlib.suppress(Exception):  # a busy mic must never block the bus
            await self.session.start_voice()
        self._scheduler_task = asyncio.create_task(self._scheduler_loop())
        return self._server

    async def _scheduler_loop(self) -> None:
        interval = max(0.02, float(getattr(self.session, "scheduler_interval_s", 2.0)))
        while True:
            try:
                await self.session.tick_schedules()
            except asyncio.CancelledError:
                raise
            except Exception:  # pragma: no cover - a bad schedule must not kill the loop
                pass
            await asyncio.sleep(interval)

    async def serve_forever(self) -> None:  # pragma: no cover - runtime
        server = await self.start()
        await server.serve_forever()

    async def stop(self) -> None:
        task = getattr(self, "_scheduler_task", None)
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass
            self._scheduler_task = None
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
