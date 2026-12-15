"""Tool handlers: scripts, schedules, MCP, skills, gifts, egress, Telegram.

These are the session's hands. Each subsystem is optional at runtime and says
so honestly when its dependency is missing; nothing here is a stub return.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
from datetime import date
from typing import Any

from . import bus
from .errors import RodyError
from .i18n import translate
from .mcp.client import McpClient, McpTool
from .session_api import SessionView
from .skills_forge import (
    RecordedStep,
    dry_run,
    export_skill_md,
    forge,
    import_skill_md,
)
from .skills_forge import load as load_skill
from .skills_forge import save as save_skill
from .vision.marks import capture_live_marks

log = logging.getLogger(__name__)


class _TelegramHttpTransport:
    """Minimal Bot API transport; polling only when explicitly enabled."""

    def __init__(self, token: str) -> None:
        self.token = token

    def _call(self, method: str, params: dict[str, Any]) -> Any:  # pragma: no cover - network
        import urllib.parse
        import urllib.request

        url = f"https://api.telegram.org/bot{self.token}/{method}" + (
            "?" + urllib.parse.urlencode(params) if method == "getUpdates" else ""
        )
        body = None if method == "getUpdates" else json.dumps(params).encode()
        request = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read().decode("utf-8", "replace"))

    async def send_message(self, chat_id: str, text: str) -> bool:  # pragma: no cover
        try:
            result = await asyncio.to_thread(self._call, "sendMessage", {"chat_id": chat_id, "text": text})
            return bool(result.get("ok"))
        except Exception as exc:
            log.debug("telegram send failed: %s", exc)
            return False

    async def get_updates(self, offset: int) -> list[dict[str, Any]]:  # pragma: no cover
        try:
            result = await asyncio.to_thread(self._call, "getUpdates", {"offset": offset, "timeout": 20})
            return list(result.get("result") or [])
        except Exception as exc:
            log.debug("telegram poll failed: %s", exc)
            return []


class _ShellSkillRuntime:
    def __init__(self, session: Any) -> None:
        self.session = session

    async def _act(self, command: str, args: dict[str, Any]) -> Any:
        return await self.session.request_shell(command, args, timeout=20)

    def click(self, target: Any) -> Any:
        needle = str(target).lower()
        for mark in capture_live_marks():
            if needle in mark.label.lower() or needle == mark.role:
                x, y, w, h = mark.rect
                return self._act("mouse_click", {"x": x + w / 2, "y": y + h / 2})
        raise RodyError(f"skill target {target!r} is not on screen")

    def type_text(self, text: str) -> Any:
        return self._act("type_text", {"text": text, "cps": 40})

    def key(self, keys: str) -> Any:
        return self._act("press_hotkey", {"keys": keys})

    def wait(self, ms: int) -> Any:
        return asyncio.sleep(min(30.0, max(0.05, ms / 1000)))

    def open(self, app: str) -> Any:
        return self._act("open_app", {"target": app})


class ToolHandlers(SessionView):
    _gift_day: str
    _shadow_browser: Any
    telegram: Any
    telegram_task: Any
    # ── scripts / live workspace ───────────────────────────────────────────
    async def _m_scripts_run(self, params: dict[str, Any]) -> dict[str, Any]:
        if not self._power_allows("sandbox"):
            raise RodyError("sandbox is disabled in this power state")
        import re as _re

        for url in _re.findall(r"https?://[^\s'\"`]+", str(params.get("code", ""))):
            verdict = self.egress.inspect(url)
            if not verdict.allowed:
                raise RodyError(f"egress blocked ({verdict.reason}): {verdict.host}")
        run_id_holder: list[str] = []

        def on_line(line: str) -> None:
            if run_id_holder:
                current = self.sandbox.runs.get(run_id_holder[0])
                if current is not None:
                    self.emit(bus.script(current.run_id, current.name, current.lang, "running", None, [line]))

        task = asyncio.create_task(
            self.sandbox.run(
                str(params.get("code", "")),
                lang=str(params.get("lang", "python")),
                name=str(params.get("name", "script")),
                on_line=on_line,
            )
        )
        # Give the sandbox a tick to create the run so the first lines carry an id.
        await asyncio.sleep(0.02)
        if self.sandbox.runs:
            run_id_holder[:] = [next(reversed(self.sandbox.runs))]
        run = await task
        self.emit(bus.script(run.run_id, run.name, run.lang, run.status, run.exit_code, run.lines[-20:]))
        self.history.record("script", run.name, body="\n".join(run.lines[-20:]), ref=run.run_id, status=run.status)
        return run.snapshot()

    async def _m_scripts_input(self, params: dict[str, Any]) -> dict[str, Any]:
        sent = self.sandbox.send_input(str(params.get("run_id", "")), str(params.get("text", "")))
        return {"sent": sent, "message": translate(self.ui_language(), "workspace.stdin")}

    async def _m_scripts_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"runs": self.sandbox.list_runs()}

    async def _m_scripts_kill(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"killed": self.sandbox.kill(str(params.get("run_id", "")))}

    async def _m_workspace_status(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {
            "runs": self.sandbox.list_runs(),
            "agent": self.fsm.run.snapshot() if self.fsm.run else None,
            "loop_running": self.device_busy(),
            "egress": self.egress.snapshot()[:20],
        }

    # ── schedules ──────────────────────────────────────────────────────────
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

    # ── MCP ────────────────────────────────────────────────────────────────
    def _mcp_specs(self) -> list[tuple[str, list[str]]]:
        raw = str(self.config.get("mcp_servers") or os.environ.get("RODY_MCP_SERVERS", "")).strip()
        if not raw:
            return []
        if raw.startswith("{"):
            try:
                data = json.loads(raw)
            except ValueError:
                return []
            return [(str(name), [str(part) for part in command]) for name, command in data.items()]
        specs: list[tuple[str, list[str]]] = []
        for chunk in raw.split(";"):
            name, _, command = chunk.partition("=")
            if name.strip() and command.strip():
                specs.append((name.strip(), command.strip().split()))
        return specs

    async def ensure_mcp(self) -> list[str]:
        started = []
        for name, command in self._mcp_specs():
            if name in self.mcp_servers:
                continue
            client = McpClient(command, redactor=self.redactor, name=name)
            try:
                await client.start()
            except Exception as exc:
                self.emit(bus.error(5601, f"MCP {name}: {exc}"))
                continue
            self.mcp_servers[name] = client
            started.append(name)
        return started

    async def list_tools(self) -> list[tuple[str, McpTool]]:
        await self.ensure_mcp()
        return [(name, tool) for name, client in self.mcp_servers.items() for tool in client.tools]

    async def call_tool(self, server: str, tool: str, arguments: dict[str, Any] | None = None) -> str:
        client = self.mcp_servers.get(server)
        if client is None:
            raise RodyError(f"MCP server {server!r} is not running")
        for value in (arguments or {}).values():
            if isinstance(value, str) and value.startswith(("http://", "https://")):
                verdict = self.egress.inspect(value)
                if not verdict.allowed:
                    raise RodyError(f"egress blocked ({verdict.reason}): {verdict.host}")
        return await client.call_tool(tool, arguments or {})

    async def _m_mcp_servers(self, _params: dict[str, Any]) -> dict[str, Any]:
        await self.ensure_mcp()
        return {
            "servers": [
                {"name": name, "tools": len(client.tools), "server": client.server_info}
                for name, client in self.mcp_servers.items()
            ],
            "configured": [name for name, _ in self._mcp_specs()],
            "filesystem": {"root": str(self.filesystem.root), "available": True},
        }

    async def _m_mcp_tools(self, params: dict[str, Any]) -> dict[str, Any]:
        tools = await self.list_tools()
        server = params.get("server")
        return {
            "tools": [
                {"server": name, "name": tool.name, "description": tool.description, "schema": tool.schema}
                for name, tool in tools
                if not server or name == server
            ]
        }

    async def _m_mcp_call(self, params: dict[str, Any]) -> dict[str, Any]:
        output = await self.call_tool(str(params.get("server", "")), str(params.get("tool", "")), dict(params.get("arguments") or {}))
        return {"output": output}

    async def _m_mcp_stop(self, _params: dict[str, Any]) -> dict[str, Any]:
        for client in self.mcp_servers.values():
            await client.close()
        self.mcp_servers.clear()
        return {"stopped": True}

    # ── skills ─────────────────────────────────────────────────────────────
    async def _m_skills_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        skills = []
        if self.skills_dir.exists():
            for manifest in sorted(self.skills_dir.glob("*/skill.json")):
                try:
                    skills.append(json.loads(manifest.read_text(encoding="utf-8")))
                except (OSError, ValueError):
                    continue
        return {"skills": skills}

    async def _m_skills_forge(self, params: dict[str, Any]) -> dict[str, Any]:
        steps = [
            RecordedStep(
                action=str(item.get("action", "wait")),
                args=dict(item.get("args") or {}),
                rationale=str(item.get("rationale", "")),
                target_name=str(item.get("target_name", "")),
            )
            for item in (params.get("steps") or [])
            if isinstance(item, dict)
        ]
        known = {mark.label for mark in capture_live_marks()} or None
        skill = forge(str(params.get("name", "")), str(params.get("goal", "")), steps, known_elements=known)
        target = save_skill(skill, self.skills_dir)
        self.emit(bus.skill(skill.slug, skill.name, skill.status, str(target), skill.step_count))
        return {"skill": skill.markdown, "slug": skill.slug, "status": skill.status, "path": str(target)}

    async def _m_skills_run(self, params: dict[str, Any]) -> dict[str, Any]:
        skill = load_skill(self.skills_dir, str(params.get("slug", "")))
        if skill is None:
            raise RodyError("unknown skill")
        results = []
        runtime = _ShellSkillRuntime(self)
        for item in dry_run(skill, runtime):  # type: ignore[arg-type]
            if asyncio.iscoroutine(item):
                results.append(await item)
            else:
                results.append(item)
        return {"slug": skill.slug, "results": results}

    async def _m_skills_export(self, params: dict[str, Any]) -> dict[str, Any]:
        skill = load_skill(self.skills_dir, str(params.get("slug", "")))
        if skill is None:
            raise RodyError("unknown skill")
        return {"markdown": export_skill_md(skill)}

    async def _m_skills_import(self, params: dict[str, Any]) -> dict[str, Any]:
        skill = import_skill_md(str(params.get("markdown", "")))
        target = save_skill(skill, self.skills_dir, status="imported")
        self.emit(bus.skill(skill.slug, skill.name, "imported", str(target), skill.step_count))
        return {"slug": skill.slug, "status": skill.status, "path": str(target)}

    # ── gifts & self-evolution ─────────────────────────────────────────────
    async def _m_gifts_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"gifts": self.night_shift.list_gifts() if self.night_shift else []}

    async def _m_gifts_build(self, params: dict[str, Any]) -> dict[str, Any]:
        if self.night_shift is None:
            raise RodyError("night shift is not configured")
        gift = self.night_shift.build_gift(self.night_shift.collect(), title=str(params.get("title", "Night-shift findings")))
        target = self.night_shift.save(gift)
        self.emit(bus.skill(gift.slug, gift.title, "saved", str(target), 0))
        return {"gift": gift.manifest(), "path": str(target)}

    async def _m_gifts_accept(self, params: dict[str, Any]) -> dict[str, Any]:
        if self.night_shift is None:
            raise RodyError("night shift is not configured")
        target = params.get("target") or (self.settings.data_dir / "gifts_accepted")
        applied = self.night_shift.accept(str(params.get("slug", "")), target)
        return {"applied": applied}

    async def _m_self_evolve_trigger(self, params: dict[str, Any]) -> dict[str, Any]:
        files = {str(key): str(value) for key, value in dict(params.get("files") or {}).items()}
        result = await self.self_evolution.propose(str(params.get("name", "proposal")), files)
        return result

    def night_shift_tick(self) -> dict[str, Any] | None:
        if not self.night_shift or not self.config.get("night_shift"):
            return None
        today = date.today().isoformat()
        if self._gift_day == today:
            return None
        self._gift_day = today
        context = self.night_shift.collect()
        if not context:
            return None
        gift = self.night_shift.build_gift(context)
        target = self.night_shift.save(gift)
        title = translate(self.ui_language(), "gift.ready", title=gift.title)
        self.emit(bus.proactive(gift.slug, title, gift.summary, "night_shift", 0.9))
        self.history.record("task", f"night shift gift {gift.slug}", body=gift.summary, ref=str(target), status="done")
        return gift.manifest()

    # ── egress & webhooks ──────────────────────────────────────────────────
    async def _m_egress_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"contacted": self.egress.snapshot(), "allowlist": self.egress.allowlist, "blocklist": self.egress.blocklist}

    async def _m_egress_check(self, params: dict[str, Any]) -> dict[str, Any]:
        return self.egress.inspect(str(params.get("url", "")), body=str(params.get("body", ""))).as_dict()

    def register_webhooks(self) -> None:
        if self.remote is None:
            return

        async def orchestrate(payload: dict[str, Any]) -> dict[str, Any]:
            goal = str(payload.get("goal") or payload.get("prompt") or "").strip()
            if not goal:
                raise RodyError("webhook orchestrate needs a goal")
            await self._m_agent_start({"goal": goal, "run": True, "force": True})
            return {"started": True, "goal": goal}

        async def research(payload: dict[str, Any]) -> dict[str, Any]:
            query = str(payload.get("query") or payload.get("goal") or "")
            results = await self.web_search.search(query, limit=8)
            self.history.record("task", f"webhook research: {query[:60]}", body=str(len(results)), status="done")
            return {"results": results}

        async def script(payload: dict[str, Any]) -> dict[str, Any]:
            run = await self.sandbox.run(str(payload.get("code", "")), lang=str(payload.get("lang", "python")), name=str(payload.get("name", "webhook")))
            return run.snapshot()

        for name, handler in {"orchestrate": orchestrate, "research": research, "script": script}.items():
            self.remote.register_webhook(name, handler)

    async def _m_webhooks_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        if self.remote is None:
            return {"webhooks": [], "running": False}
        base = f"http://{self.remote.port}"
        return {
            "running": bool(self.remote._server),
            "webhooks": [
                {"name": name, "url": f"{base}/api/webhook/{name}"} for name in sorted(self.remote.webhooks)
            ],
            "token": self.remote.webhook_token,
        }

    # ── Telegram ───────────────────────────────────────────────────────────
    async def start_telegram(self) -> dict[str, Any]:
        token = os.environ.get("RODY_TELEGRAM_TOKEN", "").strip()
        chats = {part.strip() for part in os.environ.get("RODY_TELEGRAM_CHATS", "").split(",") if part.strip()}
        if not self.config.get("telegram") or not token or not chats:
            return {"running": False, "reason": "disabled or unconfigured"}
        if self.telegram is not None and self.telegram.enabled:
            return {"running": True, "handled": self.telegram.handled}
        from .telegram_bridge import TelegramBridge

        handlers: dict[str, Any] = {}

        async def status_handler(_args: list[str]) -> str:
            snapshot = await self._m_status({})
            return f"power={snapshot['power']['state']} memory={snapshot['memory_count']} listening={snapshot['listening']['mode']}"

        async def scripts_handler(_args: list[str]) -> str:
            return "\n".join(f"{run['run_id']} {run['name']} {run['status']}" for run in self.sandbox.list_runs())

        async def kill_handler(args: list[str]) -> str:
            return "killed" if args and self.sandbox.kill(args[0]) else "not found"

        async def cron_handler(_args: list[str]) -> str:
            return "\n".join(f"{entry.id} {entry.name} → {entry.next_run_ms}" for entry in self.scheduler.list())

        async def logs_handler(_args: list[str]) -> str:
            return "\n".join(f"{row['ts']} {row['kind']}: {row['title']}" for row in self.history.recent(limit=10))

        async def hibernate_handler(_args: list[str]) -> str:
            self.power.enter("hibernate", by="bridge")
            self.emit(bus.power("hibernate", "bridge"))
            return "hibernating"

        async def approve_handler(_args: list[str]) -> str:
            self.confirm_event.set()
            return "approved"

        handlers.update(
            status=status_handler,
            scripts=scripts_handler,
            kill=kill_handler,
            cron=cron_handler,
            logs=logs_handler,
            hibernate=hibernate_handler,
            approve=approve_handler,
        )
        key = hashlib.sha256(token.encode()).digest()
        bridge = TelegramBridge(key=key, allowed_chats=chats, transport=_TelegramHttpTransport(token), handlers=handlers, enabled=True)
        self.telegram = bridge
        self.telegram_task = asyncio.create_task(self._telegram_poll(bridge))
        return {"running": True, "handled": 0}

    async def _telegram_poll(self, bridge: Any) -> None:
        offset = 0
        while True:
            try:
                offset = await bridge.poll(offset)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # pragma: no cover - network
                log.debug("telegram poll loop: %s", exc)
            await asyncio.sleep(3.0)

    async def _m_telegram_status(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {
            "enabled": bool(self.config.get("telegram")),
            "running": self.telegram is not None and self.telegram.enabled,
            "handled": self.telegram.handled if self.telegram else 0,
        }

    async def _m_telegram_set(self, params: dict[str, Any]) -> dict[str, Any]:
        self.config.update("telegram", bool(params.get("enabled", True)))
        if self.config.get("telegram"):
            return await self.start_telegram()
        if self.telegram_task is not None:
            self.telegram_task.cancel()
            self.telegram_task = None
        if self.telegram is not None:
            self.telegram.enable(False)
        return {"running": False}

    async def _m_memory_export(self, _params: dict[str, Any]) -> dict[str, Any]:
        path = self.settings.data_dir / "USER_TWIN.md"
        self.extractor.render_twin_markdown(path)
        return {"path": str(path)}


    # ── shadow browser (optional isolated Playwright profile) ─────────────
    async def _m_shadow_browser(self, params: dict[str, Any]) -> dict[str, Any]:
        from .agent.shadow_browser import ShadowBrowser, default_profiles_root

        profile = str(params.get("profile", "default"))
        browser = ShadowBrowser(profile)
        if not params.get("open"):
            return {"available": browser.available, "profile": str(browser.profile_dir), "root": str(default_profiles_root())}
        await browser.start()
        self._shadow_browser = browser
        page = await browser.page()
        url = str(params.get("url", "https://example.com"))
        signal = await browser.goto(page, url)
        return {"available": True, "profile": str(browser.profile_dir), "handoff": signal.as_event() if signal else None}

    async def _m_shadow_browser_close(self, _params: dict[str, Any]) -> dict[str, Any]:
        browser = getattr(self, "_shadow_browser", None)
        if browser is not None:
            await browser.close()
            self._shadow_browser = None
        return {"closed": True}
