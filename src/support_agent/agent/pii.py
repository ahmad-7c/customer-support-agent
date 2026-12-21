"""PII vault: what the model may never see (agent-safety rule 8).

`mask` swaps emails, phone numbers, street addresses and names for stable numbered placeholders
(`[EMAIL_1]`, `[PHONE_1]`, `[ADDRESS_1]`, `[NAME_1]`). The mapping stays on the server, one vault
per conversation. Tools resolve placeholders with `resolve`; replies are restored with `unmask`
only on the way back to the customer.

Detection is deliberately greedy: masking something harmless costs a little answer quality,
missing real PII sends it to a free-tier model.
"""

import re
from typing import Any, Literal

Kind = Literal["EMAIL", "PHONE", "ADDRESS", "NAME"]

PLACEHOLDER = re.compile(r"\[(EMAIL|PHONE|ADDRESS|NAME)_(\d+)\]")

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")

# Grouped numbers ("+44 20 7946 0958", "(555) 123-4567", "+81 3-1234-5678": a group may be a
# single digit, like Tokyo's area code) or a bare run of 10-15 digits. At least
# `_MIN_PHONE_DIGITS` digits are needed overall. The look-arounds keep "ORD-123456",
# "SKU-00012" and parts of longer tokens out.
PHONE_PATTERN = re.compile(
    r"(?<![\w\-+(])"
    r"(?:"
    r"(?:\+\d{1,3}[\s.\-]?)?(?:\(\d{2,4}\)[\s.\-]?)?\d{1,5}(?:[\s.\-]\d{2,8}){1,4}"
    r"|\+?\d{10,15}"
    r")"
    r"(?![\w\-])"
)
_MIN_PHONE_DIGITS = 7
_DATE = re.compile(r"\d{4}-\d{1,2}-\d{1,2}")

_LONG_SUFFIX = (
    r"(?i:street|avenue|road|lane|drive|boulevard|court|place|square|terrace|close|crescent)"
)
_SHORT_SUFFIX = r"(?:St|Rd|Ave|Ln|Dr|Blvd|Way|Ct|Pl|Sq)"
_ADDRESS = re.compile(
    r"\b\d{1,5}[A-Za-z]?\s+(?:[A-Za-z][A-Za-z'\-]*\s+){1,3}"
    rf"(?:{_LONG_SUFFIX}|{_SHORT_SUFFIX})\b\.?"
    r"(?:,?\s+(?i:apt|apartment|suite|unit|flat)\.?\s*#?\s*\w+)?"
)

# "my address is ...", "address: ...", "I live at ...": whatever follows is the address, in any
# country's format. It ends at the end of the sentence or line, or at an earlier placeholder; a
# period after a short form ("St.", "Rd.", "No.") does not end it.
_INTRODUCED_ADDRESS = re.compile(
    r"(?i:\baddress(?:\s+is\b|\s*[:=\-])|\blive\s+at\b)[ \t]*"
    r"([^\s\[][^\n?!\[]{0,199}?)"
    r"(?=(?<!\bSt)(?<!\bRd)(?<!\bNo)(?<!\bAve)(?<!\bApt)(?<!\bDr)\.(?:\s|$)|\s*[\n?!\[]|\s*$)"
)

_NAME_PART = r"[A-Z][a-z]+(?:[-'][A-Z][a-z]+)?"
_INTRODUCED_NAME = re.compile(
    r"(?i:\bmy name is|\bi am|\bi'm|\bthis is|\bname:)\s+"
    rf"({_NAME_PART}(?:\s+{_NAME_PART}){{0,2}})"
)
# Unambiguous introductions also catch names typed in lower case ("my name is jane doe").
_STRONG_INTRO_NAME = re.compile(
    r"(?i)(?:\bmy\s+name\s+is\s+|\bname\s*[:\-]\s*|\bcall\s+me\s+)"
    r"([a-z][a-z'\-]+(?:[ \t]+[a-z][a-z'\-]+)?)"
)
# Sign-offs ("Thanks, Jane Doe", "Regards,\nJane") and "Jane Doe here".
_SIGNED_NAME = re.compile(
    r"(?i:\b(?:regards|thanks|thank\s+you|cheers|sincerely|best\s+wishes|best))"
    r"[,.!]?[ \t]*\n?[ \t]*"
    rf"({_NAME_PART}(?:[ \t]+{_NAME_PART})?)"
)
_NAME_HERE = re.compile(rf"(?:^|(?<=[\n.!?])\s*)({_NAME_PART}(?:[ \t]+{_NAME_PART})?)[ \t]+here\b")
_NAME_PATTERNS = (_INTRODUCED_NAME, _STRONG_INTRO_NAME, _SIGNED_NAME, _NAME_HERE)
# Weak introductions typed in lower case ("this is john smith writing", "i am maria garcia
# lopez"). "i am" / "this is" are also how people describe things ("i am very happy", "this is
# great"), so here a name needs two or three words, none of them an ordinary word.
_WEAK_INTRO_NAME = re.compile(
    r"(?i)(?:\bi\s+am|\bi'm|\bthis\s+is)[ \t]+"
    r"([a-z][a-z'\-]+(?:[ \t]+[a-z][a-z'\-]+){1,2})"
)
_MIN_WEAK_NAME_PARTS = 2
# Words that follow "i am" / "this is" in ordinary sentences. With `_NOT_NAMES` and verbs in
# -ing ("looking", "writing") they keep descriptions from being taken for names. Not -ed / -ly:
# that would miss names like Fred or Emily.
_NOT_WEAK_NAMES = frozenset(
    [
        "able",
        "about",
        "absolutely",
        "actually",
        "afraid",
        "all",
        "almost",
        "also",
        "already",
        "always",
        "angry",
        "annoyed",
        "away",
        "bad",
        "been",
        "best",
        "big",
        "complete",
        "confused",
        "correct",
        "currently",
        "customer",
        "definitely",
        "disappointed",
        "done",
        "excited",
        "extremely",
        "fine",
        "finally",
        "frustrated",
        "furious",
        "glad",
        "happy",
        "interested",
        "just",
        "late",
        "less",
        "likely",
        "more",
        "most",
        "much",
        "never",
        "new",
        "nice",
        "only",
        "out",
        "over",
        "pleased",
        "quite",
        "ready",
        "really",
        "right",
        "sad",
        "same",
        "satisfied",
        "still",
        "super",
        "sure",
        "surprised",
        "terrible",
        "that",
        "this",
        "tired",
        "too",
        "totally",
        "unhappy",
        "upset",
        "very",
        "worried",
        "wrong",
    ]
)
_ORDINARY_ENDING = "ing"
_MIN_ING_WORD = 5  # "going", "trying"; shorter -ing words ("Ming", "King") may be names
# Words that follow those cues but are not names ("call me back", "Thanks! Where is...").
_NOT_NAMES = frozenset(
    {
        "a",
        "again",
        "and",
        "any",
        "anyone",
        "are",
        "asap",
        "at",
        "back",
        "but",
        "bye",
        "can",
        "could",
        "do",
        "does",
        "for",
        "from",
        "good",
        "great",
        "hello",
        "here",
        "hi",
        "how",
        "i",
        "in",
        "is",
        "it",
        "later",
        "madam",
        "my",
        "no",
        "not",
        "now",
        "ok",
        "okay",
        "on",
        "or",
        "order",
        "please",
        "so",
        "someone",
        "sir",
        "thank",
        "thanks",
        "the",
        "to",
        "today",
        "tomorrow",
        "what",
        "when",
        "where",
        "why",
        "will",
        "with",
        "would",
        "yes",
        "your",
    }
)
_MIN_NAME_PART = 2


def _clean_name(candidate: str) -> str | None:
    """Drop trailing ordinary words; None if the candidate starts with one."""
    parts = candidate.split()
    while parts and parts[-1].lower() in _NOT_NAMES:
        parts.pop()
    if not parts or parts[0].lower() in _NOT_NAMES:
        return None
    return " ".join(parts)


def _ordinary(word: str) -> bool:
    word = word.lower()
    return (
        word in _NOT_NAMES
        or word in _NOT_WEAK_NAMES
        or (word.endswith(_ORDINARY_ENDING) and len(word) >= _MIN_ING_WORD)
    )


def _clean_weak_name(candidate: str) -> str | None:
    """A name after "i am" / "this is": two or three words, none of them ordinary."""
    parts = candidate.split()
    while parts and _ordinary(parts[-1]):
        parts.pop()
    if len(parts) < _MIN_WEAK_NAME_PARTS or any(_ordinary(p) for p in parts):
        return None
    return " ".join(parts)


def is_phone(candidate: str) -> bool:
    """True when a `PHONE_PATTERN` match has enough digits and is not a date."""
    digits = sum(c.isdigit() for c in candidate)
    return digits >= _MIN_PHONE_DIGITS and not _DATE.fullmatch(candidate)


class PIIVault:
    """Per-conversation mapping between placeholders and the real values."""

    def __init__(self) -> None:
        self._by_placeholder: dict[str, str] = {}
        self._by_value: dict[tuple[str, str], str] = {}
        self._counters: dict[str, int] = {}
        self._names: list[str] = []

    # --- mapping -----------------------------------------------------------------------------

    def _placeholder(self, kind: Kind, value: str) -> str:
        key = (kind, value.lower() if kind in ("EMAIL", "NAME") else value)
        existing = self._by_value.get(key)
        if existing is not None:
            return existing
        n = self._counters.get(kind, 0) + 1
        self._counters[kind] = n
        placeholder = f"[{kind}_{n}]"
        self._by_placeholder[placeholder] = value
        self._by_value[key] = placeholder
        return placeholder

    def resolve(self, placeholder: str) -> str | None:
        """The real value behind a placeholder, or None if this vault never issued it."""
        return self._by_placeholder.get(placeholder.strip())

    @staticmethod
    def kind_of(placeholder: str) -> Kind | None:
        match = PLACEHOLDER.fullmatch(placeholder.strip())
        return match.group(1) if match else None  # type: ignore[return-value]

    def register_name(self, full_name: str) -> None:
        """Mask this name (and each of its parts) wherever it appears from now on."""
        name = " ".join(full_name.split())
        if not name:
            return
        for candidate in (name, *name.split()):
            if len(candidate) >= _MIN_NAME_PART and candidate.lower() not in (
                n.lower() for n in self._names
            ):
                self._names.append(candidate)
        # longest first, so "Jane Doe" wins over "Jane"
        self._names.sort(key=len, reverse=True)
        self._placeholder("NAME", name)

    # --- masking -----------------------------------------------------------------------------

    def mask(self, text: str) -> str:
        """Replace every detected PII value with its placeholder. Idempotent on masked text."""
        text = _EMAIL.sub(lambda m: self._placeholder("EMAIL", m.group(0)), text)
        text = PHONE_PATTERN.sub(
            lambda m: (
                self._placeholder("PHONE", m.group(0)) if is_phone(m.group(0)) else m.group(0)
            ),
            text,
        )
        text = _INTRODUCED_ADDRESS.sub(
            lambda m: (
                m.group(0)[: m.start(1) - m.start(0)] + self._placeholder("ADDRESS", m.group(1))
            ),
            text,
        )
        text = _ADDRESS.sub(lambda m: self._placeholder("ADDRESS", m.group(0)), text)
        for pattern in _NAME_PATTERNS:
            for match in pattern.finditer(text):
                name = _clean_name(match.group(1))
                if name:
                    self.register_name(name)
        for match in _WEAK_INTRO_NAME.finditer(text):
            name = _clean_weak_name(match.group(1))
            if name:
                self.register_name(name)
        for name in self._names:
            pattern = re.compile(rf"\b{re.escape(name)}\b", re.IGNORECASE)
            if pattern.search(text):
                text = pattern.sub(self._placeholder("NAME", name), text)
        return text

    def unmask(self, text: str) -> str:
        """Put the real values back (only for text going to the customer)."""
        return PLACEHOLDER.sub(lambda m: self._by_placeholder.get(m.group(0), m.group(0)), text)

    # --- persistence (M5 stores this per conversation) ----------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {
            "entries": dict(self._by_placeholder),
            "counters": dict(self._counters),
            "names": list(self._names),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PIIVault":
        vault = cls()
        for placeholder, value in data.get("entries", {}).items():
            kind = cls.kind_of(placeholder)
            if kind is None:
                continue
            vault._by_placeholder[placeholder] = value
            key = (kind, value.lower() if kind in ("EMAIL", "NAME") else value)
            vault._by_value[key] = placeholder
        vault._counters = {str(k): int(v) for k, v in data.get("counters", {}).items()}
        vault._names = [str(n) for n in data.get("names", [])]
        return vault
