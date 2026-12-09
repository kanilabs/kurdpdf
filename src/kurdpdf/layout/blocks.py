"""Page structure from line geometry: paragraphs, headings, lists and furniture (FR-49, S-9).

Blocks never change text. They only group the lines of the resolved layer (and so of the text
layer, which has the same lines) and give each group a role. Rules:

* a new block starts at a vertical gap, a change of font size or direction, a list marker, an
  indented first line, or after a short line that ends a paragraph of full lines;
* a block is a heading when its font size is clearly above the document's body size;
* furniture is found across pages: page numbers and lines repeated in the top or bottom margin,
  and lines repeated anywhere on most pages (a site address as a watermark). Margin lines that
  repeat with small differences (a misread letter, a chapter number) are matched by their
  letter shapes without dots (``_shape_key``) and ``difflib`` similarity;
* footnotes are the smaller lines under a short rule drawn in the lower part of the page
  (``tables.find_rules``), each note a block of its own when it starts with a note number.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from difflib import SequenceMatcher
from statistics import median

from ..model import Block, Page
from ..text.language import commonest
from .order import Cell, Line

GAP = 1.6  # a line gap above this many typical line pitches starts a block
SIZE_STEP = 1.15  # a size change above this ratio starts a block; headings are this much above body
SHORT = 0.15  # a line ending this share of the column width early ends its paragraph
INDENT = 0.04  # a first line set in by this share of the column width starts a paragraph
HEADING_MAX_LINES = 3
HEADING_MAX_CHARS = 200
MARGIN = 0.12  # top and bottom share of the page height where headers and footers live
WATERMARK_SHARE = 0.5
SIMILAR = 0.85  # difflib ratio of shape keys at which two margin lines are one running head
SIMILAR_MAX_CHARS = 50  # longer margin lines are text, not running heads
AWAY_SHARE = 1 / 3  # a running head's text found outside the margins at most this often
FOOT_SIZE = 0.9  # footnotes are set at most this share of the body size (corpus: 0.66-0.83)
FOOT_LINES = 0.5  # lines under a separator are footnotes only when they are fewer than this share (corpus: up to 0.39)
RULE_GAP = 1.0  # points a line's ink may reach above the rule it sits under

# Decorative bullets of symbol fonts (phase 39) count too; signs that carry meaning (✓ ✗ ☑ ☒) do not.
BULLETS = "•·▪●○■□◦‣⁃–—-*❑❒❖➢◆◇⬥⬧⧫⇨◻❍"
# Items lettered in abjad order (أ- ب- ت- ج- د- ه- و- ...): one letter, then - or ), then a space.
_LETTERS = "أابپتجچحخدذرزسشصضطظعغفقکكگلمنهویي"
_LIST = re.compile(
    rf"^\s*(?:[{re.escape(BULLETS)}]\s|\(?\d{{1,3}}[.)\-٫،]\s?\S|\d{{1,3}}/\s+[^\d\s]"
    rf"|[\(\[]\d{{1,3}}[\)\]]\s|[{_LETTERS}]\s?[-–)]\s+\S)"
)
_DIGITS = re.compile(r"\d+")
# a footnote that starts with its number: (1) 1- 1. ¹ [1] 1 text
_NOTE = re.compile(r"^\W{0,2}(?:\d{1,3}|[¹²³⁰-⁹]{1,3})(?:\s*[.)\]\-:–]|\s)")
_NOTE_START = re.compile(_NOTE.pattern + r"|^\s*[*†‡]")  # what the first note under a rule starts with
_PAGE_LABEL = re.compile(r"^\W*(?:page|pg|p|ل|لاپەڕە|لاپه‌ڕه|صفحة|صفحه)\.?\s*\d{1,4}\W*$", re.IGNORECASE)
# letters that differ only by dots or a small mark share one shape: a key for matching lines that
# repeat with one misread letter. Matching only; text is never changed.
# each group reads as its first letter: the dotless tooth, then the Sorani letters by their bare shape
_SHAPE_GROUPS = "ٮبپتثنیيئىێ حجچخ دذ رزژڕ سش صض طظ عغ فقڤ کكگ لڵ وۆؤ هەةھ اآأإ"
_SHAPES = str.maketrans({ch: group[0] for group in _SHAPE_GROUPS.split() for ch in group[1:]})
_NOT_LETTER = re.compile(r"[\W\d_]+")
_SPACES = re.compile(r"\s+")


@dataclass(slots=True)
class LineBox:
    """Geometry of one non-empty text line, in page coordinates."""

    text: str
    y: float
    x0: float
    x1: float
    top: float
    bottom: float
    size: float
    rtl: bool
    furniture: str = ""
    cell: Cell | None = None
    rule: tuple[float, float, float] | None = None  # the lowest separator rule above the line (x0, x1, y)
    footnote: bool = False


def line_boxes(lines: list[Line]) -> list[LineBox]:
    """One box per line that has text, in the same order as ``Page.resolved``."""
    out = []
    for line in lines:
        if not line.text:
            continue
        every = [g for it in line.items for g in it.glyphs]
        glyphs = [g for g in every if not g.invisible] or every
        if not glyphs:  # never drop a line of text: it would put the layers out of step
            out.append(LineBox(line.text, line.y, 0.0, 0.0, line.y, line.y, 0.0, line.rtl, cell=line.cell))
            continue
        out.append(
            LineBox(
                text=line.text,
                y=line.y,
                x0=min(g.bbox[0] for g in glyphs),
                x1=max(g.bbox[2] for g in glyphs),
                top=min(g.bbox[1] for g in glyphs),
                bottom=max(g.bbox[3] for g in glyphs),
                size=round(median(g.size for g in glyphs), 2),
                rtl=line.rtl,
                cell=line.cell,
            )
        )
    return out


def attach_rules(boxes: list[LineBox], rules: list[tuple[float, float, float]]) -> None:
    """Give each line outside tables the lowest separator rule (``tables.find_rules``) above it."""
    for b in boxes:
        if b.cell is None and b.bottom > b.top:
            above = [r for r in rules if r[2] <= b.top + RULE_GAP]
            b.rule = max(above, key=lambda r: r[2]) if above else None


def is_list_item(text: str) -> bool:
    return bool(_LIST.match(text))


def _key(text: str) -> str:
    return _SPACES.sub(" ", _DIGITS.sub("#", text)).strip()


def _page_number(key: str) -> bool:
    return "#" in key and not any(ch.isalpha() for ch in key) and len(key) <= 12


def _shape_key(text: str) -> str:
    return _NOT_LETTER.sub("", text).translate(_SHAPES)


def _similar_heads(pages: list[tuple[Page, list[LineBox]]], edges: dict[int, list[LineBox]], repeat: int) -> None:
    """Mark margin lines that repeat on ``repeat`` pages or more with small differences.

    Lines are clustered greedily by the ``difflib`` ratio of their shape keys; a cluster is a
    running head unless its text also turns up away from the margins (``AWAY_SHARE``), and lines
    set larger than the body (chapter titles at the top of a page) never join one."""
    body = body_size(pages)
    clusters: list[tuple[str, list[tuple[int, LineBox]]]] = []
    for page, _ in pages:
        for b in edges[page.number]:
            key = _shape_key(b.text)
            if b.furniture or len(key) < 2 or len(b.text) > SIMILAR_MAX_CHARS or (body and b.size > SIZE_STEP * body):
                continue
            for head, members in clusters:
                m = SequenceMatcher(None, head, key, autojunk=False)
                if m.real_quick_ratio() >= SIMILAR and m.quick_ratio() >= SIMILAR and m.ratio() >= SIMILAR:
                    members.append((page.number, b))
                    break
            else:
                clusters.append((key, [(page.number, b)]))
    found = [(head, members) for head, members in clusters if len({n for n, _ in members}) >= repeat]
    if not found:
        return
    away: Counter[str] = Counter()
    for page, boxes in pages:
        margin = {id(b) for b in edges[page.number]}
        for b in boxes:
            if id(b) in margin or b.cell is not None:
                continue
            key = _shape_key(b.text)
            for head, _ in found:
                if len(key) >= 2 and SequenceMatcher(None, head, key, autojunk=False).ratio() >= SIMILAR:
                    away[head] += 1
    for head, members in found:
        if away[head] <= AWAY_SHARE * len(members):
            for _, b in members:
                b.furniture = "header-footer"


def mark_furniture(pages: list[tuple[Page, list[LineBox]]]) -> None:
    """Find page numbers, running headers/footers and watermarks across the pages."""
    edges: dict[int, list[LineBox]] = {}
    margin_keys: Counter[str] = Counter()
    any_keys: Counter[str] = Counter()
    for page, boxes in pages:
        top, bottom = page.height * MARGIN, page.height * (1 - MARGIN)
        flow = [b for b in boxes if b.cell is None and not b.footnote]  # table cells are never furniture
        edges[page.number] = [b for b in flow if b.bottom <= top or b.top >= bottom]
        margin_keys.update({_key(b.text) for b in edges[page.number]})
        any_keys.update({_key(b.text) for b in flow})
    n = len(pages)
    repeat = 2 if n <= 4 else 3
    for page, _ in pages:
        for b in edges[page.number]:
            key = _key(b.text)
            if _page_number(key):
                b.furniture = "page-number"
            elif margin_keys[key] >= repeat:
                b.furniture = "header-footer"
    _similar_heads(pages, edges, repeat)
    if n < 3:
        return
    for _, boxes in pages:
        for b in boxes:
            key = _key(b.text)
            if b.cell is None and not b.furniture and not b.footnote and len(key) > 1:
                if any_keys[key] >= max(3, WATERMARK_SHARE * n):
                    b.furniture = "repeated"


def _breaks(prev: LineBox, cur: LineBox, pitch: float, col: tuple[float, float]) -> bool:
    if prev.cell or cur.cell:  # a table is one block
        return prev.cell is None or cur.cell is None or prev.cell.table != cur.cell.table
    if prev.furniture or cur.furniture or prev.rtl != cur.rtl or prev.footnote != cur.footnote:
        return True
    if cur.footnote and _NOTE.match(cur.text):
        return True
    if max(prev.size, cur.size) > SIZE_STEP * min(prev.size, cur.size):
        return True
    step = cur.y - prev.y
    if step <= 0 or (pitch and step > GAP * pitch):
        return True  # a jump upwards is a new column or a new region
    if is_list_item(cur.text):
        return True
    width = col[1] - col[0]
    if width <= 0:
        return False
    if cur.rtl:  # a paragraph ends on its left in RTL, its first line is set in on the right
        prev_short, cur_short = prev.x0 - col[0] > SHORT * width, cur.x0 - col[0] > SHORT * width
        indented = col[1] - cur.x1 > INDENT * width and col[1] - prev.x1 <= INDENT * width
    else:
        prev_short, cur_short = col[1] - prev.x1 > SHORT * width, col[1] - cur.x1 > SHORT * width
        indented = cur.x0 - col[0] > INDENT * width and prev.x0 - col[0] <= INDENT * width
    return (prev_short and not cur_short) or (indented and not cur_short)


def _pitch(boxes: list[LineBox]) -> float:
    steps = [
        b.y - a.y
        for a, b in zip(boxes, boxes[1:], strict=False)
        if b.y > a.y and max(a.size, b.size) <= SIZE_STEP * min(a.size, b.size)
    ]
    return median(steps) if steps else 0.0


def page_blocks(boxes: list[LineBox]) -> list[Block]:
    body = [b for b in boxes if not b.furniture and b.cell is None] or boxes
    col = (min(b.x0 for b in body), max(b.x1 for b in body)) if body else (0.0, 0.0)
    pitch = _pitch(body)
    groups: list[list[int]] = []
    for i, box in enumerate(boxes):
        if not groups or _breaks(boxes[i - 1], box, pitch, col):
            groups.append([i])
        else:
            groups[-1].append(i)
    out = []
    for idx in groups:
        members = [boxes[i] for i in idx]
        first = members[0]
        if first.cell is not None:
            out.append(_table_block(idx, members))
            continue
        kind = (
            "furniture"
            if first.furniture
            else "footnote"
            if first.footnote
            else "list"
            if is_list_item(first.text)
            else "paragraph"
        )
        out.append(
            Block(
                kind=kind,
                start=idx[0],
                end=idx[-1] + 1,
                direction="rtl" if first.rtl else "ltr",
                size=round(median(b.size for b in members), 2),
                bbox=(
                    round(min(b.x0 for b in members), 2),
                    round(min(b.top for b in members), 2),
                    round(max(b.x1 for b in members), 2),
                    round(max(b.bottom for b in members), 2),
                ),
                furniture=first.furniture,
            )
        )
    return out


def _bbox(members: list[LineBox]) -> tuple[float, float, float, float]:
    return (
        round(min(b.x0 for b in members), 2),
        round(min(b.top for b in members), 2),
        round(max(b.x1 for b in members), 2),
        round(max(b.bottom for b in members), 2),
    )


def _table_block(idx: list[int], members: list[LineBox]) -> Block:
    cells: list[tuple[int, int, int, int]] = []
    for i, b in zip(idx, members, strict=True):
        if cells and (cells[-1][0], cells[-1][1]) == (b.cell.row, b.cell.col):
            cells[-1] = (*cells[-1][:3], i + 1)
        else:
            cells.append((b.cell.row, b.cell.col, i, i + 1))
    rtl = sum(b.rtl for b in members) * 2 >= len(members)
    return Block(
        kind="table",
        start=idx[0],
        end=idx[-1] + 1,
        direction="rtl" if rtl else "ltr",
        size=round(median(b.size for b in members), 2),
        bbox=_bbox(members),
        rows=members[0].cell.rows,
        cols=members[0].cell.cols,
        cells=cells,
    )


def body_size(pages: list[tuple[Page, list[LineBox]]]) -> float:
    sizes: Counter[float] = Counter()
    for _, boxes in pages:
        for b in boxes:
            if not b.furniture:
                sizes[b.size] += len(b.text)
    return sizes.most_common(1)[0][0] if sizes else 0.0


def mark_headings(pages: list[tuple[Page, list[LineBox]]]) -> None:
    body = body_size(pages)
    if not body:
        return
    found = []
    for page, boxes in pages:
        for block in page.blocks:
            chars = sum(len(b.text) for b in boxes[block.start : block.end])
            if (
                block.kind == "paragraph"
                and block.size >= SIZE_STEP * body
                and block.end - block.start <= HEADING_MAX_LINES
                and chars <= HEADING_MAX_CHARS
            ):
                found.append(block)
    ranks = sorted({round(b.size * 2) / 2 for b in found}, reverse=True)
    for block in found:
        block.kind = "heading"
        block.level = min(ranks.index(round(block.size * 2) / 2) + 1, 3)


def _page_label(text: str) -> bool:
    return _page_number(_key(text)) or bool(_PAGE_LABEL.match(text.strip()))


def mark_footnotes(pages: list[tuple[Page, list[LineBox]]]) -> None:
    """Lines under a footnote separator: the lowest rule of a page with text above it, inside the
    text's width, whose lines below are fewer than ``FOOT_LINES`` of the page's and set at most
    ``FOOT_SIZE`` of the body size (a rule under a heading or above a table has body text below),
    and whose first line below starts with a note marker (a number or an asterisk): colophons, contents
    lines and exercises under a rule are no notes. Page numbers and labels ("Page 12") never are."""
    body = body_size(pages)
    if not body:
        return
    for _, boxes in pages:
        flow = [b for b in boxes if b.cell is None and b.bottom > b.top and not _page_label(b.text)]
        if not flow:
            continue
        left, right = min(b.x0 for b in flow), max(b.x1 for b in flow)
        for rule in sorted({b.rule for b in flow if b.rule}, key=lambda r: -r[2]):
            x0, x1, y = rule
            slack = median(b.size for b in flow)
            if x0 < left - slack or x1 > right + slack:
                continue
            below = [b for b in flow if b.top >= y - RULE_GAP]
            if not below or len(below) == len(flow) or len(below) >= FOOT_LINES * len(flow):
                continue
            if median(b.size for b in below) > FOOT_SIZE * body:
                continue
            if not _NOTE_START.match(min(below, key=lambda b: b.top).text.strip()):
                break
            for b in below:
                if b.size <= FOOT_SIZE * body:
                    b.footnote = True
            break


def structure(pages: list[tuple[Page, list[LineBox]]]) -> None:
    """Set ``Page.blocks`` for every page that has resolved lines."""
    mark_footnotes(pages)  # first: notes that repeat from page to page are no running footers
    mark_furniture(pages)
    for page, boxes in pages:
        page.blocks = page_blocks(boxes)
        if page.line_languages:
            for block in page.blocks:
                block.lang = commonest(page.line_languages[block.start : block.end])
    mark_headings(pages)
