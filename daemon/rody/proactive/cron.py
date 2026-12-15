"""Natural-language schedules with cron semantics.

"كل يوم الساعة 9 الصبح" and "every monday at 10 pm" become structured specs;
`next_run` turns a spec into the next datetime. Schedules persist to JSON and
keep firing during hibernate.
"""

from __future__ import annotations

import json
import os
import re
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path

from ..voice.wake import normalize_speech

WEEKDAYS_AR = {
    "الاتنين": 0, "الاثنين": 0, "الإتنين": 0,
    "الثلاثاء": 1, "التلات": 1,
    "الاربع": 2, "الأربع": 2, "الاربعاء": 2,
    "الخميس": 3,
    "الجمعه": 4, "الجمعة": 4,
    "السبت": 5,
    "الاحد": 6, "الأحد": 6,
}
WEEKDAYS_EN = {
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6
}

_INTERVAL = re.compile(
    r"(?:كل|every)\s+(\d+)\s*(دقيقة|دقيقه|دقايق|minute|minutes|min|ساعة|ساعه|ساعات|hour|hours|h)\b"
)
_CLOCK = re.compile(r"(?:الساعة|الساعه|at|@)?\s*(\d{1,2})(?::(\d{2}))?\s*(الصبح|صباحا|مساء|مساءً|بالليل|بليل|العصر|am|pm)?")
_DAILY = re.compile(r"(?:كل يوم|every day|daily|يوميا)")
_WEEKLY = re.compile(r"(?:كل|every)\s+(?:يوم\s+)?([\w؀-ۿ]+)")

PERSIAN = str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789")

_DELAY = re.compile(r"(?:بعد|after|in)\s+(\d+)\s*(دقيقة|دقيقه|دقايق|دقائق|minute|minutes|min|ساعة|ساعه|ساعات|hour|hours|h)\b")
_ONCE = re.compile(r"(?:النهارده|اليوم|today|once|مره واحده|مرة واحدة|مره بس)")
_WORD_DELAYS = {"نص ساعه": 30, "نصف ساعه": 30, "ربع ساعه": 15, "ساعه": 60, "ساعتين": 120, "ساعتین": 120, "دقيقتين": 2}


@dataclass(frozen=True, slots=True)
class CronSpec:
    kind: str  # interval | daily | weekly | once
    minutes: int = 0
    hour: int = 9
    minute: int = 0
    weekday: int = 0
    at_ms: int = 0  # absolute timestamp for one-shot tasks

    def describe(self) -> str:
        if self.kind == "once":
            if self.at_ms:
                return "once at " + datetime.fromtimestamp(self.at_ms / 1000).strftime("%Y-%m-%d %H:%M")
            return "once"
        if self.kind == "interval":
            if self.minutes % 60 == 0:
                return f"every {self.minutes // 60} hour(s)"
            return f"every {self.minutes} minute(s)"
        clock = f"{self.hour:02d}:{self.minute:02d}"
        if self.kind == "weekly":
            names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
            return f"every {names[self.weekday]} at {clock}"
        return f"every day at {clock}"


def _parse_clock(text: str) -> tuple[int, int] | None:
    match = _CLOCK.search(text)
    if not match:
        return None
    hour = int(match.group(1))
    minute = int(match.group(2) or 0)
    meridiem = (match.group(3) or "").strip()
    if meridiem in {"pm", "مساء", "مساءً", "بالليل", "بليل", "العصر"} and hour < 12:
        hour += 12
    elif meridiem in {"am", "الصبح", "صباحا"} and hour == 12:
        hour = 0
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour, minute


def parse_schedule(text: str, now: datetime | None = None) -> CronSpec | None:
    if not text:
        return None
    now = now or datetime.now()
    spoken = normalize_speech(text.translate(PERSIAN))

    # One-shot relative: "بعد 20 دقيقة", "after 1 hour", "in 15 minutes".
    delay = _DELAY.search(spoken)
    if delay:
        amount = int(delay.group(1))
        unit = delay.group(2)
        minutes = amount * 60 if unit in {"ساعة", "ساعه", "ساعات", "hour", "hours", "h"} else amount
        if minutes > 0:
            return CronSpec(kind="once", minutes=minutes, at_ms=int((now + timedelta(minutes=minutes)).timestamp() * 1000))
    if re.search(r"(?:بعد|after|in)\s+", spoken):
        for word, minutes in _WORD_DELAYS.items():
            if word in spoken:
                return CronSpec(kind="once", minutes=minutes, at_ms=int((now + timedelta(minutes=minutes)).timestamp() * 1000))

    # One-shot clock: "النهاردة الساعة 10 بليل مرة واحدة".
    if _ONCE.search(spoken) and not _DAILY.search(spoken):
        clock = _parse_clock(spoken)
        if clock:
            at = now.replace(hour=clock[0], minute=clock[1], second=0, microsecond=0)
            if at <= now:
                at += timedelta(days=1)
            return CronSpec(kind="once", hour=clock[0], minute=clock[1], at_ms=int(at.timestamp() * 1000))

    interval = _INTERVAL.search(spoken)
    if interval:
        amount = int(interval.group(1))
        unit = interval.group(2)
        minutes = amount * 60 if unit in {"ساعة", "ساعه", "ساعات", "hour", "hours", "h"} else amount
        if minutes <= 0:
            return None
        return CronSpec(kind="interval", minutes=minutes)
    if "كل ساعه" in spoken or "every hour" in spoken or "hourly" in spoken:
        return CronSpec(kind="interval", minutes=60)

    weekly = re.search(r"(?:كل|every)\s+(?:يوم\s+)?([^\s]+)", spoken)
    weekday = None
    if weekly:
        token = weekly.group(1)
        weekday = WEEKDAYS_AR.get(token, WEEKDAYS_EN.get(token))
    clock = _parse_clock(spoken)
    if clock:
        hour, minute = clock
        if weekday is not None:
            return CronSpec(kind="weekly", hour=hour, minute=minute, weekday=weekday)
        if _DAILY.search(spoken) or "كل يوم" in spoken:
            return CronSpec(kind="daily", hour=hour, minute=minute)
        if re.search(r"\b(at|الساعة|الساعه)\b", spoken):
            return CronSpec(kind="daily", hour=hour, minute=minute)
    if weekday is not None:
        return CronSpec(kind="weekly", weekday=weekday, hour=9)
    return None


def next_run(spec: CronSpec, after: datetime) -> datetime:
    if spec.kind == "once":
        if spec.at_ms:
            return datetime.fromtimestamp(spec.at_ms / 1000)
        return after
    if spec.kind == "interval":
        return after + timedelta(minutes=spec.minutes)
    if spec.kind == "daily":
        candidate = after.replace(hour=spec.hour, minute=spec.minute, second=0, microsecond=0)
        if candidate <= after:
            candidate += timedelta(days=1)
        return candidate
    # weekly
    candidate = after.replace(hour=spec.hour, minute=spec.minute, second=0, microsecond=0)
    delta = (spec.weekday - candidate.weekday()) % 7
    candidate += timedelta(days=delta)
    if candidate <= after:
        candidate += timedelta(days=7)
    return candidate


@dataclass
class ScheduleEntry:
    id: str
    name: str
    command: str
    spec: dict
    next_run_ms: int
    enabled: bool = True
    last_run_ms: int = 0

    def spec_obj(self) -> CronSpec:
        return CronSpec(**self.spec)


class Scheduler:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.entries: dict[str, ScheduleEntry] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            for raw in data.get("schedules", []):
                entry = ScheduleEntry(**raw)
                self.entries[entry.id] = entry
        except (OSError, ValueError, TypeError):
            self.entries = {}

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {"schedules": [asdict(e) for e in self.entries.values()]}
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, self.path)

    def add(self, name: str, schedule_text: str, command: str, now: datetime | None = None) -> ScheduleEntry:
        now = now or datetime.now()
        spec = parse_schedule(schedule_text, now)
        if spec is None:
            raise ValueError(f"could not understand the schedule {schedule_text!r}")
        entry = ScheduleEntry(
            id=f"cron-{uuid.uuid4().hex[:6]}",
            name=name,
            command=command,
            spec=asdict(spec),
            next_run_ms=int(next_run(spec, now).timestamp() * 1000),
        )
        self.entries[entry.id] = entry
        self._save()
        return entry

    def list(self) -> list[ScheduleEntry]:
        return sorted(self.entries.values(), key=lambda e: e.next_run_ms)

    def remove(self, schedule_id: str) -> bool:
        existed = self.entries.pop(schedule_id, None) is not None
        if existed:
            self._save()
        return existed

    def set_enabled(self, schedule_id: str, enabled: bool) -> bool:
        entry = self.entries.get(schedule_id)
        if entry is None:
            return False
        entry.enabled = enabled
        self._save()
        return True

    def due(self, now_ms: int | None = None) -> list[ScheduleEntry]:  # type: ignore[valid-type]
        now_ms = int(time.time() * 1000) if now_ms is None else now_ms
        return [e for e in self.list() if e.enabled and e.next_run_ms <= now_ms]

    def mark_run(self, schedule_id: str, now_ms: int | None = None) -> ScheduleEntry | None:
        entry = self.entries.get(schedule_id)
        if entry is None:
            return None
        now_ms = int(time.time() * 1000) if now_ms is None else now_ms
        entry.last_run_ms = now_ms
        spec = entry.spec_obj()
        if spec.kind == "once":
            entry.enabled = False  # exactly once
            entry.next_run_ms = 0
        else:
            entry.next_run_ms = int(next_run(spec, datetime.fromtimestamp(now_ms / 1000)).timestamp() * 1000)
        self._save()
        return entry
