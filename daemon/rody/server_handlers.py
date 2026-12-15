"""Core session handlers: status, chat, vision, memory, twin and UI plumbing.

Kept out of `server.py` so the transport/voice/orchestration core stays small
and each request family has one obvious home.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict
from typing import Any

from . import bus
from .doctor import Doctor
from .errors import RodyError
from .i18n import translate
from .personas import new_persona
from .proactive.engine import Signal
from .providers.catalog import BY_ID
from .reflex import confirmation_for, parse_duration_minutes
from .session_api import SessionView
from .settings_live import update_setting
from .talk_stream import TalkStreamer
from .tts_router import parse_reply
from .vision.forms import FormField, plan_form
from .vision.framing import VideoWindow, aspect_of, resize_for_vision
from .vision.region import RegionRequest


class CoreHandlers(SessionView):
    remote: Any
    # ── status & reflex ────────────────────────────────────────────────────
    async def _m_status(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {
            "version": "0.1.0",
            "power": self.power.snapshot(),
            "listening": {"mode": self.listening.mode, "snoozed_until_ms": self.listening.snoozed_until_ms},
            "gateway": self.gateway.describe(),
            "memory_count": self.memory.count(),
            "personas": [p.id for p in self.registry.list()],
            "agent": self.fsm.run.snapshot() if self.fsm.run else None,
            "ui_language": self.ui_language(),
            "speech_language": self.speech_language(),
            "shell_attached": bool(self._shell_attached),
            "loop_running": bool(self.device_busy()),
        }

    async def _m_shell_attach(self, params: dict[str, Any]) -> dict[str, Any]:
        """Called by the Tauri shell once its bus is live and commands work.

        A plain browser HUD can hold the bus token, but it has no native shell:
        only an explicit `native: true` from the packaged app enables capture
        and input dispatch.
        """
        if params.get("native"):
            self._shell_attached = True
        return {"attached": bool(self._shell_attached)}

    async def _m_reflex_run(self, params: dict[str, Any]) -> dict[str, Any]:
        raw_text = str(params.get("text", ""))
        language = self.ui_language()
        intent = self.reflex.match(raw_text)
        if intent is None:
            spoken = raw_text.lower()
            if any(word in spoken for word in ("فكرني", "ذكرني", "remind me")):
                minutes = parse_duration_minutes(raw_text) or 10
                entry = self.scheduler.add("reminder", f"after {minutes} minutes", f"say:{raw_text}")
                return {
                    "matched": True,
                    "intent": "remind",
                    "schedule": entry.__dict__,
                    "speak": translate(language, "reflex.remind", minutes=minutes),
                }
            from .proactive.cron import parse_schedule

            spec = parse_schedule(raw_text)
            if spec is not None and any(
                word in spoken
                for word in ("كل", "يوم", "every", "daily", "اسبوع", "أسبوع", "بعد", "once", "مرة واحدة", "مره واحده")
            ):
                entry = self.scheduler.add(raw_text[:50], raw_text, f"say:{raw_text}")
                return {
                    "matched": True,
                    "intent": "schedule",
                    "schedule": entry.__dict__,
                    "speak": translate(language, "reflex.scheduled", spec=spec.describe()),
                }
            return {"matched": False}
        if intent.name in {"hibernate", "full_pause"}:
            state = "hibernate" if intent.name == "hibernate" else "full_pause"
            self.power.enter(state, by="voice")
            self.emit(bus.power(state, "voice"))
        elif intent.name in {"mode_wake", "mode_ambient"}:
            self.listening.set_mode("wake_word" if intent.name == "mode_wake" else "ambient", by="voice")
            self.config.update("listening_mode", self.listening.mode)
        elif intent.name == "snooze":
            self.listening.snooze(int(intent.args.get("minutes", "10")), now_ms=bus.now_ms())
        elif intent.name == "forget_last":
            removed = self.extractor.forget_last(1)
            self.emit(bus.memory("forgotten", removed))
        elif intent.name == "incognito_on":
            self.extractor.set_incognito(True)
            self.emit(bus.memory("incognito_on"))
        elif intent.name == "incognito_off":
            self.extractor.set_incognito(False)
            self.emit(bus.memory("incognito_off"))
        elif intent.name == "screenshot" and self._shell_attached:
            await self.request_shell("capture_screen_region", {"bbox": [0, 0, 1, 1]}, timeout=15)
        return {
            "matched": True,
            "intent": intent.name,
            "args": intent.args,
            "speak": confirmation_for(intent, self.speech_language_for_text()),
        }

    def speech_language_for_text(self) -> str:
        speech = self.speech_language()
        return speech if speech != "auto" else self.ui_language()

    def _resolve_mark(self, element_id: str) -> dict | None:
        marks = self._active_marks or {}
        return marks.get(str(element_id))

    # ── chat ───────────────────────────────────────────────────────────────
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
            {"role": "system", "content": persona.speech_prompt(self.speech_language())},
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
        if self.config.get("reply_output") != "voice":
            self.emit(bus.speech("chunk", cleaned[:500], persona=persona.id))
        self.emit(bus.orb("speaking", "reply"))
        await self.speak(cleaned, persona.id, mood)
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

    async def speak(self, text: str, persona: str = "rody", mood: str = "neutral") -> bool:
        """Play a reply through the real audio pipeline, respecting the output pref."""
        if self.config.get("reply_output") == "text":
            return False
        speaker = self.ensure_speaker()
        if speaker is None:
            return False
        voice = None
        try:
            voice = self.registry.voice_for(persona, speaker.engine.tier).get("voice")
        except (KeyError, AttributeError):
            voice = None
        speech = self.speech_language()
        lang = "ar" if speech == "ar-EG" else "en"
        await speaker.say(text, lang, persona=persona, mood=mood, voice=voice)
        return True

    def ensure_speaker(self):
        if self.speaker is not None:
            return self.speaker
        try:
            from .voice.tts import (
                NullSink,
                SoundDeviceSink,
                Speaker,
                build_engine,
                probe_engines,
                select_tier,
            )

            tier = select_tier(str(self.config.get("tts_tier", "auto")), probe_engines())
            engine = build_engine(tier, self.settings)
            sink = NullSink()
            try:
                import importlib.util

                if importlib.util.find_spec("sounddevice") is not None:
                    sink = SoundDeviceSink()
            except (ImportError, ValueError):
                sink = NullSink()
            self.speaker = Speaker(engine, sink, self.voice_guard)
            self.vram_gov.observe(self.vram_sampler.sample())
            return self.speaker
        except Exception:  # pragma: no cover - optional audio stack
            self.speaker = None
            return None

    # ── vision ─────────────────────────────────────────────────────────────
    async def _m_vision_window(self, params: dict[str, Any]) -> dict[str, Any]:
        """The shell reports the focused window for Blindfold + observation."""
        self._shell_attached = True
        verdict = self.blindfold.classify(str(params.get("title", "")), str(params.get("process", "")))
        self._active_window = {
            "title": str(params.get("title", "")),
            "process": str(params.get("process", "")),
            "hwnd": params.get("hwnd"),
        }
        self.observer.set_language(self.ui_language())
        return {"blindfold": verdict.kind, "sensitive": verdict.sensitive}

    async def _m_vision_region(self, params: dict[str, Any]) -> dict[str, Any]:
        request = RegionRequest.parse(params)
        prompt = request.prompt(self.speech_language_for_text())
        self.history.record("task", "draw-to-ask", body=prompt[:400], status="pending", meta={"bbox": list(request.bbox)})
        image = ""
        window = self._active_window or {}
        verdict = self.blindfold.classify(str(window.get("title", "")), str(window.get("process", "")))
        if verdict.sensitive:
            raise RodyError("draw-to-ask is blindfolded on this window")
        if self._shell_attached:
            captured = await self.request_shell(
                "capture_screen_region", {"bbox": list(request.bbox)}, timeout=15
            )
            image = str(captured.get("image", "")) if isinstance(captured, dict) else ""
        if self.gateway is None:
            raise RodyError("no vision model is configured")
        user_content: Any = prompt
        if image:
            user_content = [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image}"}},
            ]
        result = await self.gateway.chat(
            "vision",
            [
                {"role": "system", "content": "You are Rody's eyes: precise, brief, Egyptian Arabic when asked."},
                {"role": "user", "content": user_content},
            ],
            max_tokens=300,
        )
        reply, mood = parse_reply(result.text)
        reply = reply or result.text
        x, y, w, h = request.bbox
        center = {"x": (x + w / 2) * 1920, "y": (y + h / 2) * 1080}
        annotations = [
            {"shape": "circle", "center": center, "r": max(36.0, w * 1920 / 2), "color": "#38e1ff"},
            {"shape": "callout", "pos": {"x": min(1600.0, center["x"] + 40), "y": max(40.0, center["y"] - 70)}, "text": reply[:160], "color": "#7ef2a8"},
        ]
        self.emit(bus.annotate(annotations, ttl_ms=12_000))
        self.emit(bus.speech("chunk", reply[:500], persona="rody"))
        self.emit(bus.orb("speaking", "vision"))
        await self.speak(reply, "rody", mood)
        self.history.record("task", "draw-to-ask", body=reply[:400], status="done", meta={"bbox": list(request.bbox)})
        return {**request.snapshot(), "prompt": prompt, "answer": reply, "captured": bool(image)}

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

    async def _m_clipboard_read(self, params: dict[str, Any]) -> dict[str, Any]:
        from .vision.clipboard import ClipboardReader

        reader = ClipboardReader(self.blindfold, self.redactor)
        result = reader.read(str(params.get("title", "")), str(params.get("process", "")))
        return {"allowed": result.allowed, "text": result.text, "reason": result.reason, "redactions": result.redactions}

    async def _m_council_run(self, params: dict[str, Any]) -> dict[str, Any]:
        from .council import Council

        council = Council(self.registry, self.gateway)
        self._council_task = asyncio.current_task()
        try:
            turns = await council.run(
                str(params.get("topic", "")),
                [str(p) for p in (params.get("personas") or ["rody", "ahmed", "nour"])],
                rounds=max(1, min(3, int(params.get("rounds", 1)))),
                on_event=lambda payload: self.emit(bus.Envelope("event.council", payload)),
            )
        finally:
            self._council_task = None
        return {"turns": [{"persona": turn.persona_id, "name": turn.name, "text": turn.text, "mood": turn.mood} for turn in turns]}

    async def _m_council_interrupt(self, _params: dict[str, Any]) -> dict[str, Any]:
        task = getattr(self, "_council_task", None)
        if task is not None and not task.done():
            task.cancel()
        return {"interrupted": True}

    # ── memory & twin ──────────────────────────────────────────────────────
    async def _m_memory_list(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"rows": self.memory.list(kind=params.get("kind"), limit=int(params.get("limit", 50)), pinned_only=bool(params.get("pinned")))}

    async def _m_memory_search(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"results": self.memory.search(str(params.get("query", "")), limit=int(params.get("limit", 5)))}

    async def _m_memory_add(self, params: dict[str, Any]) -> dict[str, Any]:
        note_id = self.memory.add(str(params.get("text", "")), kind=str(params.get("kind", "fact")))
        return {"id": note_id, "count": self.memory.count()}

    async def _m_memory_forget_last(self, params: dict[str, Any]) -> dict[str, Any]:
        removed = self.extractor.forget_last(int(params.get("count", 1)))
        self.emit(bus.memory("forgotten", removed))
        return {"removed": removed}

    async def _m_memory_forget(self, params: dict[str, Any]) -> dict[str, Any]:
        removed = self.memory.forget(int(params.get("id", 0)))
        self.emit(bus.memory("forgotten", int(removed)))
        return {"removed": removed}

    async def _m_memory_edit(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"edited": self.memory.edit(int(params.get("id", 0)), text=params.get("text"), tags=params.get("tags"))}

    async def _m_memory_purge(self, params: dict[str, Any]) -> dict[str, Any]:
        removed = self.extractor.forget_matching(str(params.get("text", "")))
        self.emit(bus.memory("forgotten", removed, str(params.get("text", ""))))
        return {"removed": removed}

    async def _m_memory_incognito(self, params: dict[str, Any]) -> dict[str, Any]:
        on = self.extractor.set_incognito(bool(params.get("on", True)))
        self.emit(bus.memory("incognito_on" if on else "incognito_off"))
        return {"incognito": on}

    async def _m_twin_get(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"twin": dict(self.twin.data)}

    async def _m_twin_update(self, params: dict[str, Any]) -> dict[str, Any]:
        key = str(params.get("key", ""))
        value = params.get("value")
        applied = self.twin.update(key, value)
        return {"key": key, "value": applied, "twin": dict(self.twin.data)}

    # ── observation & proactive ────────────────────────────────────────────
    async def _m_observer_observe(self, params: dict[str, Any]) -> dict[str, Any]:
        verdict = self.blindfold.classify(str(params.get("title", "")), str(params.get("process", "")))
        self.observer.set_language(self.ui_language())
        observation = self.observer.observe(
            int(params.get("phash", 0)),
            int(params.get("now_ms", bus.now_ms())),
            error_text=params.get("error_text"),
            forced=bool(params.get("forced")),
            blindfolded=verdict.sensitive,
            hibernating=not self.power.allows("capture"),
        )
        self.emit(bus.observation(observation.summary, observation.changed, observation.distance, observation.error_fingerprint, observation.should_capture))
        return {
            "should_capture": observation.should_capture,
            "changed": observation.changed,
            "distance": observation.distance,
            "blindfold": verdict.kind,
            "proactive_candidate": observation.proactive_candidate,
            "summary": observation.summary,
        }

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

    async def _m_proactive_evaluate(self, params: dict[str, Any]) -> dict[str, Any]:
        allowed = {"focus_app", "focus_s", "idle_s", "error_signature", "error_fingerprint", "error_age_s", "error_repeats", "call_active", "media_playing", "now_ms"}
        values = {key: value for key, value in params.items() if key in allowed}
        if "error_fingerprint" in values and "error_signature" not in values:
            values["error_signature"] = values.pop("error_fingerprint")
        signal = Signal(**values)
        self.proactive.language = self.ui_language()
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

    # ── providers, personas, settings, history ────────────────────────────
    async def _m_provider_set_key(self, params: dict[str, Any]) -> dict[str, Any]:
        provider = str(params.get("provider", "")).strip()
        key = str(params.get("key", "")).strip()
        if provider not in BY_ID:
            raise RodyError(f"unknown provider {provider!r}")
        if not key:
            raise RodyError("a key is required")
        if self.vault is None:
            self.open_vault()
        self.vault.set(f"provider:{provider}", key)  # type: ignore[union-attr]
        self.redactor.add_secret(key)
        return {"provider": provider, "saved": True}

    async def _m_personas_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"personas": [p.as_dict() for p in self.registry.list()]}

    async def _m_personas_add(self, params: dict[str, Any]) -> dict[str, Any]:
        persona = new_persona(str(params.get("name", "")), role=str(params.get("role", "")), prompt=str(params.get("prompt", "")))
        self.registry.add(persona)
        return {"persona": persona.as_dict()}

    async def _m_personas_delete(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"deleted": self.registry.delete(str(params.get("id", "")))}

    async def _m_personas_update(self, params: dict[str, Any]) -> dict[str, Any]:
        persona_id = str(params.get("id", ""))
        fields = {key: value for key, value in params.items() if key not in {"id"}}
        persona = self.registry.update(persona_id, **fields)
        return {"persona": persona.as_dict()}

    async def _m_history_list(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"rows": self.history.recent(limit=int(params.get("limit", 30)), kind=params.get("kind"))}

    async def _m_doctor_run(self, _params: dict[str, Any]) -> dict[str, Any]:
        return Doctor(self.settings, vault=self.vault).run()

    async def _m_config_get(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"config": dict(self.config.data)}

    async def _m_config_update(self, params: dict[str, Any]) -> dict[str, Any]:
        key = str(params.get("key", ""))
        result = update_setting(self.config, key, params.get("value"))
        if key in {"ui_language", "speech_language", "language"}:
            self.apply_language()
        return result

    async def _m_greeting(self, _params: dict[str, Any]) -> dict[str, Any]:
        from .greeting import compose_greeting

        state = self.fsm.run
        text = compose_greeting(
            twin_name=str(self.twin.data.get("name", "")),
            unresolved=state.pending if state else 0,
            ready_gifts=len(self.night_shift.list_gifts()) if self.night_shift else 0,
            cron_items=len(self.scheduler.list()),
            power_state=self.power.state,
            listening_mode=self.listening.mode,
            language=self.ui_language(),
        )
        return {"text": text}

    async def _m_remote_info(self, _params: dict[str, Any]) -> dict[str, Any]:
        from .remote import RemoteApp

        if self.remote is None:
            self.remote = RemoteApp(self._remote_command, language=self.ui_language())
            self.register_webhooks()
        self.remote.set_language(self.ui_language())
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

    def apply_language(self) -> None:
        language = self.ui_language()
        self.observer.set_language(language)
        self.proactive.language = language
        if self.remote is not None:
            self.remote.set_language(language)
        self.emit(bus.Envelope("event.memory", {"op": "language", "count": 0, "text": language}))
