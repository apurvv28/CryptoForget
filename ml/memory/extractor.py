"""
Pattern-based extraction of simple facts from chat messages.

Handles statements such as "My vault code is QX-1234", "Priya's pet name is Milo",
"I live in Pune" or "Rahul works at Infosys". Free-form phrasing is not understood.
"""

import re
from typing import Any

QUESTION_START = re.compile(
    r"^(what|what's|where|who|who's|when|why|how|which|do|does|did|is|are|am|can|could|would|"
    r"will|tell|show|give)\b", re.IGNORECASE)
FILLER = re.compile(
    r"^(?:(?:hi|hey|hello|ok|okay|so|and|also|btw|by the way)\b[,:]?\s+|"
    r"(?:please\s+)?(?:remember|note|save)(?:\s+that)?\b[,:]?\s+)+", re.IGNORECASE)
NOT_NAMES = {"it", "that", "what", "here", "there", "let", "he", "she", "this", "who", "where", "how"}

NAME = r"(?P<s>[A-Za-z][A-Za-z-]{1,30})"
ATTR = r"(?P<a>[A-Za-z][A-Za-z0-9' -]{0,38}?)"

# (pattern, fixed attribute or None, extra questions)
PATTERNS: list[tuple[str, str | None, list[str]]] = [
    (rf"^my {ATTR}\s*(?: is | are |=|:)\s*(?P<v>.+)$", None, []),
    (rf"^{NAME}['’]s {ATTR}\s*(?: is | are |=|:)\s*(?P<v>.+)$", None, []),
    (r"^i (?:live|stay|am living) in (?P<v>.+)$", "home city", ["Where do I live?"]),
    (r"^(?:i am|i'm|i’m) from (?P<v>.+)$", "hometown", ["Where am I from?"]),
    (r"^i work (?:at|for) (?P<v>.+)$", "workplace", ["Where do I work?"]),
    (r"^i (?:like|love|enjoy) (?P<v>.+)$", "favourite thing", ["What do I like?"]),
    (r"^(?:i am|i'm|i’m) (?P<v>\d{1,3}) years old$", "age", ["How old am I?"]),
    (r"^call me (?P<v>.+)$", "name", ["Who am I?"]),
    (rf"^{NAME} (?:lives|stays) in (?P<v>.+)$", "home city", ["Where does {s} live?"]),
    (rf"^{NAME} works (?:at|for) (?P<v>.+)$", "workplace", ["Where does {s} work?"]),
]


def _clauses(message: str) -> list[str]:
    # Split on sentence ends followed by a space, so "name@example.com" stays whole
    parts = re.split(r"(?<=[.!?;])\s+|\n+", message.strip())
    out: list[str] = []
    for part in parts:
        out += re.split(r",?\s+and\s+(?=(?i:my|i|i'm)\b|[A-Z][a-z]+['’]s\b)", part)
    return [c.strip() for c in out if c.strip()]


def looks_like_question(message: str) -> bool:
    text = FILLER.sub("", message.strip())
    return text.endswith("?") or bool(QUESTION_START.match(text))


def extract_facts(message: str) -> list[dict[str, Any]]:
    facts: list[dict[str, Any]] = []
    for clause in _clauses(message):
        if looks_like_question(clause):
            continue
        clause = FILLER.sub("", clause).rstrip(" .!;,")
        for pattern, fixed, extra in PATTERNS:
            match = re.match(pattern, clause, re.IGNORECASE)
            if not match:
                continue
            groups = match.groupdict()
            subject = groups.get("s") or "my"
            if subject.lower() in NOT_NAMES | ({"i", "my"} if "s" in groups else set()):
                continue
            if subject != "my":
                subject = subject[0].upper() + subject[1:]
            attribute = (fixed or groups["a"]).strip().lower()
            value = groups["v"].strip(" .!;,\"'")
            if not value or len(value) > 60:
                continue
            facts.append({
                "subject": subject,
                "attribute": attribute,
                "value": value,
                "extra_questions": [q.format(s=subject) for q in extra],
            })
            break
    return facts
