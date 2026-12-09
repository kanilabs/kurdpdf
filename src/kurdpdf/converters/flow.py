"""The document as a flat list of items (heading, paragraph, list item, table, furniture, line).

DOCX, ODT, RTF, HTML, LaTeX and EPUB all write the same items, so each decides direction, list
bullets and page starts the same way: a paragraph block takes its block's direction, text without
letters (page numbers) follows the text before it, a list item's bullet becomes the format's own.
"""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field

from ..model import Document
from ..text.language import bcp47
from . import _bullet, join_lines, page_parts, table_grid


@dataclass
class Item:
    page: int
    kind: str  # heading, paragraph, list, table, footnote, furniture or line (a page without blocks)
    text: str = ""
    rtl: bool = True
    level: int = 0  # headings: 1-3
    bullet: bool = False  # list item whose bullet character was taken off
    rows: list[list[str]] = field(default_factory=list)  # tables
    first: bool = False  # first item of its page
    lang: str = ""  # BCP 47 tag of the block's language (ckb, fa, ar, en ...), "" when unknown


def direction(text: str) -> bool | None:
    """True for right to left, False for left to right, None when the text has no letters."""
    r = sum(unicodedata.bidirectional(ch) in ("R", "AL") for ch in text)
    left = sum(unicodedata.bidirectional(ch) == "L" for ch in text)
    return None if not r and not left else r >= left


def script_runs(text: str, rtl: bool) -> list[tuple[str, bool]]:
    """Split text where it changes between right-to-left and left-to-right letters.

    Spaces, digits and punctuation stay with the run they are in; leading ones take the
    paragraph direction.
    """
    runs: list[tuple[str, bool]] = []
    current = rtl
    buf = ""
    for ch in text:
        cls = unicodedata.bidirectional(ch)
        strong = True if cls in ("R", "AL") else False if cls == "L" else None
        if strong is not None and strong != current and buf:
            runs.append((buf, current))
            buf = ""
        if strong is not None:
            current = strong
        buf += ch
    if buf:
        runs.append((buf, current))
    return runs


def items(doc: Document, layer: str = "best", furniture: bool = True) -> list[Item]:
    out: list[Item] = []
    last_rtl = True
    for page in doc.pages:
        start = len(out)
        # line languages follow the resolved and text layers, not the raw one
        langs = page.line_languages if layer != "raw" else []
        for block, lines in page_parts(page, layer, furniture):
            if block is not None and block.kind == "table":
                rows = table_grid(block, lines)
                if any(any(cell for cell in row) for row in rows):
                    last_rtl = block.direction == "rtl"
                    out.append(Item(page.number, "table", rtl=last_rtl, rows=rows, lang=bcp47(block.lang)))
                continue
            pieces = (
                [
                    ("line", line.strip(), 0, langs[i] if len(langs) == len(lines) else "")
                    for i, line in enumerate(lines)
                    if line.strip()
                ]
                if block is None
                else [(block.kind, join_lines(lines), block.level, block.lang)]
            )
            for kind, text, level, lang in pieces:
                if not text:
                    continue
                rtl = direction(text)
                if rtl is None:  # page numbers and digits follow the text around them
                    rtl = last_rtl
                elif kind not in ("furniture", "line"):
                    rtl = block.direction == "rtl"
                last_rtl = rtl
                item = Item(page.number, kind, text, rtl, min(max(level, 1), 3) if kind == "heading" else 0)
                item.lang = bcp47(lang)
                if kind == "list":
                    bare = _bullet(text)
                    item.bullet = bare != text.lstrip()
                    item.text = bare
                out.append(item)
        if len(out) > start:
            out[start].first = True
    return out


def rtl_share(found: list[Item]) -> float:
    return sum(i.rtl for i in found) / len(found) if found else 1.0


def main_lang(found: list[Item], rtl: bool) -> str:
    """The document's language: the tag most of the text is in (by characters), else Kurdish for
    right-to-left and English for left-to-right documents."""
    size: dict[str, int] = {}
    for item in found:
        if item.lang and item.rtl == rtl:
            size[item.lang] = size.get(item.lang, 0) + len(item.text) + sum(len(c) for r in item.rows for c in r)
    return max(size, key=size.get) if size else ("ckb" if rtl else "en")
