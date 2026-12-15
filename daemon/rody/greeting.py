"""Context-aware boot greeting.

Short, spoken in the persona's register, and composed from what is actually
true at boot: the hour, unresolved tasks, gifts waiting, schedules, and the
twin's name. The copy resolves through the daemon i18n table, so an English
(default) and Arabic Rody both sound native.
"""

from __future__ import annotations

from datetime import datetime

from .i18n import normalize_ui_language, translate


def time_bucket(hour: int) -> str:
    if 5 <= hour < 12:
        return "morning"
    if 12 <= hour < 17:
        return "afternoon"
    if 17 <= hour < 22:
        return "evening"
    return "night"


def compose_greeting(
    *,
    now: datetime | None = None,
    twin_name: str = "",
    unresolved: int = 0,
    ready_gifts: int = 0,
    cron_items: int = 0,
    power_state: str = "active",
    listening_mode: str = "wake_word",
    language: str = "en",
) -> str:
    now = now or datetime.now()
    bob = normalize_ui_language(language) if language else "en"
    bucket = time_bucket(now.hour)
    name = f" {twin_name.strip()}" if twin_name.strip() else ""
    if bob == "ar" and twin_name.strip():
        name = f" يا {twin_name.strip()}"
    parts = [translate(bob, f"greeting.{bucket}", name=name) + "."]

    if power_state == "hibernate":
        parts.append(translate(bob, "greeting.hibernate"))
        return " ".join(parts)

    if ready_gifts:
        parts.append(translate(bob, "greeting.gifts", count=ready_gifts))
    if unresolved:
        parts.append(translate(bob, "greeting.unresolved", count=unresolved))
    if cron_items:
        parts.append(translate(bob, "greeting.cron", count=cron_items))
    if listening_mode == "ambient":
        parts.append(translate(bob, "greeting.ambient"))
    elif listening_mode == "wake_word":
        parts.append(translate(bob, "greeting.wake_word"))
    if len(parts) == 1:
        parts.append(translate(bob, "greeting.ready"))
    return " ".join(parts)
