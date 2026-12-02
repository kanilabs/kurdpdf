"""Brackets turned round in right-to-left lines, as a reader's choice.

Many Kurdish books set brackets the other way round: the bracket that opens a phrase (on its
right, read first) is the code point Unicode calls the closing one, so the text shows ``)یوسف(``
where the page reads (یوسف) in standard order. Guillemets mirror the same way
(``»دنیای ایرانی«``). Neither way is wrong in the PDF, so KurdPDF keeps the brackets as written
and turns them round only when asked: the orthography rule ``swap-brackets`` for the text layer, or
:func:`swap_document` for one export (the web page's Brackets setting).
"""

from __future__ import annotations

import unicodedata
from dataclasses import replace

from ..model import Document

PAIRS = "()[]{}«»‹›"  # guillemets mirror in right-to-left text like brackets
_SWAP = str.maketrans(PAIRS, ")(][}{»«›‹")


def rtl_line(line: str) -> bool:
    """True when the line's first letter is written right to left (Arabic script, Hebrew)."""
    for ch in line:
        if ch.isalpha():
            return unicodedata.bidirectional(ch) in ("R", "AL")
    return False


def swap_brackets(text: str) -> str:
    """``text`` with ( ) [ ] { } « » ‹ › turned round in every right-to-left line; other lines unchanged.
    Every bracket of such a line turns, Latin ones too, so a pair always stays a pair."""
    if not any(ch in PAIRS for ch in text):
        return text
    return "\n".join(line.translate(_SWAP) if rtl_line(line) else line for line in text.split("\n"))


def swap_document(doc: Document) -> Document:
    """A copy of ``doc`` whose layers have their brackets turned round (``swap_brackets``); line and
    character counts stay the same, so blocks and orthography fixes still line up."""
    pages = [
        replace(
            page,
            raw=swap_brackets(page.raw) if page.raw else page.raw,
            resolved=swap_brackets(page.resolved) if page.resolved else page.resolved,
            text=swap_brackets(page.text) if page.text else page.text,
        )
        for page in doc.pages
    ]
    return replace(doc, pages=pages)
