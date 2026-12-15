"""Draw-to-ask regions.

The user circles or underlines something puzzling; the HUD normalises those
points, the shell crops exactly that region, and the vision prompt names the
crop explicitly so the model does not have to guess where to look.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..errors import RodyError

MIN_REGION = 0.004  # 0.4 % of the screen on either axis


def bbox_from_points(points: list[tuple[float, float]]) -> tuple[float, float, float, float]:
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    x0, x1 = max(0.0, min(xs)), min(1.0, max(xs))
    y0, y1 = max(0.0, min(ys)), min(1.0, max(ys))
    return (round(x0, 5), round(y0, 5), round(max(x1 - x0, MIN_REGION), 5), round(max(y1 - y0, MIN_REGION), 5))


@dataclass(frozen=True, slots=True)
class RegionRequest:
    question: str
    points: list[tuple[float, float]]
    bbox: tuple[float, float, float, float]

    @classmethod
    def parse(cls, params: dict) -> RegionRequest:
        raw_points = params.get("points") or []
        if not isinstance(raw_points, list) or len(raw_points) < 2:
            raise RodyError("draw-to-ask needs at least two points")
        points: list[tuple[float, float]] = []
        for item in raw_points[:400]:
            if not isinstance(item, dict):
                continue
            try:
                x = float(item.get("x", 0))
                y = float(item.get("y", 0))
            except (TypeError, ValueError):
                continue
            if 0.0 <= x <= 1.0 and 0.0 <= y <= 1.0:
                points.append((x, y))
        if len(points) < 2:
            raise RodyError("points must be normalised into 0..1 screen space")
        bbox = params.get("bbox")
        if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
            box = tuple(float(v) for v in bbox)  # type: ignore[assignment]
        else:
            box = bbox_from_points(points)
        return cls(
            question=str(params.get("question") or "إيه ده؟").strip()[:300],
            points=points,
            bbox=(box[0], box[1], box[2], box[3]),
        )

    def prompt(self) -> str:
        x, y, w, h = self.bbox
        return (
            f"المستخدم حاطط دائرة على منطقة معينة في الشاشة (x={x:.3f}, y={y:.3f}, w={w:.3f}, h={h:.3f} من مساحة الشاشة).\n"
            f"سؤاله: «{self.question}»\n"
            "جاوب بالعربي المصري في جملتين. اشرح اللي جوه التحديد بالظبط، ولو ده عنصر تفاعلي قول إيه وظيفته."
        )

    def snapshot(self) -> dict[str, object]:
        return {"question": self.question, "bbox": list(self.bbox), "points": len(self.points), "needs_shell_capture": True}
