"""The editable personality twin: USER_TWIN.json.

Plain JSON, human-readable, and the single source of truth for tone. Memories
feed it; the user can edit any field by hand and Rody adopts it immediately.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

LIST_KEYS = ("likes", "dislikes", "pet_peeves", "shared_milestones", "goals", "habits", "stack")
SCALAR_KEYS = ("name", "locale", "humor_dial", "communication_style", "tone", "timezone")

DEFAULTS: dict[str, Any] = {
    "name": "",
    "locale": "ar-EG",
    "humor_dial": 0.55,
    "communication_style": "warm, direct, bilingual Arabic/English",
    "tone": "witty but respectful; serious when the user is stressed",
    "timezone": "Africa/Cairo",
    "likes": [],
    "dislikes": [],
    "pet_peeves": [],
    "shared_milestones": [],
    "goals": [],
    "habits": [],
    "stack": [],
}

#: kinds produced by the extractor → the twin list they feed.
KIND_TO_LIST = {
    "like": "likes",
    "dislike": "dislikes",
    "pet_peeve": "pet_peeves",
    "goal": "goals",
    "milestone": "shared_milestones",
    "habit": "habits",
    "stack": "stack",
}


@dataclass
class Twin:
    path: Path | None = None
    data: dict[str, Any] = field(default_factory=lambda: json.loads(json.dumps(DEFAULTS)))

    def __post_init__(self) -> None:
        self.data = {**json.loads(json.dumps(DEFAULTS)), **self.data}
        if self.path:
            self.load()

    def load(self) -> Twin:
        assert self.path is not None
        if Path(self.path).exists():
            try:
                raw = json.loads(Path(self.path).read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self.data.update({k: v for k, v in raw.items() if k in DEFAULTS})
            except (OSError, ValueError):
                pass
        _validate(self.data)
        return self

    def save(self) -> None:
        if not self.path:
            return
        path = Path(self.path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, path)

    def update(self, key: str, value: Any) -> Any:
        if key not in DEFAULTS:
            raise KeyError(f"unknown twin field {key!r}")
        if key in LIST_KEYS:
            if isinstance(value, str):
                value = [value]
            if not isinstance(value, list):
                raise ValueError(f"{key} must be a list")
            merged = list(self.data.get(key, []))
            for item in value:
                text = str(item).strip()
                if text and text not in merged:
                    merged.append(text)
            value = merged
        elif key == "humor_dial":
            value = max(0.0, min(1.0, float(value)))
        self.data[key] = value
        self.save()
        return value

    def observe(self, kind: str, text: str) -> bool:
        target = KIND_TO_LIST.get(kind)
        if not target or not text.strip():
            return False
        before = len(self.data[target])
        self.update(target, [text.strip()])
        return len(self.data[target]) > before

    def forget(self, needle: str) -> int:
        needle = needle.strip().lower()
        if not needle:
            return 0
        removed = 0
        for key in LIST_KEYS:
            kept = [item for item in self.data.get(key, []) if needle not in item.lower()]
            removed += len(self.data.get(key, [])) - len(kept)
            self.data[key] = kept
        if removed:
            self.save()
        return removed

    def render_markdown(self) -> str:
        d = self.data
        lines = [
            "# USER_TWIN",
            "",
            f"- name: {d['name'] or '(not set)'}",
            f"- locale: {d['locale']}",
            f"- humor dial: {d['humor_dial']}",
            f"- style: {d['communication_style']}",
            f"- tone: {d['tone']}",
            "",
        ]
        for key in ("stack", "goals", "likes", "dislikes", "pet_peeves", "habits", "shared_milestones"):
            if d.get(key):
                lines.append(f"## {key}")
                lines.extend(f"- {item}" for item in d[key])
                lines.append("")
        return "\n".join(lines)


def _validate(data: dict[str, Any]) -> None:
    for key in LIST_KEYS:
        if not isinstance(data.get(key), list):
            data[key] = []
        else:
            data[key] = [str(x) for x in data[key] if str(x).strip()]
    try:
        data["humor_dial"] = max(0.0, min(1.0, float(data.get("humor_dial", 0.5))))
    except (TypeError, ValueError):
        data["humor_dial"] = 0.5
    for key in SCALAR_KEYS:
        if key == "humor_dial":
            continue
        data[key] = str(data.get(key, DEFAULTS[key]))
