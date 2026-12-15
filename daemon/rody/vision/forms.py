"""Safe form filling against verified twin facts.

Fields are matched by label, validated, and sensitive fields (password, OTP,
card, IBAN) are never filled. Anything missing becomes a question — Rody does
not invent personal data.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

SENSITIVE = (
    "password", "passcode", "otp", "one time", "card number", "cvv", "cvc",
    "iban", "ssn", "national id", "كلمة السر", "كلمة المرور", "رمز التحقق",
    "بطاقة", "كارت", "حساب بنكي",
)

FACT_ALIASES: dict[str, tuple[str, ...]] = {
    "name": ("full name", "your name", "name", "الاسم"),
    "email": ("email", "e-mail", "البريد", "الايميل"),
    "phone": ("phone", "mobile", "telephone", "الموبايل", "الهاتف", "التليفون"),
    "address": ("address", "العنوان"),
    "company": ("company", "organization", "الشركة", "المؤسسة"),
    "title": ("job title", "title", "الوظيفة", "المسمى"),
}

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[A-Za-z]{2,}$")
PHONE = re.compile(r"^\+?[0-9\s\-()]{7,20}$")


@dataclass(frozen=True, slots=True)
class FormField:
    name: str
    label: str
    field_type: str = "text"
    required: bool = True


@dataclass
class FillPlan:
    filled: list[tuple[str, str]] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    questions: list[str] = field(default_factory=list)

    @property
    def ready(self) -> bool:
        return not self.missing and not self.refused

    def narration(self) -> list[str]:
        steps = [f"هكتب {label}." for label, _value in self.filled]
        steps.extend(f"مش هلمس {label} — ده خاص بيك." for label in self.refused)
        steps.extend(self.questions)
        return steps


def _fact_for(label: str, facts: dict[str, str]) -> tuple[str, str] | None:
    lowered = label.strip().lower()
    for key, aliases in FACT_ALIASES.items():
        if any(alias in lowered for alias in aliases):
            value = facts.get(key) or facts.get(key.capitalize())
            if value:
                return key, str(value)
    return None


def _valid(key: str, value: str) -> bool:
    if key == "email":
        return bool(EMAIL.match(value))
    if key == "phone":
        return bool(PHONE.match(value))
    return len(value.strip()) >= 2


def plan_form(fields: list[FormField], facts: dict[str, str]) -> FillPlan:
    plan = FillPlan()
    for item in fields:
        label = f"{item.label} {item.name}".lower()
        if item.field_type.lower() in {"password", "otp", "card"} or any(word in label for word in SENSITIVE):
            plan.refused.append(item.label)
            continue
        match = _fact_for(item.label, facts)
        if match is None:
            if item.required:
                plan.missing.append(item.label)
                plan.questions.append(f"محتاج أعرف {item.label} — ابعتلي القيمة الصحيحة.")
            continue
        key, value = match
        if not _valid(key, value):
            plan.missing.append(item.label)
            plan.questions.append(f"القيمة اللي عندي لـ {item.label} مش صالحة. تعدّلها؟")
            continue
        plan.filled.append((item.label, value))
    return plan
