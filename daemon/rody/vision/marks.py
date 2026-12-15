"""Set-of-Mark annotation.

The vision model never has to guess pixel coordinates: every interactive
control gets a number, the model returns the number, and the executor clicks
the real rectangle. Marks are deduplicated, capped and ordered the way a human
reads, so the legend is predictable.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)

INTERACTIVE_ROLES = frozenset(
    {
        "button",
        "link",
        "edit",
        "document",
        "checkbox",
        "radio",
        "combobox",
        "listitem",
        "tab",
        "menuitem",
        "slider",
        "spinner",
        "splitsbutton",
        "hyperlink",
    }
)

#: UIA control-type names as reported by uiautomation, normalised lower.
ROLE_ALIASES = {
    "textcontrol": "edit",
    "editcontrol": "edit",
    "buttoncontrol": "button",
    "hyperlinkcontrol": "link",
    "checkboxcontrol": "checkbox",
    "radiobuttoncontrol": "radio",
    "comboboxcontrol": "combobox",
    "listitemcontrol": "listitem",
    "tabitemcontrol": "tab",
    "menuitemcontrol": "menuitem",
}

READ_ROW_PX = 40


@dataclass(frozen=True, slots=True)
class UIElement:
    name: str
    role: str
    rect: tuple[float, float, float, float]  # x, y, w, h in physical px
    enabled: bool = True
    offscreen: bool = False
    control_id: str = ""

    def normalised_role(self) -> str:
        role = self.role.strip().lower()
        return ROLE_ALIASES.get(role, role)


@dataclass(frozen=True, slots=True)
class Mark:
    id: int
    rect: tuple[float, float, float, float]
    label: str
    role: str

    @property
    def center(self) -> tuple[float, float]:
        x, y, w, h = self.rect
        return (x + w / 2, y + h / 2)

    def as_payload(self) -> dict[str, object]:
        x, y, w, h = self.rect
        return {"id": self.id, "rect": {"x": x, "y": y, "w": w, "h": h}, "label": self.label, "role": self.role}


def _iou(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    x1, y1 = max(ax, bx), max(ay, by)
    x2, y2 = min(ax + aw, bx + bw), min(ay + ah, by + bh)
    if x2 <= x1 or y2 <= y1:
        return 0.0
    inter = (x2 - x1) * (y2 - y1)
    union = aw * ah + bw * bh - inter
    return inter / union if union > 0 else 0.0


def build_marks(
    elements: Iterable[UIElement],
    *,
    max_marks: int = 60,
    dedupe_iou: float = 0.6,
) -> list[Mark]:
    candidates: list[UIElement] = []
    for el in elements:
        if not el.enabled or el.offscreen:
            continue
        if el.normalised_role() not in INTERACTIVE_ROLES:
            continue
        if not el.rect[2] > 0 or not el.rect[3] > 0:
            continue
        candidates.append(el)

    # Dedupe: keep the labelled element over an unlabelled overlay of the same
    # control (UIA often reports a wrapper and an inner textless twin).
    kept: list[UIElement] = []
    for el in sorted(candidates, key=lambda e: (bool(e.name), e.rect[2] * e.rect[3]), reverse=True):
        if any(_iou(el.rect, other.rect) >= dedupe_iou for other in kept):
            continue
        kept.append(el)

    def reading_key(el: UIElement) -> tuple[float, float, float]:
        x, y, _w, _h = el.rect
        return (round(y / READ_ROW_PX), x, y)

    kept.sort(key=reading_key)
    kept = kept[:max_marks]
    return [
        Mark(id=index + 1, rect=el.rect, label=el.name.strip() or el.normalised_role(), role=el.normalised_role())
        for index, el in enumerate(kept)
    ]


def _uia_walker(max_depth: int = 7, max_nodes: int = 4000) -> Iterator[UIElement]:
    """Walk the Windows UIAutomation tree, yielding interactive controls.

    Imported lazily: `uiautomation` only exists on Windows and only when the
    vision extra is installed. Any COM failure ends the walk gracefully.
    """
    if sys.platform != "win32":
        return
    try:
        import uiautomation as auto  # type: ignore[import-not-found]
    except ImportError:
        return
    try:
        root = auto.GetRootControl()
    except Exception as exc:  # pragma: no cover - COM path
        log.debug("UIA root unavailable: %s", exc)
        return
    stack: list[tuple[Any, int]] = [(root, 0)]
    seen = 0
    while stack and seen < max_nodes:
        control, depth = stack.pop()
        seen += 1
        try:
            rect = control.BoundingRectangle
            elements = UIElement(
                name=str(getattr(control, "Name", "") or ""),
                role=str(getattr(control, "ControlTypeName", "") or ""),
                rect=(
                    float(getattr(rect, "left", 0)),
                    float(getattr(rect, "top", 0)),
                    float(max(0, getattr(rect, "right", 0) - getattr(rect, "left", 0))),
                    float(max(0, getattr(rect, "bottom", 0) - getattr(rect, "top", 0))),
                ),
                enabled=bool(getattr(control, "IsEnabled", True)),
                offscreen=bool(getattr(control, "IsOffscreen", False)),
                control_id=str(getattr(control, "AutomationId", "") or ""),
            )
        except Exception:  # pragma: no cover - a control can vanish mid-walk
            continue
        yield elements
        if depth >= max_depth:
            continue
        try:
            children = control.GetChildren()
        except Exception:  # pragma: no cover
            children = []
        stack.extend((child, depth + 1) for child in children)


def capture_live_marks(
    *,
    max_marks: int = 60,
    walker: Callable[[], Iterable[UIElement]] | None = None,
) -> list[Mark]:
    """Capture real live UIA elements as Set-of-Mark badges.

    Returns an empty list on non-Windows hosts, when `uiautomation` is absent,
    or when the COM walk fails — the agent loop then falls back to screenshot
    reasoning instead of inventing click targets. Tests inject a `walker`.
    """
    source = walker or _uia_walker
    try:
        elements = list(source())
    except Exception as exc:  # pragma: no cover - defensive
        log.debug("live UIA capture failed: %s", exc)
        return []
    return build_marks(elements, max_marks=max_marks)


def legend(marks: Sequence[Mark]) -> str:
    """Compact legend for the planner prompt."""
    lines = []
    for mark in marks:
        lines.append(f"{mark.id}. {mark.label} ({mark.role})")
    return "\n".join(lines)


def annotate_image(image, marks: Sequence[Mark], *, scale: float = 1.0, colour=(255, 92, 42)):
    """Draw numbered badges over the real screenshot. Returns a new image.

    Requires Pillow; the geometry is testable without drawing via `build_marks`.
    """
    from PIL import ImageDraw, ImageFont

    canvas = image.copy().convert("RGB")
    draw = ImageDraw.Draw(canvas)
    try:
        font = ImageFont.truetype("arialbd.ttf", 16)
    except OSError:
        font = ImageFont.load_default()  # type: ignore[assignment]
    for mark in marks:
        x, y, w, h = (v * scale for v in mark.rect)
        draw.rectangle([x, y, x + w, y + h], outline=colour, width=2)
        label = str(mark.id)
        bx, by = x + 2, y + 2
        draw.rectangle([bx, by, bx + 8 + 9 * len(label), by + 20], fill=colour)
        draw.text((bx + 4, by + 2), label, fill=(10, 14, 20), font=font)
    return canvas
