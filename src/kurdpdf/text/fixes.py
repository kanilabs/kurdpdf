"""The orthography's changes as single fixes a reader can apply or keep out one by one.

The ``text`` layer is the ``resolved`` layer after the zimankit rules (``text/orthography.py``),
line for line. :func:`find_fixes` compares the two layers word by word and gives each run of changed
words as a :class:`Fix`; :func:`apply_fixes` builds a document whose ``text`` layer is the resolved
text with only the chosen fixes, so every export writes what the reader accepted. Applying none
gives the resolved text, applying all gives the text layer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from difflib import SequenceMatcher

from ..model import Document

_TOKEN = re.compile(r"\S+|\s+")


@dataclass(frozen=True, slots=True)
class Fix:
    page: int  # index into Document.pages
    line: int
    start: int  # code points into the resolved line
    end: int
    before: str
    after: str

    def to_dict(self, line_text: str) -> dict:
        """JSON form; ``start``/``end`` count UTF-16 units, as browser strings do."""
        return {
            "page": self.page,
            "line": self.line,
            "start": _utf16(line_text[: self.start]),
            "end": _utf16(line_text[: self.end]),
            "before": self.before,
            "after": self.after,
        }


def _utf16(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def line_fixes(page: int, line: int, before: str, after: str) -> list[Fix]:
    """The changed word runs of one line."""
    if before == after:
        return []
    a, b = _TOKEN.findall(before), _TOKEN.findall(after)
    offsets = [0]
    for token in a:
        offsets.append(offsets[-1] + len(token))
    out = []
    for op, i1, i2, j1, j2 in SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if op != "equal":
            start, end = offsets[i1], offsets[i2]
            out.append(Fix(page, line, start, end, before[start:end], "".join(b[j1:j2])))
    return out


def find_fixes(doc: Document) -> list[Fix]:
    """Every fix of the document in page and line order.

    Pages without both layers, or whose layers differ in line count (the rules keep lines, so this
    would be a bug), give none: their reviewed text is the resolved text.
    """
    out = []
    for i, page in enumerate(doc.pages):
        if page.text is None or page.resolved is None:
            continue
        old, new = page.resolved.split("\n"), page.text.split("\n")
        if len(old) != len(new):
            continue
        for n, (a, b) in enumerate(zip(old, new, strict=True)):
            out.extend(line_fixes(i, n, a, b))
    return out


def fixes_json(doc: Document, fixes: list[Fix]) -> list[dict]:
    lines = {i: p.resolved.split("\n") for i, p in enumerate(doc.pages) if p.resolved is not None}
    return [f.to_dict(lines[f.page][f.line]) for f in fixes]


def apply_fixes(doc: Document, fixes: list[Fix], accepted: set[int]) -> Document:
    """A copy of ``doc`` whose text layer is the resolved text with the fixes at ``accepted``
    (indexes into ``fixes``); pages without a resolved layer keep no text layer."""
    chosen: dict[int, dict[int, list[Fix]]] = {}
    for n in sorted(accepted):
        f = fixes[n]
        chosen.setdefault(f.page, {}).setdefault(f.line, []).append(f)
    pages = []
    for i, page in enumerate(doc.pages):
        if page.resolved is None:
            pages.append(replace(page, text=None))
            continue
        lines = page.resolved.split("\n")
        for n, line_fixes_ in chosen.get(i, {}).items():
            text = lines[n]
            for f in sorted(line_fixes_, key=lambda f: f.start, reverse=True):
                text = text[: f.start] + f.after + text[f.end :]
            lines[n] = text
        pages.append(replace(page, text="\n".join(lines)))
    return replace(doc, pages=pages)
