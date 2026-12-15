"""The daemon's localhost bus: session wiring and the WebSocket server.

The request surface is split across cohesive mixins (`server_handlers`,
`server_agent`, `server_tools`); this module owns construction, transport,
voice wiring, schedules, the background observer and the night shift.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
from pathlib import Path
from typing import Any

from . import bus
from .agent.loop import AgentLoop
from .agent.state_machine import AgentFSM
from .bus import BusAuth, Envelope
from .config import ROLE_NAMES, Settings
from .egress_guard import EgressGuard
from .errors import RodyError
from .history import History
from .listening import ListeningController
from .mcp.connectors import FilesystemConnector, WebSearchConnector
from .memory.co_evolve import CoEvolution
from .memory.extractor import MemoryExtractor
from .memory.store import MemoryStore
from .memory.twin import Twin
from .orchestrator import Orchestrator
from .personas import PersonaRegistry
from .power import PowerController
from .proactive.cron import Scheduler
from .proactive.engine import ProactiveEngine, Signal
from .providers.gateway import Gateway
from .redact import Redactor
from .reflex import ReflexRouter
from .sandbox import Sandbox
from .secrets import master_secret
from .self_evolve import NightShiftExplorer, SelfEvolution
from .server_agent import AgentHandlers
from .server_handlers import CoreHandlers
from .server_tools import ToolHandlers
from .settings_live import LiveConfig
from .vault import Vault
from .vision.blindfold import Blindfold
from .vision.observer import ScreenObserver
from .voice.aec import EchoGuard
from .voice.loop import VoiceLoop
from .vram_governor import TorchSampler, VramGovernor

log = logging.getLogger(__name__)

CLOSE_MALFORMED = bus.CLOSE_MALFORMED
CLOSE_UNAUTHORIZED = bus.CLOSE_UNAUTHORIZED


class RodySession(CoreHandlers, AgentHandlers, ToolHandlers):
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
        self.config = config or LiveConfig(data / "RODY_CONFIG.json")
        self.gateway = gateway or Gateway(settings=settings, redactor=self.redactor)
        self.memory = memory or MemoryStore(settings.db_path)  # type: ignore[arg-type]
        self.twin = twin or Twin(data / "USER_TWIN.json")
        self.extractor = extractor or MemoryExtractor(
            self.memory, self.twin, redactor=self.redactor, memory_md=data / "USER_MEMORY.md"
        )
        self.power = power or PowerController(path=data / "power.json")
        self.listening = listening or ListeningController(str(self.config.get("listening_mode") or "wake_word"))
        self.observer = observer or ScreenObserver(
            threshold=settings.screen_threshold, language=self.ui_language()
        )
        self.fsm = fsm or AgentFSM()
        self.history = history or History(data / "history.db")
        self.registry = registry or PersonaRegistry(data / "PERSONAS.json")
        self.scheduler = scheduler or Scheduler(data / "cron.json")
        self.sandbox = sandbox or Sandbox(data / "sandbox", timeout_s=settings.sandbox_timeout_s, history=self.history)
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
            language=self.ui_language(),
        )
        self.skills_dir = data / "skills"
        # The vault is opened lazily: the first provider key, not app launch,
        # is what may touch the Windows Credential Manager.
        self.vault: Vault | None = None
        self.scheduler_interval_s = 2.0
        self.alert_queue: list[dict[str, Any]] = []
        self.remote: Any = None
        self._active_marks: dict[str, Any] = {}
        self._active_window: dict[str, Any] = {}
        self.voice: VoiceLoop | None = None
        self.outbox: list[Envelope] = []
        self.event_sink = None

        # ── agent loop & shell bridge ─────────────────────────────────────
        self.agent_loop = AgentLoop(self)
        self.loop_running = False
        self._shell_attached = False
        self._shell_waiters: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self.confirm_event = asyncio.Event()
        self.resume_event = asyncio.Event()
        self.hand_back_event = asyncio.Event()

        # ── egress, research, orchestration ───────────────────────────────
        allow = [p for p in os.environ.get("RODY_EGRESS_ALLOW", "").split(",") if p.strip()]
        block = [p for p in os.environ.get("RODY_EGRESS_BLOCK", "").split(",") if p.strip()]
        self.egress = EgressGuard(allowlist=allow, blocklist=block, redactor=self.redactor, history=self.history)
        self.web_search = WebSearchConnector(guard=self.egress)
        self.filesystem = FilesystemConnector(data, redactor=self.redactor)
        self.orchestrator = Orchestrator(data / "STATE.json", gateway=self.gateway, history=self.history)
        self.mcp_servers: dict[str, Any] = {}
        self.telegram: Any = None
        self.telegram_task: Any = None
        self._gift_day = ""

        folders = [p for p in str(self.config.get("gift_folders") or "").replace(";", ",").split(",") if p.strip()]
        allowlist = [Path(folder) for folder in folders] or [Path.home() / "Documents", data]
        self.night_shift = NightShiftExplorer(allowlist, data / "gifts", redactor=self.redactor)
        self.night_shift.enable(bool(self.config.get("night_shift")))
        self.self_evolution = SelfEvolution(Path(__file__).resolve().parents[1], self._gate_runner)

        # ── speech output ──────────────────────────────────────────────────
        self.voice_guard = EchoGuard()
        self.vram_gov = VramGovernor("rtx-6gb-balanced")
        self.vram_sampler = TorchSampler()
        self.speaker = None
        self._shadow_browser: Any = None

    # ── language ───────────────────────────────────────────────────────────
    def ui_language(self) -> str:
        return self.config.ui_language

    def speech_language(self) -> str:
        return self.config.speech_language

    # ── vault / gates ──────────────────────────────────────────────────────
    def open_vault(self) -> Vault:
        if self.vault is None:
            self.vault = Vault(self.settings.data_dir / "vault.json", master_secret(self.settings.data_dir).value)
            self.gateway.vault = self.vault
        return self.vault

    async def _gate_runner(self, command: list[str]) -> tuple[bool, str]:
        try:
            process = await asyncio.create_subprocess_exec(
                *command,
                cwd=str(self.settings.data_dir),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
            output, _ = await asyncio.wait_for(process.communicate(), timeout=180)
            return process.returncode == 0, output.decode("utf-8", "replace")
        except (FileNotFoundError, OSError, TimeoutError) as exc:
            return False, str(exc)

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
            log.debug("handler %s failed: %s", method, exc)
            return [bus.error(5500, self.redactor.redact(str(exc)), id=env.id), *self._drain()]

    # ── voice ──────────────────────────────────────────────────────────────
    async def start_voice(self) -> dict[str, Any]:
        if self.voice is None:
            self.voice = VoiceLoop(
                power=self.power,
                listening=self.listening,
                settings=self.settings,
                on_transcript=self._voice_transcript,
                on_state=lambda state: self.emit(
                    bus.orb("listening" if state == "listening_started" else "thinking", "voice")
                ),
                guard=self.voice_guard,
            )
        return (await self.voice.start()).snapshot()

    async def _voice_transcript(self, text: str, lang: str) -> None:
        self.emit(bus.transcript(text, lang=lang, final=True, confidence=0.8))
        # Deterministic reflexes and natural-language schedules come first;
        # only an unmatched utterance spends a model call.
        reflex = await self._m_reflex_run({"text": text})
        if reflex.get("matched"):
            spoken = str(reflex.get("speak") or "")
            if spoken:
                self.emit(bus.speech("chunk", spoken, persona="rody"))
                await self.speak(spoken, "rody", "neutral")
            return
        if not self._power_allows("mic"):
            return
        await self._m_chat_send({"text": text, "role": "fast_voice"})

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

    async def _m_voice_ptt(self, params: dict[str, Any]) -> dict[str, Any]:
        if not self._power_allows("mic"):
            raise RodyError("microphone is off (hibernate)")
        down = bool(params.get("down", True))
        self.emit(bus.orb("listening" if down else "thinking", "push-to-talk"))
        return {"listening": down}

    # ── power & listening ──────────────────────────────────────────────────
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

    # ── schedules ──────────────────────────────────────────────────────────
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
        for entry in self.scheduler.due(now_ms):
            await self.execute_schedule(entry, now_ms)
            ran += 1
        gift = self.night_shift_tick()
        if gift is not None:
            self.emit(bus.skill(str(gift.get("slug", "")), str(gift.get("title", "")), "saved", "", 0))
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

    # ── background observation ─────────────────────────────────────────────
    async def observer_tick(self) -> dict[str, Any] | None:
        """Poll the desktop, gate the frame, and let the proactive engine decide."""
        if not self._shell_attached or not self.power.allows("capture"):
            return None
        try:
            window = await self.request_shell("get_active_window", {}, timeout=5.0)
            title = str(window.get("title", ""))
            process = str(window.get("process", ""))
            self._active_window = {"title": title, "process": process, "hwnd": window.get("hwnd")}
            verdict = self.blindfold.classify(title, process)
            hashed = await self.request_shell("capture_phash", {}, timeout=8.0)
            phash = int(hashed.get("hash", 0) or 0) if isinstance(hashed, dict) else int(hashed or 0)
        except (RodyError, TimeoutError, ValueError):
            return None
        observation = self.observer.observe(phash, bus.now_ms(), blindfolded=verdict.sensitive)
        self.emit(
            bus.observation(
                observation.summary,
                observation.changed,
                observation.distance,
                observation.error_fingerprint,
                observation.should_capture,
            )
        )
        if observation.proactive_candidate and observation.error_fingerprint:
            self.proactive.language = self.ui_language()
            nudge = self.proactive.evaluate(
                Signal(focus_app=process, error_signature=observation.error_fingerprint, error_age_s=90, now_ms=bus.now_ms())
            )
            if nudge is not None:
                self.emit(bus.proactive(nudge.nudge_id, nudge.title, nudge.body, nudge.source, nudge.confidence))
        return {"changed": observation.changed, "captured": observation.should_capture}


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
            log.debug("websocket transport closed")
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
        with contextlib.suppress(Exception):  # bridges are optional, never fatal
            await self.session.start_telegram()
        self._scheduler_task = asyncio.create_task(self._scheduler_loop())
        self._observer_task = asyncio.create_task(self._observer_loop())
        return self._server

    async def _scheduler_loop(self) -> None:
        interval = max(0.02, float(getattr(self.session, "scheduler_interval_s", 2.0)))
        while True:
            try:
                await self.session.tick_schedules()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # pragma: no cover - a bad schedule must not kill the loop
                log.debug("scheduler tick failed: %s", exc)
            await asyncio.sleep(interval)

    async def _observer_loop(self) -> None:
        interval = max(0.5, float(getattr(self.session.settings, "observer_interval_s", 2.0)))
        while True:
            try:
                await self.session.observer_tick()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # pragma: no cover - the observer must not kill the bus
                log.debug("observer tick failed: %s", exc)
            await asyncio.sleep(interval)

    async def serve_forever(self) -> None:  # pragma: no cover - runtime
        server = await self.start()
        await server.serve_forever()

    async def stop(self) -> None:
        for attr in ("_scheduler_task", "_observer_task"):
            task = getattr(self, attr, None)
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
                setattr(self, attr, None)
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
