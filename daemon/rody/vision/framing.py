"""Aspect-correct vision scaling and bounded video grounding."""

from __future__ import annotations

from dataclasses import dataclass

ASPECTS = {"16:9": 16 / 9, "16:10": 1.6, "4:3": 4 / 3}


def resize_for_vision(width: int, height: int, max_edge: int = 1568) -> tuple[int, int]:
    if width <= 0 or height <= 0:
        return (0, 0)
    long_edge = max(width, height)
    if long_edge <= max_edge:
        return (width, height)
    scale = max_edge / long_edge
    return (max(1, round(width * scale)), max(1, round(height * scale)))


def aspect_of(width: int, height: int) -> str:
    ratio = width / max(1, height)
    best = min(ASPECTS, key=lambda name: abs(ASPECTS[name] - ratio))
    return best if abs(ASPECTS[best] - ratio) < 0.06 else f"{width}:{height}"


def map_point(point: tuple[float, float], source: tuple[int, int], target: tuple[int, int]) -> tuple[float, float]:
    sx, sy = source
    tx, ty = target
    if not sx or not sy:
        return point
    return (round(point[0] * tx / sx, 2), round(point[1] * ty / sy, 2))


def letterbox(width: int, height: int, aspect: str) -> tuple[int, int, int, int]:
    ratio = ASPECTS.get(aspect)
    if ratio is None:
        return (0, 0, width, height)
    if width / height > ratio:
        canvas_w, canvas_h = width, round(width / ratio)
    else:
        canvas_w, canvas_h = round(height * ratio), height
    return ((canvas_w - width) // 2, (canvas_h - height) // 2, canvas_w, canvas_h)


@dataclass(frozen=True, slots=True)
class VideoWindow:
    now_s: float
    seconds: float = 30.0

    @property
    def start_s(self) -> float:
        return max(0.0, self.now_s - self.seconds)

    def contains(self, start: float, end: float) -> bool:
        return end >= self.start_s and start <= self.now_s

    def filter(self, segments: list[tuple[float, float, str]]) -> list[tuple[float, float, str]]:
        return [segment for segment in segments if self.contains(segment[0], segment[1])]

    def label(self) -> str:
        return f"[{self.start_s:.0f}s .. {self.now_s:.0f}s]"
