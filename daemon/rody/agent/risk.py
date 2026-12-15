"""Three-tier risk gate for computer-use actions.

Green runs freely, Yellow asks once (unless the user trusts Yellow), Red always
asks — and Red can never be auto-trusted. The gate is deliberately conservative:
a false Red costs one confirmation; a false Green can delete something.
"""

from __future__ import annotations

GREEN = "green"
YELLOW = "yellow"
RED = "red"

_RED_ACTIONS = {"delete", "uninstall", "format", "registry", "shell", "run_as_admin", "purchase"}
_RED_WORDS = (
    "delete", "remove account", "uninstall", "format", "wipe", "purchase", "buy now",
    "pay", "checkout", "transfer", "send money", "الغاء", "احذف", "امسح", "اشتري",
    "ادفع", "تحويل", "حذف",
)
_RED_SURFACE = (
    "command prompt", "powershell", "terminal", "regedit", "registry editor",
    "certificate", "firewall", "task manager", "control panel", "settings",
)
_YELLOW_WORDS = ("submit", "send", "confirm", "save", "apply", "post", "publish", "ارسال", "تاكيد", "حفظ", "نشر")
_GREEN_ACTIONS = {"focus", "wait", "finish", "scroll", "screenshot"}


def classify(
    action: str,
    *,
    text: str = "",
    target_role: str = "",
    target_name: str = "",
    keys: str = "",
) -> str:
    action = (action or "").strip().lower()
    haystack = " ".join([target_name, text, target_role, keys]).lower()

    if action in _RED_ACTIONS:
        return RED
    if any(word in haystack for word in _RED_WORDS):
        return RED
    if action == "type" and any(
        cmd in text.lower()
        for cmd in ("rm -", "rm /", "del ", "format ", "reg add", "reg delete", "mkfs", "shutdown", "stop-process", "remove-item")
    ):
        # Destructive shell commands are Red even without a shell title.
        return RED
    if action == "type" and any(surface in haystack for surface in _RED_SURFACE):
        return RED
    if action == "key":
        lowered = keys.lower().replace(" ", "")
        if any(combo in lowered for combo in ("ctrl+alt+del", "win+r", "win+x", "alt+f4")):
            return RED
        return YELLOW
    if action == "open":
        return YELLOW
    if action in _GREEN_ACTIONS:
        return GREEN
    if action == "type":
        return YELLOW
    if action == "click":
        if any(word in haystack for word in _YELLOW_WORDS):
            return YELLOW
        return GREEN
    # Unknown actions are never free.
    return RED


def needs_confirmation(risk: str, *, trust_yellow: bool = False) -> bool:
    if risk == RED:
        return True
    if risk == YELLOW:
        return not trust_yellow
    return False


def describe(risk: str) -> str:
    if risk == RED:
        return "خطوة حساسة — محتاجة تأكيد صريح منك"
    if risk == YELLOW:
        return "هتعدّل حاجة — هعرضها الأول وأكمل بعد موافقتك"
    return "خطوة آمنة للقراءة أو التنقل"
