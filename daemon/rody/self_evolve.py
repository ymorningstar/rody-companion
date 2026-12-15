"""Opt-in night-shift gifts and gated self-evolution.

The night-shift explorer reads only allowlisted folders, skips secrets and
builds something surprising in `gifts/<date>/`; nothing touches live files
until the user accepts a gift. Self-evolution stages a change, runs the full
gate, and rolls back on any failure — a red build never becomes the companion.
"""

from __future__ import annotations

import html
import json
import shutil
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .errors import SkillError
from .redact import Redactor
from .vision.blindfold import SECRETS_FILE

_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "target", "dist", ".references", ".scratch"}
_SKIP_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".pdf", ".zip", ".exe", ".dll", ".mp3", ".mp4", ".woff", ".woff2", ".pyc"}
_SKIP_NAMES = {name.lower().lstrip(".") for name in SECRETS_FILE} | {"cookies", "login data", "master.key", "vault.json"}


def _is_secret(path: Path) -> bool:
    lowered = path.name.lower()
    return (
        lowered in _SKIP_NAMES
        or lowered.startswith(".env")
        or lowered.endswith((".pem", ".pfx", ".key"))
        or path.suffix.lower() in _SKIP_SUFFIXES
    )


@dataclass
class Gift:
    slug: str
    title: str
    summary: str
    files: dict[str, str] = field(default_factory=dict)
    accepted: bool = False
    day: str = field(default_factory=lambda: date.today().isoformat())

    def manifest(self) -> dict[str, object]:
        return {
            "slug": self.slug,
            "title": self.title,
            "summary": self.summary,
            "files": sorted(self.files),
            "accepted": self.accepted,
            "day": self.day,
        }


class NightShiftExplorer:
    def __init__(
        self,
        allowlist: list[Path | str],
        gifts_dir: Path | str,
        *,
        redactor: Redactor | None = None,
        max_files: int = 300,
        max_bytes: int = 300_000,
    ) -> None:
        self.allowlist = [Path(p).resolve() for p in allowlist]
        self.gifts_dir = Path(gifts_dir).resolve()
        self.redactor = redactor or Redactor()
        self.max_files = max_files
        self.max_bytes = max_bytes
        self.enabled = False

    def enable(self, on: bool = True) -> None:
        self.enabled = on

    def collect(self) -> list[dict[str, str]]:
        """Read allowlisted text files, skipping secrets and binary formats."""
        if not self.enabled:
            return []
        seen = 0
        total = 0
        out: list[dict[str, str]] = []
        for root in self.allowlist:
            if not root.exists():
                continue
            for path in sorted(root.rglob("*")):
                if seen >= self.max_files or total >= self.max_bytes:
                    return out
                if not path.is_file() or _is_secret(path):
                    continue
                if any(part in _SKIP_DIRS for part in path.parts):
                    continue
                try:
                    data = path.read_bytes()[: self.max_bytes]
                except OSError:
                    continue
                text = data.decode("utf-8", errors="replace")
                if self.redactor.is_secret_line(text[:2000]):
                    continue
                total += len(data)
                seen += 1
                out.append({"path": str(path), "text": text[:4000]})
        return out

    def build_gift(self, context: list[dict[str, str]], title: str = "Night-shift findings") -> Gift:
        slug = f"gift-{uuid.uuid4().hex[:6]}"
        files_by_suffix: dict[str, int] = {}
        for item in context:
            suffix = Path(item["path"]).suffix or "(none)"
            files_by_suffix[suffix] = files_by_suffix.get(suffix, 0) + 1
        rows = "".join(
            f"<tr><td>{html.escape(suffix)}</td><td>{count}</td></tr>" for suffix, count in sorted(files_by_suffix.items())
        )
        snippets = "".join(
            f"<li><code>{html.escape(Path(item['path']).name)}</code></li>" for item in context[:12]
        )
        dashboard = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{html.escape(title)}</title>
<style>body{{background:#05070d;color:#cfe9ff;font-family:Segoe UI,sans-serif;padding:32px}}
h1{{color:#38e1ff;letter-spacing:.08em}}table{{border-collapse:collapse}}td,th{{padding:6px 14px;border-bottom:1px solid #1b2a3a}}</style>
</head><body>
<h1>{html.escape(title)}</h1>
<p>Built overnight from {len(context)} files in allowlisted folders. Nothing was modified.</p>
<table><tr><th>File type</th><th>Count</th></tr>{rows}</table>
<h2>Recent files</h2><ul>{snippets}</ul>
</body></html>"""
        return Gift(
            slug=slug,
            title=title,
            summary=f"A dashboard of {len(context)} allowlisted files, grouped by type.",
            files={"index.html": dashboard, "manifest.json": json.dumps({"files": len(context)}, indent=1)},
        )

    def save(self, gift: Gift) -> Path:
        target = self.gifts_dir / gift.day / gift.slug
        target.mkdir(parents=True, exist_ok=True)
        for name, content in gift.files.items():
            (target / name).write_text(content, encoding="utf-8")
        (target / "GIFT.json").write_text(json.dumps(gift.manifest(), ensure_ascii=False, indent=1), encoding="utf-8")
        return target

    def list_gifts(self) -> list[dict[str, object]]:
        out = []  # type: ignore[var-annotated]
        if not self.gifts_dir.exists():
            return out
        for manifest in sorted(self.gifts_dir.rglob("GIFT.json")):
            try:
                out.append(json.loads(manifest.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        return out

    def accept(self, slug: str, target: Path | str, *, backup: bool = True) -> list[str]:
        """Copy a gift's files into a user-chosen folder, never silently."""
        source = next((p.parent for p in self.gifts_dir.rglob("GIFT.json") if p.parent.name == slug), None)
        if source is None:
            raise FileNotFoundError(slug)
        target = Path(target)
        target.mkdir(parents=True, exist_ok=True)
        applied = []
        for item in source.iterdir():
            if item.name == "GIFT.json" or not item.is_file():
                continue
            destination = target / item.name
            if destination.exists() and backup:
                shutil.copy2(destination, destination.with_suffix(destination.suffix + ".bak"))
            shutil.copy2(item, destination)
            applied.append(str(destination))
        manifest = source / "GIFT.json"
        data = json.loads(manifest.read_text(encoding="utf-8"))
        data["accepted"] = True
        manifest.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        return applied


GateRunner = Callable[[list[str]], Awaitable[tuple[bool, str]]]


class SelfEvolution:
    """Stage a plugin change, gate it, keep it only on green."""

    DEFAULT_GATES = (
        ["cargo", "test"],
        ["python", "-m", "pytest", "-q"],
        ["npx", "tsc", "--noEmit"],
    )

    def __init__(self, root: Path | str, gate_runner: GateRunner, gates: list[list[str]] | None = None) -> None:
        self.root = Path(root).resolve()
        self.gate_runner = gate_runner
        self.gates = gates or [list(g) for g in self.DEFAULT_GATES]
        self.proposals: dict[str, dict[str, object]] = {}

    async def propose(self, name: str, files: dict[str, str], *, branch_slug: str | None = None) -> dict[str, object]:
        slug = branch_slug or f"self-evo/{uuid.uuid4().hex[:6]}"
        if not files:
            raise SkillError("a self-evolution proposal needs at least one file")
        written: list[Path] = []
        try:
            for relative, content in files.items():
                target = (self.root / relative).resolve()
                if self.root not in target.parents:
                    raise SkillError(f"proposal escapes the repository: {relative}")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8")
                written.append(target)
            gate_results = []
            for command in self.gates:
                ok, output = await self.gate_runner(command)
                gate_results.append({"command": " ".join(command), "ok": ok, "output": output[-600:]})
                if not ok:
                    self._rollback(written)
                    result = {
                        "status": "rolled_back",
                        "branch": slug,
                        "name": name,
                        "gates": gate_results,
                    }
                    self.proposals[slug] = result  # type: ignore[assignment]
                    return result  # type: ignore[return-value]
            result = {"status": "applied", "branch": slug, "name": name, "gates": gate_results}
            self.proposals[slug] = result  # type: ignore[assignment]
            return result  # type: ignore[return-value]
        except Exception:
            self._rollback(written)
            raise

    @staticmethod
    def _rollback(written: list[Path]) -> None:
        for path in reversed(written):
            try:
                path.unlink()
            except OSError:
                continue

    def rollback(self, slug: str) -> bool:
        proposal = self.proposals.get(slug)
        if not proposal or proposal.get("status") != "applied":
            return False
        proposal["status"] = "rolled_back"
        return True
