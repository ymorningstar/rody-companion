"""`rody doctor`: honest hardware and configuration diagnostics.

Every check reports ok/warn/fail, a one-line detail and an actionable fix.
`--json` is what the onboarding wizard consumes; the same object powers the
Command Center health panel.
"""

from __future__ import annotations

import ctypes
import importlib.util
import os
import platform
import shutil
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from .config import Settings
from .providers.catalog import PROVIDERS

OPTIONAL = (
    ("faster_whisper", "voice", "pip install 'rody-daemon[voice]'"),
    ("edge_tts", "voice", "pip install edge-tts"),
    ("sherpa_onnx", "voice", "pip install 'rody-daemon[tts-streaming]'"),
    ("torch", "tts-cloning", "pip install 'rody-daemon[tts-cloning]'"),
    ("onnxruntime", "voice", "pip install onnxruntime"),
    ("sounddevice", "voice", "pip install sounddevice"),
    ("openwakeword", "voice", "pip install openwakeword"),
    ("psutil", "core", "pip install psutil"),
    ("uiautomation", "vision", "pip install 'rody-daemon[vision]'"),
)


@dataclass(frozen=True, slots=True)
class Check:
    name: str
    status: str  # ok | warn | fail
    detail: str
    fix: str = ""


class Doctor:
    def __init__(self, settings: Settings | None = None, *, env: dict[str, str] | None = None, vault: Any = None) -> None:
        self.settings = settings
        self.env = env if env is not None else dict(os.environ)
        self.vault = vault

    # ── checks ─────────────────────────────────────────────────────────────
    def _python(self) -> Check:
        version = platform.python_version()
        if sys.version_info >= (3, 11):
            return Check("python", "ok", f"Python {version} on {platform.system()}")
        return Check("python", "fail", f"Python {version} is too old", "Install Python 3.11+ (3.14 recommended)")

    def _packages(self) -> list[Check]:
        checks = []
        for module, group, fix in OPTIONAL:
            try:
                present = importlib.util.find_spec(module) is not None
            except (ImportError, ValueError):
                present = False
            if present:
                checks.append(Check(f"pkg:{module}", "ok", f"{module} available"))
            else:
                checks.append(Check(f"pkg:{module}", "warn", f"{module} not installed ({group})", fix))
        return checks

    def _cuda(self) -> Check:
        try:
            import torch
        except ImportError:
            return Check("cuda", "warn", "torch is not installed; speech runs on CPU", "pip install 'rody-daemon[tts-cloning]'")
        if not torch.cuda.is_available():  # pragma: no cover - hardware
            return Check("cuda", "warn", "CUDA is not available to torch", "Install the CUDA build of torch or use cpu-gaming-lite")
        try:  # pragma: no cover
            free, total = torch.cuda.mem_get_info()
            name = torch.cuda.get_device_name(0)
            free_mb, total_mb = int(free / 1_048_576), int(total / 1_048_576)
            status = "ok" if free_mb >= 700 else "warn"
            return Check("cuda", status, f"{name}: {free_mb}/{total_mb} MB VRAM free")
        except Exception as exc:  # pragma: no cover
            return Check("cuda", "warn", f"CUDA probe failed: {exc}", "Restart the GPU driver")

    def _audio(self) -> Check:
        try:
            import sounddevice as sd
        except ImportError:
            return Check("audio", "warn", "sounddevice not installed", "pip install sounddevice")
        try:  # pragma: no cover - device path
            devices = sd.query_devices()
            inputs = [d for d in devices if d.get("max_input_channels", 0) > 0]
            outputs = [d for d in devices if d.get("max_output_channels", 0) > 0]
            if inputs and outputs:
                return Check("audio", "ok", f"{len(inputs)} input / {len(outputs)} output devices")
            return Check("audio", "fail", "no usable microphone or speaker", "Check Windows Sound settings")
        except Exception as exc:  # pragma: no cover
            return Check("audio", "warn", f"audio probe failed: {exc}", "Reinstall sounddevice")

    def _dpi(self) -> Check:
        if os.name != "nt":
            return Check("dpi", "ok", "non-Windows: DPI transforms skipped")
        try:  # pragma: no cover - Windows path
            user32 = ctypes.WinDLL("user32")
            dpi = user32.GetDpiForSystem()
            scale = round(dpi / 96 * 100)
            return Check("dpi", "ok", f"system DPI {dpi} ({scale}%)")
        except (AttributeError, OSError):
            return Check("dpi", "warn", "could not read the system DPI", "Use PerMonitorV2 awareness")

    def _providers(self) -> Check:
        configured = []
        for spec in PROVIDERS:
            if not spec.needs_key:
                continue
            value = self.env.get(spec.env)
            if not value and self.vault is not None:
                try:
                    value = self.vault.get(f"provider:{spec.id}")
                except Exception:
                    value = None
            if value:
                configured.append(spec.id)
        local = [spec.id for spec in PROVIDERS if spec.local]
        if configured:
            return Check("providers", "ok", f"{len(configured)} BYOK providers configured ({', '.join(sorted(configured)[:6])}…)")
        return Check(
            "providers",
            "warn",
            f"no BYOK keys configured; {len(PROVIDERS)} providers available, local: {', '.join(local)}",
            "run `rody providers` and add one key; Pollinations works without a key",
        )

    def _disk(self) -> Check:
        target = self.settings.data_dir if self.settings else Path.home()
        try:
            target.mkdir(parents=True, exist_ok=True)
            free = shutil.disk_usage(target).free / (1024 ** 3)
            status = "ok" if free >= 2 else "warn"
            return Check("disk", status, f"{free:.1f} GB free under {target}", "Free some space for models" if free < 2 else "")
        except OSError as exc:
            return Check("disk", "fail", f"data dir unusable: {exc}", "Choose another RODY_DATA_DIR")

    def _vram_profile(self) -> str:
        try:
            import torch
        except ImportError:
            return "cpu-gaming-lite"
        try:  # pragma: no cover
            if torch.cuda.is_available():
                free, total = torch.cuda.mem_get_info()
                total_mb = int(total / 1_048_576)
                if total_mb >= 11_000:
                    return "high-vram"
                if total_mb >= 4_000:
                    return "rtx-6gb-balanced"
        except Exception:
            pass
        return "cpu-gaming-lite"

    # ── entry ──────────────────────────────────────────────────────────────
    def run(self) -> dict[str, Any]:
        checks = [self._python(), *self._packages(), self._cuda(), self._audio(), self._dpi(), self._providers(), self._disk()]
        counts = {"ok": 0, "warn": 0, "fail": 0}
        for check in checks:
            counts[check.status] = counts.get(check.status, 0) + 1
        return {
            "version": "0.1.0",
            "platform": platform.platform(),
            "checks": [asdict(c) for c in checks],
            "summary": counts,
            "recommended_profile": self._vram_profile(),
            "ok": counts["fail"] == 0,
        }

    def text_report(self) -> str:
        report = self.run()
        lines = [f"Rody doctor — {report['platform']}", ""]
        icons = {"ok": "[ok]", "warn": "[!]", "fail": "[x]"}
        for check in report["checks"]:
            lines.append(f"{icons.get(check['status'], '[?]')} {check['name']}: {check['detail']}")
            if check["fix"] and check["status"] != "ok":
                lines.append(f"      fix: {check['fix']}")
        lines.append("")
        lines.append(f"recommended profile: {report['recommended_profile']}")
        summary = report["summary"]
        lines.append(f"{summary['ok']} ok, {summary['warn']} warnings, {summary['fail']} failures")
        return "\n".join(lines)
