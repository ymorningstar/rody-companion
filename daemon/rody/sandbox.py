"""Isolated background script runner.

Rody may author and execute Python, PowerShell and Node scripts, but only
inside a per-run directory under the sandbox workspace, with a stripped
environment, an output cap and a hard timeout. Nothing here runs with a shell,
so `&&`, pipes and redirection in the code are just bytes in a file.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re
import sys
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .errors import SandboxError
from .history import History

LANG_EXT = {"python": "main.py", "powershell": "main.ps1", "node": "main.js"}
_SAFE_NAME = re.compile(r"[^A-Za-z0-9_.-]+")


@dataclass
class ScriptRun:
    run_id: str
    name: str
    lang: str
    status: str = "queued"
    exit_code: int | None = None
    lines: list[str] = field(default_factory=list)
    path: str = ""
    started_ms: int = 0
    finished_ms: int = 0
    truncated: bool = False

    def snapshot(self) -> dict[str, object]:
        return {
            "run_id": self.run_id,
            "name": self.name,
            "lang": self.lang,
            "status": self.status,
            "exit_code": self.exit_code,
            "lines": list(self.lines),
            "path": self.path,
            "started_ms": self.started_ms,
            "finished_ms": self.finished_ms,
            "truncated": self.truncated,
        }


class Sandbox:
    def __init__(
        self,
        workspace: Path | str,
        *,
        timeout_s: int = 120,
        max_output_bytes: int = 64_000,
        history: History | None = None,
        interpreters: dict[str, str] | None = None,
    ) -> None:
        self.workspace = Path(workspace).resolve()
        self.workspace.mkdir(parents=True, exist_ok=True)
        self.timeout_s = timeout_s
        self.max_output_bytes = max_output_bytes
        self.history = history
        self.interpreters = interpreters or {
            "python": sys.executable,
            "node": "node",
            "powershell": "powershell",
        }
        self._procs: dict[str, asyncio.subprocess.Process] = {}
        self.runs: dict[str, ScriptRun] = {}

    # ── lint ───────────────────────────────────────────────────────────────
    def lint(self, code: str, lang: str = "python") -> tuple[bool, str]:
        """Synchronous lint. Python is compiled in-process; other languages
        report clean here and are parsed by `lint_async` before execution."""
        if lang == "python":
            try:
                compile(code, "<rody-sandbox>", "exec")
                return True, ""
            except SyntaxError as exc:
                return False, f"{exc.msg} (line {exc.lineno})"
        if lang not in LANG_EXT:
            return False, f"unsupported language {lang!r}"
        return True, ""

    async def lint_async(self, code: str, lang: str = "python") -> tuple[bool, str]:
        ok, error = self.lint(code, lang)
        if not ok or lang == "python":
            return ok, error
        interpreter = self.interpreters.get(lang)
        if not interpreter:
            return True, ""
        try:
            if lang == "node":
                return await self._lint_subprocess([interpreter, "--check", "-"], code)
            return await self._lint_powershell(code, interpreter)
        except (FileNotFoundError, OSError):
            return True, ""

    async def _lint_subprocess(self, cmd: list[str], code: str) -> tuple[bool, str]:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )
        out, _ = await asyncio.wait_for(proc.communicate(code.encode("utf-8")), timeout=20)
        text = out.decode("utf-8", "replace").strip()
        return proc.returncode == 0, text[:400]

    async def _lint_powershell(self, code: str, interpreter: str) -> tuple[bool, str]:
        script = (
            "$src=[Console]::In.ReadToEnd(); $e=$null; "
            "[void][System.Management.Automation.Language.Parser]::ParseInput($src,[ref]$null,[ref]$e); "
            "if($e.Count){$e | Out-String; exit 1}"
        )
        return await self._lint_subprocess([interpreter, "-NoProfile", "-NonInteractive", "-Command", script], code)

    # ── run ────────────────────────────────────────────────────────────────
    def _clean_env(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        keep = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE", "LANG", "LC_ALL", "PYTHONIOENCODING"}
        env = {k: v for k, v in os.environ.items() if k.upper() in keep}
        env["PYTHONIOENCODING"] = "utf-8"
        env["RODY_SANDBOX"] = "1"
        # Secrets from Rody's own environment never cross into a script.
        for key in list(env):
            if key.startswith("RODY_") and key != "RODY_SANDBOX":
                env.pop(key, None)
        if extra:
            env.update({str(k): str(v) for k, v in extra.items() if not str(k).startswith("RODY_")})
        return env

    def _prepare(self, code: str, lang: str, name: str) -> tuple[ScriptRun, Path]:
        if lang not in LANG_EXT:
            raise SandboxError(f"unsupported language {lang!r}")
        safe = re.sub(r"-{2,}", "-", _SAFE_NAME.sub("-", name or "script")).strip("-.")[:40] or "script"
        run_id = f"s-{uuid.uuid4().hex[:8]}"
        run_dir = (self.workspace / "runs" / run_id).resolve()
        if self.workspace not in run_dir.parents:
            raise SandboxError("run directory escaped the workspace")
        run_dir.mkdir(parents=True, exist_ok=True)
        path = run_dir / LANG_EXT[lang]
        path.write_text(code, encoding="utf-8")
        run = ScriptRun(run_id=run_id, name=safe, lang=lang, path=str(path), status="queued")
        self.runs[run_id] = run
        return run, path

    async def run(
        self,
        code: str,
        *,
        lang: str = "python",
        name: str = "script",
        env: dict[str, str] | None = None,
        skip_lint: bool = False,
        on_line: Callable[[str], None] | None = None,
    ) -> ScriptRun:
        if not skip_lint:
            ok, error = await self.lint_async(code, lang)
            if not ok:
                run, _ = self._prepare(code, lang, name)
                run.status = "failed"
                run.lines = [f"lint error: {error}"]
                return run
        run, path = self._prepare(code, lang, name)
        interpreter = self.interpreters.get(lang)
        if not interpreter:
            run.status = "failed"
            run.lines = [f"no interpreter for {lang}"]
            return run
        try:
            process = await asyncio.create_subprocess_exec(
                interpreter, str(path),
                cwd=str(path.parent),
                env=self._clean_env(env),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
        except (FileNotFoundError, OSError) as exc:
            run.status = "failed"
            run.lines = [f"could not start {lang}: {exc}"]
            return run
        run.status = "running"
        run.started_ms = int(time.time() * 1000)
        self._procs[run.run_id] = process
        total = 0
        truncated = False

        async def reader() -> None:
            nonlocal total, truncated
            assert process.stdout is not None
            while True:
                line = await process.stdout.readline()
                if not line:
                    return
                total += len(line)
                if total > self.max_output_bytes:
                    truncated = True
                    continue
                text = line.decode("utf-8", "replace").rstrip("\r\n")
                if len(run.lines) < 400:
                    run.lines.append(text)
                if on_line is not None:
                    with contextlib.suppress(Exception):  # HUD callback is best-effort
                        on_line(text)

        reader_task = asyncio.create_task(reader())
        try:
            await asyncio.wait_for(process.wait(), timeout=self.timeout_s)
            await asyncio.wait_for(reader_task, timeout=2.0)
            run.exit_code = process.returncode
            run.status = "done" if process.returncode == 0 else "failed"
        except TimeoutError:
            process.kill()
            with contextlib.suppress(ProcessLookupError):
                await process.wait()
            reader_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, TimeoutError):
                await reader_task
            run.status = "timeout"
            run.exit_code = None
            run.lines.append("timed out")
        finally:
            self._procs.pop(run.run_id, None)
            run.finished_ms = int(time.time() * 1000)
        run.truncated = truncated
        if self.history is not None:
            self.history.record(
                "script", run.name, body="\n".join(run.lines[-40:]),
                ref=run.run_id, status=run.status, meta={"lang": run.lang, "exit_code": run.exit_code},
            )
        return run

    def send_input(self, run_id: str, text: str) -> bool:
        """Write one line to a running script's stdin (Live Agent Workspace)."""
        process = self._procs.get(run_id)
        if process is None or process.stdin is None:
            return False
        try:
            process.stdin.write((text.rstrip("\n") + "\n").encode("utf-8"))
            return True
        except (BrokenPipeError, RuntimeError):
            return False

    def kill(self, run_id: str) -> bool:
        process = self._procs.get(run_id)
        if process is None:
            return False
        try:
            process.kill()
        except ProcessLookupError:
            return False
        run = self.runs.get(run_id)
        if run is not None:
            run.status = "killed"
        return True

    def list_runs(self, limit: int = 20) -> list[dict[str, object]]:
        return [run.snapshot() for run in list(self.runs.values())[-limit:]]
