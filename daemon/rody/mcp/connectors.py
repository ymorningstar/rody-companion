"""Account connectors: filesystem, calendar, web search, GitHub.

Every connector is root-scoped and passes its output through the redaction
firewall. The filesystem connector structurally refuses secrets files — not
just the blindfold, but the path resolver itself.
"""

from __future__ import annotations

import asyncio
import html as html_module
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from ..errors import EngineUnavailable, ToolNotAllowed
from ..redact import Redactor
from ..vision.blindfold import SECRETS_FILE

_SECRET_NAMES = {name.lower().lstrip(".") for name in SECRETS_FILE} | {
    "cookies", "login data", "local state", "master.key", "vault.json", "rody.db",
}


@dataclass(frozen=True, slots=True)
class CalendarEvent:
    summary: str
    start: str
    end: str = ""
    location: str = ""
    uid: str = ""


class FilesystemConnector:
    def __init__(self, root: Path | str, redactor: Redactor | None = None, max_bytes: int = 200_000) -> None:
        self.root = Path(root).resolve()
        self.redactor = redactor or Redactor()
        self.max_bytes = max_bytes

    def resolve(self, relative: str) -> Path:
        if not relative or relative.strip() in {".", ".."}:
            raise ToolNotAllowed("a path is required")
        candidate = Path(relative)
        if candidate.is_absolute() or ".." in candidate.parts:
            raise ToolNotAllowed(f"path escapes the connector root: {relative}")
        for part in candidate.parts:
            lowered = part.lower()
            if lowered in _SECRET_NAMES or lowered.endswith((".pem", ".pfx", ".key")) or lowered.startswith(".env"):
                raise ToolNotAllowed(f"secrets are never readable through connectors: {part}")
        resolved = (self.root / candidate).resolve()
        if resolved != self.root and self.root not in resolved.parents:
            raise ToolNotAllowed(f"path escapes the connector root: {relative}")
        return resolved

    def read_text(self, relative: str) -> str:
        path = self.resolve(relative)
        if not path.is_file():
            raise FileNotFoundError(relative)
        data = path.read_bytes()[: self.max_bytes]
        return self.redactor.redact(data.decode("utf-8", errors="replace"))

    def write_text(self, relative: str, content: str) -> Path:
        path = self.resolve(relative)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def list_dir(self, relative: str = ".") -> list[dict[str, Any]]:
        base = self.root if relative in {".", ""} else self.resolve(relative)
        if not base.is_dir():
            raise FileNotFoundError(relative)
        out = []
        for child in sorted(base.iterdir()):
            if child.name.lower() in _SECRET_NAMES:
                continue
            out.append({"name": child.name, "dir": child.is_dir(), "size": child.stat().st_size if child.is_file() else 0})
        return out


class CalendarConnector:
    """ICS parsing only — no network, no credentials."""

    def parse_ics(self, text: str) -> list[CalendarEvent]:
        # Unfold RFC 5545 continuation lines.
        unfolded = re.sub(r"\r?\n[ \t]", "", text or "")
        events = []
        for block in re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", unfolded, re.DOTALL):
            fields: dict[str, str] = {}
            for line in block.splitlines():
                if ":" not in line:
                    continue
                key, _, value = line.partition(":")
                fields[key.split(";")[0].upper()] = value.strip()
            if "SUMMARY" not in fields:
                continue
            events.append(
                CalendarEvent(
                    summary=fields.get("SUMMARY", ""),
                    start=self._parse_dt(fields.get("DTSTART", "")),
                    end=self._parse_dt(fields.get("DTEND", "")),
                    location=fields.get("LOCATION", ""),
                    uid=fields.get("UID", ""),
                )
            )
        return events

    @staticmethod
    def _parse_dt(value: str) -> str:
        value = value.strip()
        for fmt in ("%Y%m%dT%H%M%SZ", "%Y%m%dT%H%M%S", "%Y%m%d"):
            try:
                return datetime.strptime(value, fmt).isoformat()
            except ValueError:
                continue
        return value


class WebSearchConnector:
    """DuckDuckGo HTML results. Parsing is pure; the fetch is optional."""

    RESULT = re.compile(
        r'<a[^>]+class="[^"]*result__a[^"]*"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', re.DOTALL
    )
    SNIPPET = re.compile(r'class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</a>', re.DOTALL)
    TAG = re.compile(r"<[^>]+>")

    def __init__(self, guard: Any = None) -> None:
        self.guard = guard

    @classmethod
    def parse_results(cls, html: str, limit: int = 8) -> list[dict[str, str]]:
        titles = cls.RESULT.findall(html or "")
        snippets = cls.SNIPPET.findall(html or "")
        out = []
        for index, (url, raw_title) in enumerate(titles[:limit]):
            title = html_module.unescape(cls.TAG.sub("", raw_title)).strip()
            snippet = ""
            if index < len(snippets):
                snippet = html_module.unescape(cls.TAG.sub("", snippets[index])).strip()
            out.append({"title": title, "url": url, "snippet": snippet})
        return out

    async def search(self, query: str, limit: int = 8) -> list[dict[str, str]]:  # pragma: no cover - network
        import urllib.parse
        import urllib.request

        url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(query)
        if self.guard is not None:
            verdict = self.guard.inspect(url)
            if not verdict.allowed:
                raise ToolNotAllowed(f"egress blocked ({verdict.reason}): {verdict.host}")
        request = urllib.request.Request(url, headers={"User-Agent": "rody-daemon/0.1"})

        def fetch():
            with urllib.request.urlopen(request, timeout=15) as response:
                return response.read().decode("utf-8", errors="replace")

        html = await asyncio.to_thread(fetch)
        return self.parse_results(html, limit)


class GitHubConnector:
    def __init__(self, redactor: Redactor | None = None) -> None:
        self.redactor = redactor or Redactor()

    async def list_repos(self, limit: int = 10) -> list[dict[str, Any]]:
        try:
            process = await asyncio.create_subprocess_exec(
                "gh", "api", f"user/repos?per_page={limit}",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
        except (FileNotFoundError, OSError) as exc:
            raise EngineUnavailable("gh CLI is not installed") from exc
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=20)
        if process.returncode != 0:
            raise EngineUnavailable(self.redactor.redact(stderr.decode("utf-8", "replace")[:300]))
        import json

        data = json.loads(stdout.decode("utf-8", "replace"))
        return [
            {"name": item.get("name"), "private": item.get("private"), "url": item.get("html_url"),
             "description": item.get("description") or ""}
            for item in data
        ]
