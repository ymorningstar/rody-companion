"""Arabic/English text normalisation and sentence chunking.

The chunker feeds the streaming TTS queue: the first sentence must be speakable
while the model is still generating the second. It therefore never waits for a
whole paragraph — it cuts at sentence punctuation, then clause punctuation, then
whitespace, and stays ≤ 100 characters per chunk by default.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

ARABIC_RE = re.compile(r"[؀-ۿݐ-ݿࢠ-ࣿ]")
LATIN_RE = re.compile(r"[A-Za-z]")

ARABIC_DIGITS = {ord(c): str(i) for i, c in enumerate("٠١٢٣٤٥٦٧٨٩")}
PERSIAN_DIGITS = {ord(c): str(i) for i, c in enumerate("۰۱۲۳۴۵۶۷۸۹")}

#: Sentence terminators across both languages (Arabic comma/semicolon do not
#: end a sentence, but the Arabic question mark does).
SENTENCE_END = re.compile(r"(?<=[.!?؟…])\s+|\n+")
CLAUSE_END = re.compile(r"(?<=[،,;؛:])\s+")

MARKDOWN_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
MARKDOWN_EMPHASIS = re.compile(r"[*_`#>]+")
CODE_FENCE = re.compile(r"```.*?```", re.DOTALL)
ELLIPSIS = re.compile(r"…")
MULTISPACE = re.compile(r"[ \t ]+")


@dataclass(frozen=True, slots=True)
class Chunk:
    text: str
    lang: str  # "ar" | "en" | "mixed"


def detect_lang(text: str) -> str:
    ar = len(ARABIC_RE.findall(text))
    en = len(LATIN_RE.findall(text))
    if ar and en:
        return "mixed"
    if ar:
        return "ar"
    return "en"


def normalize(text: str) -> str:
    """Make model output speakable without changing meaning."""
    if not text:
        return ""
    text = CODE_FENCE.sub(" ", text)
    text = MARKDOWN_LINK.sub(r"\1", text)
    text = MARKDOWN_EMPHASIS.sub("", text)
    text = text.translate(ARABIC_DIGITS).translate(PERSIAN_DIGITS)
    text = text.replace("ـ", "")  # tatweel
    text = ELLIPSIS.sub("...", text)
    text = text.replace("ـ", "")
    text = MULTISPACE.sub(" ", text)
    return text.strip()


def _split_long(piece: str, max_chars: int) -> list[str]:
    """Break an over-long piece at whitespace (or hard) without losing text."""
    out: list[str] = []
    while len(piece) > max_chars:
        window = piece[: max_chars + 1]
        cut = window.rfind(" ")
        if cut < max_chars // 3:
            cut = max_chars
        head = piece[:cut].strip()
        if head:
            out.append(head)
        piece = piece[cut:].lstrip()
    if piece:
        out.append(piece)
    return out


def split_sentences(text: str, max_chars: int = 100) -> list[Chunk]:
    """Split normalized text into speakable chunks ≤ ``max_chars``.

    Order of preference: sentence boundary → clause boundary → whitespace.
    Emotion tags like ``[laugh]`` stay attached to the sentence they follow.
    """
    text = normalize(text)
    if not text:
        return []

    pieces: list[str] = []
    for sentence in SENTENCE_END.split(text):
        sentence = sentence.strip()
        if not sentence:
            continue
        if len(sentence) <= max_chars:
            pieces.append(sentence)
            continue
        # Too long: try clauses, then words.
        buffer = ""
        for clause in CLAUSE_END.split(sentence):
            clause = clause.strip()
            if not clause:
                continue
            candidate = f"{buffer} {clause}".strip() if buffer else clause
            if len(candidate) <= max_chars:
                buffer = candidate
            else:
                if buffer:
                    pieces.append(buffer)
                buffer = ""
                if len(clause) <= max_chars:
                    buffer = clause
                else:
                    long_parts = _split_long(clause, max_chars)
                    pieces.extend(long_parts[:-1])
                    buffer = long_parts[-1] if long_parts else ""
        if buffer:
            pieces.append(buffer)

    # Merge trailing fragments that are punctuation-only back into the previous.
    merged: list[str] = []
    for piece in pieces:
        if merged and len(piece) <= 2 and not ARABIC_RE.search(piece) and not LATIN_RE.search(piece):
            merged[-1] = f"{merged[-1]} {piece}"
        else:
            merged.append(piece)

    return [Chunk(text=p, lang=detect_lang(p)) for p in merged if p]
