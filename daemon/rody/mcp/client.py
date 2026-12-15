"""Minimal MCP client over stdio JSON-RPC.

Handshake, tool discovery and calls are implemented against the 2024-11-05
protocol: `initialize` → `notifications/initialized` → `tools/list` →
`tools/call`. Output is redacted before it is returned, so a tool that prints a
token cannot leak it into a prompt or a log.
"""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass
from typing import Any

from ..errors import McpError
from ..redact import Redactor

PROTOCOL_VERSION = "2024-11-05"


@dataclass(frozen=True, slots=True)
class McpTool:
    name: str
    description: str = ""
    schema: dict[str, Any] | None = None


class McpClient:
    def __init__(
        self,
        command: list[str],
        *,
        cwd: str | None = None,
        env: dict[str, str] | None = None,
        timeout: float = 10.0,
        redactor: Redactor | None = None,
        name: str = "mcp",
    ) -> None:
        self.command = command
        self.cwd = cwd
        self.env = env
        self.timeout = timeout
        self.redactor = redactor or Redactor()
        self.name = name
        self.process: asyncio.subprocess.Process | None = None
        self.tools: list[McpTool] = []
        self.server_info: dict[str, Any] = {}
        self._next_id = 0

    async def __aenter__(self) -> McpClient:
        await self.start()
        return self

    async def __aexit__(self, *exc) -> None:
        await self.close()

    async def start(self) -> None:
        if self.process is not None:
            return
        try:
            self.process = await asyncio.create_subprocess_exec(
                *self.command,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=self.cwd,
                env={
                    **os.environ,
                    "PYTHONIOENCODING": "utf-8",
                    "PYTHONUTF8": "1",
                    **(self.env or {}),
                },
            )
        except (FileNotFoundError, OSError) as exc:
            raise McpError(f"could not start MCP server {self.command[0]!r}: {exc}") from exc
        result = await self._request(
            "initialize",
            {
                "protocolVersion": PROTOCOL_VERSION,
                "clientInfo": {"name": "rody", "version": "0.1.0"},
                "capabilities": {},
            },
        )
        self.server_info = result.get("serverInfo", {}) if isinstance(result, dict) else {}
        await self._notify("notifications/initialized", {})
        tools = await self._request("tools/list", {})
        raw_tools = tools.get("tools", []) if isinstance(tools, dict) else []
        self.tools = [
            McpTool(
                name=str(tool.get("name", "")),
                description=str(tool.get("description", "")),
                schema=tool.get("inputSchema"),
            )
            for tool in raw_tools
            if tool.get("name")
        ]

    async def _send(self, payload: dict[str, Any]) -> None:
        if self.process is None or self.process.stdin is None:
            raise McpError("MCP server is not running")
        data = (json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8")
        self.process.stdin.write(data)
        await self.process.stdin.drain()

    async def _notify(self, method: str, params: dict[str, Any]) -> None:
        await self._send({"jsonrpc": "2.0", "method": method, "params": params})

    async def _request(self, method: str, params: dict[str, Any]) -> Any:
        if self.process is None or self.process.stdout is None:
            raise McpError("MCP server is not running")
        self._next_id += 1
        request_id = self._next_id
        await self._send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        while True:
            try:
                line = await asyncio.wait_for(self.process.stdout.readline(), timeout=self.timeout)
            except TimeoutError as exc:
                raise McpError(f"{self.name}: timed out waiting for {method}") from exc
            if not line:
                raise McpError(f"{self.name}: server closed the stream during {method}")
            try:
                message = json.loads(line.decode("utf-8", errors="replace"))
            except ValueError:
                continue
            if message.get("id") != request_id:
                continue  # notification or unrelated response
            if "error" in message:
                error = message["error"]
                raise McpError(self.redactor.redact(f"{method} failed: {error}"))
            return message.get("result", {})

    async def call_tool(self, name: str, arguments: dict[str, Any] | None = None) -> str:
        result = await self._request("tools/call", {"name": name, "arguments": arguments or {}})
        content = result.get("content", []) if isinstance(result, dict) else []
        parts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
        text = "\n".join(parts)
        is_error = bool(result.get("isError")) if isinstance(result, dict) else False
        if is_error:
            raise McpError(self.redactor.redact(text or f"tool {name} failed"))
        return self.redactor.redact(text)

    async def close(self) -> None:
        if self.process is None:
            return
        try:
            self.process.terminate()
            await asyncio.wait_for(self.process.wait(), timeout=3.0)
        except (ProcessLookupError, TimeoutError):
            try:
                self.process.kill()
            except ProcessLookupError:
                pass
        self.process = None
