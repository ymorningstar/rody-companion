"""Zero-LLM reflex router.

Deterministic Arabic/English intent matching for commands that should execute
in milliseconds: open/launch, volume, stop, screenshot, power states, listening
modes, snooze and forgetting. Runs before any model is considered.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from .voice.wake import normalize_speech

_CAMEL = re.compile(r"\b([A-Za-z]+)\b")


@dataclass(frozen=True, slots=True)
class Intent:
    name: str
    args: dict[str, str] = field(default_factory=dict)
    confidence: float = 1.0


_NUM_WORDS = {
    "نص": 0.5,
    "نصف": 0.5,
    "ربع": 0.25,
    "ساعة": 60,
    "ساعتين": 120,
    "ساعه": 60,
    "ساعتين": 120,
    "دقيقة": 1,
    "دقيقه": 1,
    "دقايق": 1,
    "دقائق": 1,
    "دقيقتين": 2,
    "minute": 1,
    "minutes": 1,
    "min": 1,
    "hour": 60,
    "hours": 60,
    "h": 60,
    "m": 1,
}

_DURATION = re.compile(
    r"(\d+(?:\.\d+)?)\s*(دقيقة|دقيقه|دقايق|دقائق|ساعة|ساعه|ساعات|minute|minutes|min|hour|hours|h|m)\b"
)
_SNOOZE = re.compile(r"\b(اسكت|اسكتي|snooze|silence|quiet)\b.*?(?:لمدة|for)?\s*(.+)$")

_OPEN = re.compile(r"^(?:افتح|افتحلي|شغل|شغلي|open|launch|start)\s+(.+)$")
_SCREENSHOT = re.compile(r"(?:سكرين\s*شوت|screenshot|صوره?\s+(?:من\s+)?الشاشة|capture the screen)")
_VOLUME_DOWN = re.compile(r"(?:وطي|وطّي|خفف|اخفض|نزل).{0,12}(?:الصوت|volume)|(?:lower|turn down|reduce).{0,10}volume|volume down")
_VOLUME_UP = re.compile(r"(?:علي|علي الصوت|ارفع|زود|كبر).{0,12}(?:الصوت|volume)|(?:raise|turn up|increase).{0,10}volume|volume up")
_MUTE = re.compile(r"^(?:اكتم|mute)\b|(?:mute the (?:sound|audio|music))")
_STOP = re.compile(r"^(?:استني|استني شويه|اسكت|اسكتي|قف|بطل|stop|wait|hold on)\b")
_HIBERNATE = re.compile(r"(?:وضع\s+السبات|هيبرنيت|hibernate|go to sleep|sleep mode)")
_FULL_PAUSE = re.compile(r"(?:ايقاف\s+كامل|إيقاف\s+كامل|وقف\s+كل\s+حاجة|full\s+pause|pause everything)")
_MODE_WAKE = re.compile(r"(?:خليك\s+بالاسم|بالاسم\s+بس|wake\s*word\s+only|name only|listen only for my name)")
_MODE_AMBIENT = re.compile(r"(?:اسمعني\s+طول\s+الوقت|وبادر|و\s*بادر|ambient mode|always listen|listen all the time)")
# Written in the normaliser's alphabet (ى→ي, ة→ه) so patterns match spoken text.
_FORGET = re.compile(
    r"(?:انسي\s+الكلام\s+ده|انسي\s+ده|احذف\s+اخر\s+حاجه|forget (?:that|this|last)|dont remember (?:that|this))"
)
_INCOGNITO_ON = re.compile(r"(?:وضع\s+الخصوصية|incognito turn|off the record|private mode)")
_INCOGNITO_OFF = re.compile(r"(?:اقفل\s+وضع\s+الخصوصية|end incognito|back on the record)")
_STATUS = re.compile(r"^(?:حالك|اخبارك|status|are you there)\b")
_MODE_AMBIENT_START = re.compile(r"^(?:اسمعني|listen to me)\b.*(?:طول|all)\b")


def parse_duration_minutes(text: str) -> int | None:
    spoken = normalize_speech(text)
    match = _DURATION.search(spoken)
    if match:
        amount = float(match.group(1))
        unit = match.group(2)
        factor = 1
        if unit in {"ساعة", "ساعه", "ساعات", "hour", "hours", "h"}:
            factor = 60
        return max(1, int(round(amount * factor)))
    if "نص ساعه" in spoken or "نصف ساعه" in spoken:
        return 30
    if "ربع ساعه" in spoken:
        return 15
    if "ساعتين" in spoken:
        return 120
    if "دقيقتين" in spoken:
        return 2
    if "ساعه" in spoken:
        return 60
    return None


class ReflexRouter:
    """Match a short spoken command. No I/O, no model, no await."""

    def match(self, text: str) -> Intent | None:
        spoken = normalize_speech(text)
        if not spoken:
            return None

        if _SNOOZE.search(spoken) and parse_duration_minutes(spoken):
            minutes = parse_duration_minutes(spoken)
            if minutes:
                return Intent("snooze", {"minutes": str(minutes)})

        if _FORGET.search(spoken):
            return Intent("forget_last")
        if _INCOGNITO_OFF.search(spoken):
            return Intent("incognito_off")
        if _INCOGNITO_ON.search(spoken):
            return Intent("incognito_on")
        if _FULL_PAUSE.search(spoken):
            return Intent("full_pause")
        if _HIBERNATE.search(spoken):
            return Intent("hibernate")
        if _MODE_WAKE.search(spoken):
            return Intent("mode_wake")
        if _MODE_AMBIENT.search(spoken) or _MODE_AMBIENT_START.search(spoken):
            return Intent("mode_ambient")
        if _SCREENSHOT.search(spoken):
            return Intent("screenshot")
        if _VOLUME_DOWN.search(spoken):
            return Intent("volume_down")
        if _VOLUME_UP.search(spoken):
            return Intent("volume_up")
        if _MUTE.search(spoken):
            return Intent("mute_media")
        if _STATUS.search(spoken):
            return Intent("status")

        open_match = _OPEN.match(spoken)
        if open_match:
            target = open_match.group(1).strip()
            if target:
                return Intent("open_app", {"target": target})

        if _STOP.search(spoken) or spoken in {"استنى", "stop", "wait"}:
            return Intent("stop")
        return None


def confirmation_for(intent: Intent) -> str:
    """Short spoken acknowledgement for a reflex action."""
    name = intent.name
    if name == "open_app":
        return f"تمام، بفتح {intent.args.get('target', '')}."
    if name == "volume_down":
        return "وطيت الصوت."
    if name == "volume_up":
        return "علّيت الصوت."
    if name == "mute_media":
        return "كتمت الصوت."
    if name == "screenshot":
        return "خدت سكرين شوت."
    if name == "hibernate":
        return "داخل وضع السبات. صحيني بـ Ctrl+Alt+R."
    if name == "full_pause":
        return "إيقاف كامل. مفيش حاجة شغالة دلوقتي."
    if name == "mode_wake":
        return "تمام، هسمع بس لما تناديني بالاسم."
    if name == "mode_ambient":
        return "تمام، هفهم من الكلام وبادر لو محتاج."
    if name == "snooze":
        return f"ماشي، هسكت {intent.args.get('minutes', '')} دقيقة."
    if name == "forget_last":
        return "مسحت آخر حاجة من الذاكرة."
    if name == "stop":
        return "استنيت."
    if name == "status":
        return "موجود وجاهز."
    return "تمام."
