"""RTX 4050 (6 GB) resource governor.

Three explicit profiles; a live sampler feeds VRAM/RAM into the HUD; and every
decision that could run out of memory has a CPU fallback instead of a crash.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

PROFILES: dict[str, dict[str, Any]] = {
    "rtx-6gb-balanced": {
        "stt_model": "small",
        "compute": "int8",
        "tts_tier": "streaming",
        "lazy_tts": True,
        "gpu_idle_unload_s": 60,
        "description": "small INT8 Whisper, lazy TTS, unload the GPU after 60 s idle",
    },
    "cpu-gaming-lite": {
        "stt_model": "base",
        "compute": "int8",
        "tts_tier": "streaming",
        "lazy_tts": True,
        "gpu_idle_unload_s": 0,
        "description": "CPU-only sherpa-onnx and the smallest Whisper; GPU stays free for games",
    },
    "high-vram": {
        "stt_model": "large-v3-turbo",
        "compute": "float16",
        "tts_tier": "cloning",
        "lazy_tts": False,
        "gpu_idle_unload_s": 0,
        "description": "large-v3-turbo and the cloning voice kept warm",
    },
}

GPU_MIN_HEADROOM_MB = 700
RAM_MIN_HEADROOM_MB = 900


@dataclass(frozen=True, slots=True)
class VramSample:
    gpu_total_mb: int = 0
    gpu_used_mb: int = 0
    ram_total_mb: int = 0
    ram_used_mb: int = 0

    @property
    def gpu_free_mb(self) -> int:
        return max(0, self.gpu_total_mb - self.gpu_used_mb)

    @property
    def ram_free_mb(self) -> int:
        return max(0, self.ram_total_mb - self.ram_used_mb)


class VramGovernor:
    def __init__(self, profile: str = "rtx-6gb-balanced") -> None:
        self.profile = profile if profile in PROFILES else "rtx-6gb-balanced"
        self.last_sample: VramSample | None = None
        self.fallbacks = 0

    @staticmethod
    def choose_profile(*, has_cuda: bool, vram_mb: int, ram_mb: int) -> str:
        if has_cuda and vram_mb >= 11_000:
            return "high-vram"
        if has_cuda and vram_mb >= 4_000:
            return "rtx-6gb-balanced"
        return "cpu-gaming-lite"

    @property
    def config(self) -> dict[str, Any]:
        return PROFILES[self.profile]

    def stt_model(self) -> str:
        return str(self.config["stt_model"])

    def tts_priority(self) -> str:
        return str(self.config["tts_tier"])

    def gpu_idle_unload_s(self) -> int:
        return int(self.config["gpu_idle_unload_s"])

    def observe(self, sample: VramSample) -> dict[str, Any]:
        """Feed a sample; returns an action the engine should take."""
        self.last_sample = sample
        action: dict[str, Any] = {"action": "none", "profile": self.profile}
        if self.profile == "cpu-gaming-lite":
            return {**action, "reason": "cpu profile"}
        if sample.gpu_total_mb and sample.gpu_free_mb < GPU_MIN_HEADROOM_MB:
            action = {"action": "switch_cpu", "reason": f"only {sample.gpu_free_mb} MB VRAM free"}
        elif sample.ram_total_mb and sample.ram_free_mb < RAM_MIN_HEADROOM_MB:
            action = {"action": "unload_models", "reason": f"only {sample.ram_free_mb} MB RAM free"}
        return action

    def on_cuda_oom(self) -> dict[str, Any]:
        """Called when torch raises CUDA out of memory."""
        self.fallbacks += 1
        self.profile = "cpu-gaming-lite"
        return {
            "action": "switch_cpu",
            "profile": self.profile,
            "reason": "CUDA out of memory",
            "tts_tier": "streaming",
            "fallbacks": self.fallbacks,
        }

    def telemetry(self) -> dict[str, Any]:
        sample = self.last_sample or VramSample()
        return {
            "profile": self.profile,
            "gpu_used_mb": sample.gpu_used_mb,
            "gpu_total_mb": sample.gpu_total_mb,
            "ram_used_mb": sample.ram_used_mb,
            "ram_total_mb": sample.ram_total_mb,
            "fallbacks": self.fallbacks,
        }


class TorchSampler:
    """Real CUDA/RAM sampler; returns an empty sample when torch is absent."""

    def sample(self) -> VramSample:  # pragma: no cover - hardware path
        try:
            import psutil
            import torch
        except ImportError:
            return VramSample()
        ram = psutil.virtual_memory()
        if torch.cuda.is_available():
            free, total = torch.cuda.mem_get_info()
            return VramSample(
                gpu_total_mb=int(total / 1_048_576),
                gpu_used_mb=int((total - free) / 1_048_576),
                ram_total_mb=int(ram.total / 1_048_576),
                ram_used_mb=int(ram.used / 1_048_576),
            )
        return VramSample(ram_total_mb=int(ram.total / 1_048_576), ram_used_mb=int(ram.used / 1_048_576))
