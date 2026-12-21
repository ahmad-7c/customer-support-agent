"""Markdown policy -> parent sections, each with small overlapping child chunks.

Ported from DocuMind's parent-child chunker, simplified for short markdown policies:

  - CHILDREN are embedded and searched. They are small so one fact is not diluted by the
    prose around it.
  - PARENTS (the whole heading section) are what the agent reads, so it sees the paragraph a
    fact lives in, not a sliver of it.

Boundaries are always structure the writer put there: a heading, a blank line, a list item,
a sentence end. Sizes decide *when* to stop packing, never *where* to cut, except for a
single sentence longer than a whole child, which is split between words.

Sizes are in characters, not tokens: policies are small and English, and a character budget
needs no tokenizer dependency (DocuMind used tiktoken).
"""

import re
from dataclasses import dataclass

CHILD_MAX_CHARS = 600
CHILD_OVERLAP_CHARS = 150
# A section longer than this is split into several parents, between whole paragraphs.
PARENT_MAX_CHARS = 6000
HEADING_SEPARATOR = " > "

_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(\S.*?)\s*#*\s*$")
_LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
# Sentence end: punctuation followed by whitespace; the lookbehind keeps the punctuation.
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True)
class Chunk:
    source: str
    heading: str
    text: str
    parent_text: str
    ordinal: int


def has_searchable_content(text: str) -> bool:
    """A chunk of pure punctuation or whitespace costs an embedding and answers nothing."""
    return any(ch.isalnum() for ch in text)


@dataclass
class _Section:
    heading_path: list[str]
    lines: list[str]


def _sections(text: str) -> list[_Section]:
    """Split on headings, tracking the heading path (H1 > H2 > H3)."""
    stack: list[tuple[int, str]] = []
    sections: list[_Section] = [_Section([], [])]
    for line in text.splitlines():
        match = _HEADING_RE.match(line)
        if match:
            level = len(match.group(1))
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, match.group(2)))
            sections.append(_Section([title for _, title in stack], []))
        else:
            sections[-1].lines.append(line)
    return sections


def _paragraphs(lines: list[str]) -> list[str]:
    paragraphs: list[str] = []
    buffer: list[str] = []
    for line in [*lines, ""]:
        if line.strip():
            buffer.append(line.rstrip())
        elif buffer:
            paragraphs.append("\n".join(buffer))
            buffer = []
    return [p for p in paragraphs if has_searchable_content(p)]


def _split_long(unit: str, limit: int) -> list[str]:
    """Split a single over-long sentence between words, as the last resort."""
    pieces: list[str] = []
    current = ""
    for word in unit.split():
        while len(word) > limit:
            if current:
                pieces.append(current)
                current = ""
            pieces.append(word[:limit])
            word = word[limit:]
        candidate = f"{current} {word}" if current else word
        if len(candidate) > limit:
            pieces.append(current)
            current = word
        else:
            current = candidate
    if current:
        pieces.append(current)
    return pieces


def _units(paragraph: str) -> list[str]:
    """A paragraph -> sentences, or list items when it is a list."""
    lines = paragraph.split("\n")
    if any(_LIST_ITEM_RE.match(line) for line in lines):
        raw = [line.strip() for line in lines]
    else:
        raw = _SENTENCE_SPLIT_RE.split(" ".join(line.strip() for line in lines))
    units: list[str] = []
    for unit in raw:
        if not has_searchable_content(unit):
            continue
        units.extend(_split_long(unit, CHILD_MAX_CHARS) if len(unit) > CHILD_MAX_CHARS else [unit])
    return units


def _windows(units: list[str], limit: int, overlap: int) -> list[str]:
    """Sliding window over whole units, re-including about `overlap` characters each step.

    Overlap exists so a fact sitting on a boundary still appears whole in at least one child.
    """
    windows: list[str] = []
    start = 0
    while start < len(units):
        end = start
        size = 0
        while end < len(units):
            extra = len(units[end]) + (1 if end > start else 0)
            if end > start and size + extra > limit:
                break
            size += extra
            end += 1
        windows.append(" ".join(units[start:end]))
        if end >= len(units):
            break
        back = end
        carried = 0
        while back - 1 > start and carried + len(units[back - 1]) + 1 <= overlap:
            back -= 1
            carried += len(units[back]) + 1
        start = back if back < end else end
    return windows


def _group_paragraphs(paragraphs: list[str], limit: int) -> list[list[str]]:
    """Pack paragraphs into parents of at most `limit` characters (whole paragraphs)."""
    groups: list[list[str]] = []
    current: list[str] = []
    size = 0
    for paragraph in paragraphs:
        if current and size + len(paragraph) > limit:
            groups.append(current)
            current, size = [], 0
        current.append(paragraph)
        size += len(paragraph) + 2
    if current:
        groups.append(current)
    return groups


def _title_from_source(source: str) -> str:
    return source.rsplit(".", 1)[0].replace("-", " ").replace("_", " ").strip().capitalize()


def chunk_markdown(text: str, source: str) -> list[Chunk]:
    """Chunk one markdown file. Headings alone are not chunks; empty sections are skipped."""
    chunks: list[Chunk] = []
    for section in _sections(text):
        paragraphs = _paragraphs(section.lines)
        if not paragraphs:
            continue
        heading = HEADING_SEPARATOR.join(section.heading_path) or _title_from_source(source)
        for group in _group_paragraphs(paragraphs, PARENT_MAX_CHARS):
            parent_text = "\n\n".join(group)
            units = [unit for paragraph in group for unit in _units(paragraph)]
            for window in _windows(units, CHILD_MAX_CHARS, CHILD_OVERLAP_CHARS):
                chunks.append(Chunk(source, heading, window, parent_text, len(chunks)))
    return chunks
