"""Context-aware boot greeting.

Short, spoken in the persona's register, and composed from what is actually
true at boot: the hour, unresolved tasks, gifts waiting, schedules, and the
twin's name.
"""

from __future__ import annotations

from datetime import datetime


def time_bucket(hour: int) -> str:
    if 5 <= hour < 12:
        return "morning"
    if 12 <= hour < 17:
        return "afternoon"
    if 17 <= hour < 22:
        return "evening"
    return "night"


_GREETING = {
    "morning": "صباح الخير{name}",
    "afternoon": "نهارك سعيد{name}",
    "evening": "مساء الخير{name}",
    "night": "سهران لسه{name}؟",
}


def compose_greeting(
    *,
    now: datetime | None = None,
    twin_name: str = "",
    unresolved: int = 0,
    ready_gifts: int = 0,
    cron_items: int = 0,
    power_state: str = "active",
    listening_mode: str = "wake_word",
) -> str:
    now = now or datetime.now()
    bucket = time_bucket(now.hour)
    name = f" يا {twin_name}" if twin_name.strip() else ""
    parts = [_GREETING[bucket].format(name=name) + "."]

    if power_state == "hibernate":
        parts.append("أنا في وضع السبات — صحيني بـ Ctrl+Alt+R أو من التراى.")
        return " ".join(parts)

    if ready_gifts:
        parts.append(f"عندك {ready_gifts} gift جاهز من شغل الليل.")
    if unresolved:
        parts.append(f"فاضل {unresolved} خطوة في المهمة اللي كنا بنعملها.")
    if cron_items:
        parts.append(f"عندك {cron_items} جدولة شغالة في الخلفية.")
    if listening_mode == "ambient":
        parts.append("وهسمعك وأنا ماشي — هبادر بس لو حسيت إنك محتاج.")
    elif listening_mode == "wake_word":
        parts.append("هستنى تناديني بالاسم.")
    if len(parts) == 1:
        parts.append("تحت أمرك.")
    return " ".join(parts)
