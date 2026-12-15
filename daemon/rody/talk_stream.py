"""Speech-synced inline drawing tags.

Models may stream ``[POINT:el=12:مربع البحث]`` or ``[ARROW:10,20,300,180:بص هنا]``
between words. This parser never splits a tag across tokens, strips tags before
TTS sees them, resolves ``el=<id>`` to a real UIA rectangle, and returns ready
to emit whiteboard annotations at the sentence the tag belongs to.
"""

from __future__ import annotations

import contextlib
import re
from collections.abc import Callable
from dataclasses import dataclass

TAG_RE = re.compile(r"\[(POINT|CIRCLE|ARROW|HIGHLIGHT|DRAG|STEP):([^\]]+)\]")
OPEN_BRACKET = re.compile(r"\[[^\]]*$")

COLOR = {
    "POINT": "#38e1ff",
    "CIRCLE": "#ffb45c",
    "ARROW": "#38e1ff",
    "HIGHLIGHT": "#7ef2a8",
    "DRAG": "#c084fc",
    "STEP": "#38e1ff",
}


@dataclass(frozen=True, slots=True)
class StreamEvent:
    kind: str  # speech | annotation
    text: str = ""
    annotation: dict | None = None


def _rect_center(rect: dict) -> tuple[float, float]:
    return (float(rect.get("x", 0)) + float(rect.get("w", 0)) / 2, float(rect.get("y", 0)) + float(rect.get("h", 0)) / 2)


def arc_points(a: tuple[float, float], b: tuple[float, float], steps: int = 12, bow: float = 0.22) -> list[dict]:
    """Quadratic arc between two points, bowed sideways like a hand-drawn drag."""
    (x1, y1), (x2, y2) = a, b
    mx, my = (x1 + x2) / 2, (y1 + y2) / 2
    dx, dy = x2 - x1, y2 - y1
    cx, cy = mx - dy * bow, my + dx * bow
    points = []
    for index in range(steps + 1):
        t = index / steps
        x = (1 - t) ** 2 * x1 + 2 * (1 - t) * t * cx + t**2 * x2
        y = (1 - t) ** 2 * y1 + 2 * (1 - t) * t * cy + t**2 * y2
        points.append({"x": round(x, 2), "y": round(y, 2)})
    return points


class TalkStreamer:
    def __init__(self, resolve_element: Callable[[str], dict | None] | None = None) -> None:
        self.buffer = ""
        self.resolve_element = resolve_element or (lambda _id: None)

    def _annotation_for(self, kind: str, payload: str) -> dict | None:
        parts = payload.split(":")
        head = parts[0]
        label = ":".join(parts[1:]).strip()
        color = COLOR.get(kind, "#38e1ff")

        if kind in {"POINT", "CIRCLE", "HIGHLIGHT", "STEP"}:
            element_id = head.split("=", 1)[-1]
            rect = self.resolve_element(element_id)
            if rect is None:
                return None
            cx, cy = _rect_center(rect)
            r = max(rect.get("w", 0), rect.get("h", 0)) / 2 + 8
            annotations = {
                "shape": "circle" if kind in {"POINT", "CIRCLE"} else "box",
                "color": color,
                "center": {"x": cx, "y": cy},
                "r": r,
                "rect": rect if kind == "HIGHLIGHT" else None,
                "animate_draw_ms": 420,
            }
            if kind == "STEP":
                for part in parts:
                    if part.startswith("n="):
                        with contextlib.suppress(ValueError):
                            int(part.split("=", 1)[1])
                annotations = {"shape": "circle", "color": color, "center": {"x": cx, "y": cy}, "r": r, "animate_draw_ms": 420}
            if kind == "STEP":
                step_num = None
                for part in parts:
                    if part.startswith("n="):
                        try:
                            step_num = int(part.split("=", 1)[1])
                        except ValueError:
                            step_num = None
                if step_num is not None:
                    annotations["step_num"] = step_num
            return {
                "annotation": {k: v for k, v in annotations.items() if v is not None},
                "callout": {"shape": "callout", "pos": {"x": rect.get("x", 0), "y": max(0.0, rect.get("y", 0) - 46)}, "text": label, "color": color}
                if label
                else None,
            }

        if kind == "ARROW":
            try:
                x1, y1, x2, y2 = (float(v) for v in head.split(",")[:4])
            except (TypeError, ValueError):
                return None
            return {
                "annotation": {"shape": "arrow", "from": {"x": x1, "y": y1}, "to": {"x": x2, "y": y2}, "color": color, "animate_draw_ms": 380},
                "callout": {"shape": "callout", "pos": {"x": x2, "y": max(0.0, y2 - 42)}, "text": label, "color": color}
                if label
                else None,
            }

        if kind == "DRAG":
            source, _, target = head.partition(">")
            rect_a = self.resolve_element(source.split("=", 1)[-1])
            rect_b = self.resolve_element(target.split("=", 1)[-1])
            if rect_a is None or rect_b is None:
                return None
            points = arc_points(_rect_center(rect_a), _rect_center(rect_b))
            return {
                "annotation": {"shape": "freehand", "points": points, "color": color, "animate_draw_ms": 700},
                "callout": {"shape": "callout", "pos": {"x": points[-1]["x"], "y": max(0.0, points[-1]["y"] - 42)}, "text": label, "color": color}
                if label
                else None,
            }
        return None

    def feed(self, token: str) -> list[StreamEvent]:
        self.buffer += token
        events: list[StreamEvent] = []
        while True:
            start = self.buffer.find("[")
            if start == -1:
                if self.buffer:
                    events.append(StreamEvent("speech", self.buffer))
                    self.buffer = ""
                break
            if start > 0:
                events.append(StreamEvent("speech", self.buffer[:start]))
                self.buffer = self.buffer[start:]
            end = self.buffer.find("]")
            if end == -1:
                break  # incomplete tag: wait for more tokens
            candidate = self.buffer[: end + 1]
            self.buffer = self.buffer[end + 1 :]
            match = TAG_RE.match(candidate)
            if not match:
                continue  # unknown bracket text is never spoken aloud
            built = self._annotation_for(match.group(1), match.group(2))
            if built is None:
                continue
            if built.get("annotation"):
                events.append(StreamEvent("annotation", annotation=built["annotation"]))
            if built.get("callout"):
                callout = dict(built["callout"])
                if match.group(1) == "STEP":
                    for part in match.group(2).split(":"):
                        if part.startswith("n="):
                            with contextlib.suppress(ValueError):
                                callout["step_num"] = int(part.split("=", 1)[1])
                events.append(StreamEvent("annotation", annotation=callout))
        return events

    def flush(self) -> list[StreamEvent]:
        events: list[StreamEvent] = []
        if self.buffer.strip() and not self.buffer.startswith("["):
            events.append(StreamEvent("speech", self.buffer))
        self.buffer = ""
        return events


def strip_tags(text: str) -> str:
    cleaned = TAG_RE.sub("", text)
    return re.sub(r"\s{2,}", " ", cleaned).strip()


def tour_from_annotations(annotations: list[dict]) -> list[dict]:
    """Build a narrated tour when the model sent shapes without a plan."""
    tour = []
    for index, annotation in enumerate(annotations, 1):
        label = annotation.get("text") or annotation.get("label") or ""
        tour.append({"step": index, "shape": annotation.get("shape"), "label": label})
    return tour
