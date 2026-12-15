"""English-first UI strings with a full Egyptian Arabic translation.

Rody ships English as the strict default (`"en"`). Every user-facing string
that originates in the daemon — observer summaries, risk descriptions, greeting
copy, reflex confirmations, reminders, nudges, voice diagnostics and the mobile
remote — resolves through this table so `ui_language` can be switched live.
Spoken replies are a separate concern (`speech_language`); the strings here are
interface chrome, not model output.

Keys are stable snake-case identifiers. `translate` never raises: an unknown
key or a missing Arabic row falls back to English, then to the key itself.
"""

from __future__ import annotations

from typing import Any

UI_LANGUAGES = ("en", "ar")
SPEECH_LANGUAGES = ("en", "ar-EG", "auto")

_LANG = {"en": "en", "ar": "ar", "ar-eg": "ar", "ar_eg": "ar", "arabic": "ar", "english": "en"}


def normalize_ui_language(value: Any) -> str:
    """Any input → `"en"` or `"ar"`; unknown values fall back to English."""
    if isinstance(value, str):
        return _LANG.get(value.strip().lower(), "en")
    return "en"


def normalize_speech_language(value: Any) -> str:
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"ar", "ar-eg", "ar_eg", "arabic", "مصري"}:
            return "ar-EG"
        if lowered in {"auto", "match", "detect"}:
            return "auto"
    return "en"


#: English is the baseline; Arabic rows are complete (no missing keys).
MESSAGES: dict[str, dict[str, str]] = {
    "en": {
        "observer.private": "Screen watching is off (privacy or sleep)",
        "observer.changed": "The screen changed meaningfully",
        "observer.stable": "The screen is steady",
        "observer.error_persistent": "The same error is still on screen: {fingerprint}",
        "risk.red": "Sensitive step — needs your explicit confirmation",
        "risk.yellow": "This changes something — I will show it, then continue after your approval",
        "risk.green": "Safe to read or navigate",
        "voice.missing": "Missing: {modules}",
        "voice.no_engine": "No speech engine is installed",
        "voice.mic_unavailable": "The microphone is unavailable: {reason}",
        "greeting.morning": "Good morning{name}",
        "greeting.afternoon": "Good afternoon{name}",
        "greeting.evening": "Good evening{name}",
        "greeting.night": "Still awake{name}?",
        "greeting.hibernate": "I'm asleep — wake me with Ctrl+Alt+R or from the tray.",
        "greeting.gifts": "You have {count} gift(s) ready from the night shift.",
        "greeting.unresolved": "{count} step(s) are left in the task we were doing.",
        "greeting.cron": "{count} schedule(s) are running in the background.",
        "greeting.ambient": "I'll listen as you work and only step in when you need me.",
        "greeting.wake_word": "I'll wait until you call my name.",
        "greeting.ready": "Ready when you are.",
        "reflex.open_app": "Opening {target}.",
        "reflex.volume_down": "Turned the volume down.",
        "reflex.volume_up": "Turned the volume up.",
        "reflex.mute_media": "Muted the media.",
        "reflex.screenshot": "Captured the screen.",
        "reflex.hibernate": "Going to sleep. Wake me with Ctrl+Alt+R.",
        "reflex.full_pause": "Full pause. Nothing is running right now.",
        "reflex.mode_wake": "Got it — I'll only listen for my name.",
        "reflex.mode_ambient": "Got it — I'll follow the conversation and step in when needed.",
        "reflex.snooze": "Okay, quiet for {minutes} minute(s).",
        "reflex.forget_last": "Removed the last memory.",
        "reflex.stop": "Holding off.",
        "reflex.status": "Here and ready.",
        "reflex.done": "Done.",
        "reflex.remind": "Okay, I'll remind you in {minutes} minute(s).",
        "reflex.scheduled": "Scheduled: {spec}.",
        "nudge.repeated_error.title": "That same error is back",
        "nudge.repeated_error.body": "I keep seeing “{fingerprint}”. Want me to look at it?",
        "nudge.idle_break.title": "You've been at it a while",
        "nudge.idle_break.body": "Over an hour on the same screen. Want a short break?",
        "nudge.focus_shift.title": "Lots of switching",
        "nudge.focus_shift.body": "You've been on {app} for 25 minutes. Want me to summarise what happened?",
        "listening.ask_error": "I keep seeing the same error… want me to look?",
        "listening.ask_frustrated": "That clearly bothers you. Want a hand?",
        "listening.ask_actionable": "Want me to do that with you?",
        "listening.ask_think": "Want to think through it together?",
        "region.prompt": (
            "The user circled a region of the screen (x={x:.3f}, y={y:.3f}, w={w:.3f}, h={h:.3f} of the screen).\n"
            "Their question: “{question}”\n"
            "Answer in two sentences. Explain exactly what is inside the selection, and if it is an interactive element say what it does."
        ),
        "orchestrator.question_result": "What should the finished result look like?",
        "orchestrator.question_tool": "Is there a specific tool you like using?",
        "orchestrator.step_tool": "Search existing tools/extensions",
        "orchestrator.step_uia": "Drive the relevant app or browser",
        "orchestrator.step_sandbox": "Compose code and tests if no tool fits",
        "remote.title": "RODY · Mobile",
        "remote.subtitle": "Your PC is on the same network. You need the PIN shown in Rody on the computer.",
        "remote.gate": "Sign in",
        "remote.open": "Unlock",
        "remote.invalid_pin": "6 digits exactly",
        "remote.wrong_pin": "Wrong PIN or the connection is not authorised.",
        "remote.ask": "Ask Rody",
        "remote.placeholder": "Type or say anything…",
        "remote.send": "Send",
        "remote.explain_screen": "Explain the screen",
        "remote.sleep": "Sleep",
        "remote.stop": "Stop now",
        "remote.status": "Status",
        "remote.wake": "Wake",
        "remote.always_listen": "Always listen",
        "remote.name_only": "Name only",
        "remote.reply": "Reply",
        "remote.tasks": "Tasks",
        "remote.goal_placeholder": "What should I do on the PC?",
        "remote.start_task": "Start task",
        "remote.approve": "Approve",
        "remote.steer": "Steer",
        "remote.abort": "Abort",
        "remote.schedules": "Schedules",
        "remote.next_at": "Next: {when}",
        "remote.run": "Run",
        "remote.remove": "Remove",
        "remote.no_schedules": "No schedules yet.",
        "remote.done": "Done.",
        "remote.error": "Something went wrong: {error}",
        "handoff.title": "I need you for a moment",
        "handoff.body": "This step is human-only — sign in, approve 2FA or solve the CAPTCHA yourself. I will not bypass it. Use Open Watch to take over, then Hand Back to Rody. ({detail})",
        "handoff.private": "This window is private; I will not look at it.",
        "handoff.confirm_title": "Approve this step?",
        "handoff.crew_done": "The crew finished the plan",
        "handoff.crew_body": "{count} steps done · {artifacts} artifacts",
        "workspace.stdin": "Input sent to the run",
        "egress.blocked": "Blocked outbound request to {host}: {reason}",
        "card.confirm": "Approve",
        "card.reject": "Reject",
        "card.open_watch": "Open Watch",
        "card.hand_back": "Hand Back to Rody",
        "card.ok": "Got it",
        "gift.ready": "A night-shift gift is ready: {title}",
    },
    "ar": {
        "observer.private": "مفيش مراقبة للشاشة (خصوصية أو سبات)",
        "observer.changed": "الشاشة اتغيرت تغيير واضح",
        "observer.stable": "الشاشة ثابتة",
        "observer.error_persistent": "نفس الخطأ ثابت على الشاشة: {fingerprint}",
        "risk.red": "خطوة حساسة — محتاجة تأكيد صريح منك",
        "risk.yellow": "هتعدّل حاجة — هعرضها الأول وأكمل بعد موافقتك",
        "risk.green": "خطوة آمنة للقراءة أو التنقل",
        "voice.missing": "ناقص: {modules}",
        "voice.no_engine": "مفيش محرك صوت مثبت",
        "voice.mic_unavailable": "الميكروفون مش متاح: {reason}",
        "greeting.morning": "صباح الخير{name}",
        "greeting.afternoon": "نهارك سعيد{name}",
        "greeting.evening": "مساء الخير{name}",
        "greeting.night": "سهران لسه{name}؟",
        "greeting.hibernate": "أنا في وضع السبات — صحيني بـ Ctrl+Alt+R أو من التراى.",
        "greeting.gifts": "عندك {count} gift جاهز من شغل الليل.",
        "greeting.unresolved": "فاضل {count} خطوة في المهمة اللي كنا بنعملها.",
        "greeting.cron": "عندك {count} جدولة شغالة في الخلفية.",
        "greeting.ambient": "وهسمعك وأنا ماشي — هبادر بس لو حسيت إنك محتاج.",
        "greeting.wake_word": "هستنى تناديني بالاسم.",
        "greeting.ready": "تحت أمرك.",
        "reflex.open_app": "تمام، بفتح {target}.",
        "reflex.volume_down": "وطيت الصوت.",
        "reflex.volume_up": "علّيت الصوت.",
        "reflex.mute_media": "كتمت الصوت.",
        "reflex.screenshot": "خدت سكرين شوت.",
        "reflex.hibernate": "داخل وضع السبات. صحيني بـ Ctrl+Alt+R.",
        "reflex.full_pause": "إيقاف كامل. مفيش حاجة شغالة دلوقتي.",
        "reflex.mode_wake": "تمام، هسمع بس لما تناديني بالاسم.",
        "reflex.mode_ambient": "تمام، هفهم من الكلام وبادر لو محتاج.",
        "reflex.snooze": "ماشي، هسكت {minutes} دقيقة.",
        "reflex.forget_last": "مسحت آخر حاجة من الذاكرة.",
        "reflex.stop": "استنيت.",
        "reflex.status": "موجود وجاهز.",
        "reflex.done": "تمام.",
        "reflex.remind": "تمام، هفكرك بعد {minutes} دقيقة.",
        "reflex.scheduled": "تمام، عملت موعد: {spec}.",
        "nudge.repeated_error.title": "نفس الخطأ ثابت من شوية",
        "nudge.repeated_error.body": "شايف «{fingerprint}» متكرر. تحب أبصلك عليه؟",
        "nudge.idle_break.title": "خدت وقت طويل في الشغل",
        "nudge.idle_break.body": "بقالك ساعة وربع على نفس الحال. تحب نعمل break قصير؟",
        "nudge.focus_shift.title": "قلبت بين حاجات كتير",
        "nudge.focus_shift.body": "قاعد على {app} من ٢٥ دقيقة. تحب ألخصلك اللي حصل؟",
        "listening.ask_error": "شايف نفس الخطأ على الشاشة… تحب أبصلك عليه؟",
        "listening.ask_frustrated": "واضح إن الحاجة دي مضايقاك. تحب أساعد؟",
        "listening.ask_actionable": "تحب أعملها معاك؟",
        "listening.ask_think": "تحب أفكر معاك في دي؟",
        "region.prompt": (
            "المستخدم حاطط دائرة على منطقة معينة في الشاشة (x={x:.3f}, y={y:.3f}, w={w:.3f}, h={h:.3f} من مساحة الشاشة).\n"
            "سؤاله: «{question}»\n"
            "جاوب بالعربي المصري في جملتين. اشرح اللي جوه التحديد بالظبط، ولو ده عنصر تفاعلي قول إيه وظيفته."
        ),
        "orchestrator.question_result": "إيه النتيجة اللي عايزها بالظبط؟",
        "orchestrator.question_tool": "في أداة معينة بتحب تستخدمها؟",
        "orchestrator.step_tool": "ابحث عن أدوات/إضافات موجودة",
        "orchestrator.step_uia": "شغّل التطبيق أو المتصفح المطلوب",
        "orchestrator.step_sandbox": "اكتب كود وتستات لو مفيش أداة مناسبة",
        "remote.title": "RODY · من الموبايل",
        "remote.subtitle": "جهازك على نفس الشبكة. محتاج رقم الـ PIN من رودي على الكمبيوتر.",
        "remote.gate": "الدخول",
        "remote.open": "فتح",
        "remote.invalid_pin": "6 أرقام بالظبط",
        "remote.wrong_pin": "الرقم غلط أو الاتصال مش مصرح.",
        "remote.ask": "اسأل رودي",
        "remote.placeholder": "اكتب أو قول أي حاجة…",
        "remote.send": "ابعت",
        "remote.explain_screen": "اشرح الشاشة",
        "remote.sleep": "سبات",
        "remote.stop": "إيقاف فوري",
        "remote.status": "الحالة",
        "remote.wake": "صحوة",
        "remote.always_listen": "يسمعني دايماً",
        "remote.name_only": "بالاسم بس",
        "remote.reply": "الرد",
        "remote.tasks": "المهام",
        "remote.goal_placeholder": "أعمل إيه على الكمبيوتر؟",
        "remote.start_task": "ابدأ مهمة",
        "remote.approve": "موافق",
        "remote.steer": "عدّل",
        "remote.abort": "ألغي",
        "remote.schedules": "المواعيد",
        "remote.next_at": "الجاي: {when}",
        "remote.run": "شغّل",
        "remote.remove": "حذف",
        "remote.no_schedules": "مفيش مواعيد لسه.",
        "remote.done": "تم.",
        "remote.error": "حصلت مشكلة: {error}",
        "handoff.title": "محتاجك لحظة",
        "handoff.body": "الخطوة دي ليك إنت — سجّل الدخول أو وافق على التحقق أو حل الـ CAPTCHA بنفسك. مش هحاول أتخطاها. استخدم Open Watch عشان تاخد التحكم، وبعدين Hand Back to Rody. ({detail})",
        "handoff.private": "النافذة دي خاصة — مش هبصلها.",
        "handoff.confirm_title": "توافق على الخطوة دي؟",
        "handoff.crew_done": "الطاقم خلّص الخطة",
        "handoff.crew_body": "{count} خطوة خلصت · {artifacts} مخرجات",
        "workspace.stdin": "اتبعت إدخال للمهمة",
        "egress.blocked": "اتمنع طلب خارجي لـ {host}: {reason}",
        "card.confirm": "موافق",
        "card.reject": "لأ",
        "card.open_watch": "افتح الشاشة",
        "card.hand_back": "رجّع التحكم لرودي",
        "card.ok": "تمام",
        "gift.ready": "هدية شغل الليل جاهزة: {title}",
    },
}


def translate(language: Any, key: str, **params: Any) -> str:
    """Resolve one UI string, English-first, never raising."""
    lang = normalize_ui_language(language)
    table = MESSAGES.get(lang, MESSAGES["en"])
    template = table.get(key) or MESSAGES["en"].get(key) or key
    if not params:
        return template
    try:
        return template.format(**params)
    except (KeyError, ValueError):
        return template


class Translator:
    """Small per-owner view over the shared table."""

    def __init__(self, language: Any = "en") -> None:
        self.language = normalize_ui_language(language)

    def set_language(self, language: Any) -> str:
        self.language = normalize_ui_language(language)
        return self.language

    def __call__(self, key: str, **params: Any) -> str:
        return translate(self.language, key, **params)

    t = __call__

    @property
    def rtl(self) -> bool:
        return self.language == "ar"


__all__ = [
    "MESSAGES",
    "SPEECH_LANGUAGES",
    "UI_LANGUAGES",
    "Translator",
    "normalize_speech_language",
    "normalize_ui_language",
    "translate",
]
