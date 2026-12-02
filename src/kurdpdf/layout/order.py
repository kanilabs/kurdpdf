"""Reading order from glyph positions: lines, spaces, bidi and joiners (PRD FR-45 to FR-49).

The text layer's order is not trusted. Glyphs are grouped into lines by baseline, ordered left to
right by position, given spaces from gaps, and then put into logical order with an inverse of the
Unicode bidi reordering. Marks are attached to the base glyph they sit on.
"""

from __future__ import annotations

import unicodedata
from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass, field
from statistics import median
from typing import NamedTuple

from ..glyphs.charset import MIRROR, ZWNJ, bidi_class, is_arabic_letter, is_mark, joining
from ..model import Glyph
from .tables import Table, assign

LINE_TOLERANCE = 0.5  # of the font size: baselines closer than this are one line
DUPLICATE_SHIFT = 0.12  # of the font size: the same glyph drawn closer than this is an overdraw
DUPLICATE_WIDTH = 0.1  # share of the advance two copies of the same text may differ by
GUTTER_WIDTH = 1.5  # of the font size: the narrowest empty strip that can separate two columns
GUTTER_ROWS = 0.05  # share of rows that may cross a gutter (a heading over both columns)
GUTTER_EDGE = 0.2  # a gutter lies inside the middle of the text, not this share from either side
COLUMN_ROWS = 3  # each column needs at least this many rows
ALIGNED = 0.5  # columns whose rows share baselines this often stay together (verse in two halves)...
PROSE_WIDTH = 12.0  # ...unless both are prose columns: at least this many font sizes wide,
PROSE_SIMILAR = 0.8  # about as wide as each other (narrower / wider),
PROSE_FULL = 0.4  # justified (this share of each side's rows fills it),
PROSE_GAP = 4.0  # close (font sizes between them)
RHYME = 0.4  # and not rhymed: verse halves end alike this often
CROSS_SLACK = 0.5  # points a glyph must reach into the gutter to cross it
PAGE_WIDTH = 14.0  # font sizes: columns this wide are book pages; any gap, lines that start at one edge
FRAME_ROWS = 2  # a drawn frame holding this many lines is a region of its own (a text box, a page)
FRAME_EDGE = 1.0  # points: glyphs outside a frame may reach this far into it
FRAME_ROW = 0.25  # of the font size: text outside this close to a frame row's baseline is on that row
FRAME_GAP = 0.5  # of the font size: text beside a frame's lines is at least this far away (no word gap)
FRAME_GAP = 0.5  # of the font size: text beside a frame's lines is at least this far away (no word gap)
SPACE_GAP = 0.16  # of the font size: a wider gap between glyphs is a word space
VISUAL_SOURCES = {"atlas", "self", "name"}  # characters that describe the drawing, not the logic
JOINS_LEFT = {"init", "medi"}  # forms that connect to the glyph on their left (the next letter)
JOINS_RIGHT = {"medi", "fina"}  # forms that connect to the glyph on their right (the previous letter)
UNRESOLVED = "�"
MARK_CHARS = "".join(chr(c) for c in range(0x064B, 0x0660)) + "\u0670"


@dataclass(slots=True)
class Item:
    """One visual cluster: a base glyph with its marks, or a space."""

    glyphs: list[Glyph]
    text: str
    form: str = ""
    visual: bool = False  # text came from the glyph outline, so mirrored glyphs need mirroring back
    x0: float = 0.0
    x1: float = 0.0
    kind: str = "N"  # R, L, D (digit), N (neutral), S (space)
    level: int = 0


class Cell(NamedTuple):
    """Where a line sits in a ruled table. ``col`` counts in reading order (from the right in RTL)."""

    table: int
    row: int
    col: int
    rows: int
    cols: int


@dataclass(slots=True)
class Line:
    y: float
    items: list[Item] = field(default_factory=list)  # visual order, left to right
    rtl: bool = True
    text: str = ""  # logical order
    logical: list[Item] = field(default_factory=list)  # items in logical order
    cell: Cell | None = None  # set for lines inside a table cell


def _char_kind(ch: str) -> str:
    cls = bidi_class(ch)
    if cls in ("R", "AL"):
        return "R"
    if cls == "L":
        return "L"
    if cls in ("EN", "AN"):
        return "D"
    if cls == "WS" or ch.isspace():
        return "S"
    return "N"


def _glyph_text(g: Glyph, mark_unresolved: bool) -> str:
    if g.source is None:
        return UNRESOLVED if mark_unresolved else ""
    return g.chars


def drop_overdrawn(glyphs: list[Glyph]) -> list[Glyph]:
    """Drop overdrawn copies (fake bold: the same glyph drawn again a fraction of a point away).

    A copy is the same outline in the same font, or the same resolved text at the same size and
    advance in any font: 030 writes a line twice in place, once in a subset without outlines for its
    glyphs. Different glyphs read as one letter (Traditional Arabic's narrow ا beside a wide ا
    piece) differ in advance.
    """
    kept: list[Glyph] = []
    seen: dict[tuple, list[Glyph]] = {}
    for g in glyphs:
        keys = []
        if g.fingerprint is not None:
            keys.append(("outline", g.fingerprint, g.font_xref))
        if g.source is not None and g.chars.strip():
            keys.append(("text", g.chars, round(g.size * 2)))
        if not keys:
            kept.append(g)
            continue
        # a fraction of the size, and well under the glyph's own width so a row of tatweels survives;
        # marks and glyphs with no advance have no width to bound the shift (KURDISH.pdf's 4× fake-bold
        # damma, and an unread zero-advance mark whose four copies sent its line to OCR)
        width = g.bbox[2] - g.bbox[0]
        near = DUPLICATE_SHIFT * max(g.size, 1.0)
        if width > 0 and not (g.chars and is_mark(g.chars)):
            near = min(near, 0.25 * width)
        if any(
            abs(t.origin[0] - g.origin[0]) <= near
            and abs(t.origin[1] - g.origin[1]) <= near
            and (key[0] == "outline" or abs((t.bbox[2] - t.bbox[0]) - width) <= DUPLICATE_WIDTH * max(width, 1e-6))
            for key in keys
            for t in seen.get(key, ())
        ):
            continue
        for key in keys:
            seen.setdefault(key, []).append(g)
        kept.append(g)
    return kept


def group_lines(glyphs: list[Glyph]) -> list[list[Glyph]]:
    """Visible glyphs grouped by baseline, top to bottom."""
    ordered = sorted(drop_overdrawn([g for g in glyphs if not g.invisible]), key=lambda g: (g.origin[1], g.origin[0]))
    lines: list[list[Glyph]] = []
    base_y = 0.0
    for g in ordered:
        if lines and abs(g.origin[1] - base_y) <= LINE_TOLERANCE * max(g.size, 1.0):
            lines[-1].append(g)
        else:
            lines.append([g])
            base_y = g.origin[1]
    return lines


def _overlap(g: Glyph, item: Item) -> float:
    """Share of the glyph's width that lies over ``item``."""
    width = g.bbox[2] - g.bbox[0]
    if width <= 0:
        return 1.0 if item.x0 <= g.bbox[0] <= item.x1 else 0.0
    return max(0.0, min(g.bbox[2], item.x1) - max(g.bbox[0], item.x0)) / width


def _items(glyphs: list[Glyph], mark_unresolved: bool) -> list[Item]:
    bases: list[Item] = []
    attached: list[Glyph] = []  # marks, and joiners drawn on top of a letter
    blanks: list[Glyph] = []
    for g in glyphs:
        if g.form == "part":  # extra glyphs of a sequence; the first glyph carries the text
            continue
        text = _glyph_text(g, mark_unresolved)
        if g.form == "mark" or (text and is_mark(text)):
            attached.append(g)
        elif g.source == "blank":
            blanks.append(g)
        elif not text:  # unresolved and not marked: keeps its place so the gap is no space
            bases.append(Item([g], "", x0=g.bbox[0], x1=g.bbox[2], kind="N"))
        else:
            kind = "S" if text.isspace() else _char_kind(text[:1])
            bases.append(Item([g], text, g.form, g.source in VISUAL_SOURCES, g.bbox[0], g.bbox[2], kind))
    bases.sort(key=lambda it: (it.x0, it.x1))
    real = [b for b in bases if b.kind != "S"]
    for g in blanks:
        # a blank glyph lying over a letter is a joiner (ZWNJ, ZWJ) that belongs to it; a blank
        # glyph in a gap is a word space, whatever its ToUnicode value says. A filler without a
        # value narrower than a word gap is no space (Halabja-family fonts put one after letters that
        # do not join left, inside words as well)
        host = max(real, key=lambda b: _overlap(g, b), default=None)
        if host is not None and _overlap(g, host) > 0.5:
            if g.chars and unicodedata.category(g.chars[0]) == "Cf" and not host.text.endswith(g.chars):
                host.text += g.chars
        elif g.bbox[2] - g.bbox[0] > (0 if g.chars else SPACE_GAP * max(g.size, 1.0)):
            bases.append(Item([g], " ", x0=g.bbox[0], x1=g.bbox[2], kind="S"))
    bases.sort(key=lambda it: (it.x0, it.x1))
    for m in attached:
        if not real:
            break
        cx = (m.bbox[0] + m.bbox[2]) / 2
        host = next((b for b in real if b.x0 < cx < b.x1), None)
        if host is None:
            host = next((b for b in real if b.x0 - 0.5 <= cx <= b.x1 + 0.5), None)
        if host is None:
            host = min(real, key=lambda b: min(abs(cx - b.x0), abs(cx - b.x1)))
        host.glyphs.append(m)
        host.text += _glyph_text(m, mark_unresolved)
    return bases


def _arabic(item: Item) -> bool:
    return bool(item.text) and is_arabic_letter(item.text[0])


def add_spaces(items: list[Item]) -> list[Item]:
    """Insert word spaces where the gap between neighbours is wide and the letters do not join."""
    out: list[Item] = []
    for item in items:
        if out and item.kind != "S" and out[-1].kind != "S":
            left = out[-1]
            size = max(item.glyphs[0].size, left.glyphs[0].size, 1.0)
            gap = item.x0 - left.x1
            joined = (_arabic(item) and item.form in JOINS_LEFT) or (_arabic(left) and left.form in JOINS_RIGHT)
            if gap > SPACE_GAP * size and not joined:
                out.append(Item([], " ", x0=left.x1, x1=item.x0, kind="S"))
        if item.kind == "S" and out and out[-1].kind == "S":
            continue  # one space is enough
        out.append(item)
    while out and out[0].kind == "S":
        out.pop(0)
    while out and out[-1].kind == "S":
        out.pop()
    return out


def _resolve_kinds(items: list[Item]) -> None:
    """Group digits with the separators between them, and give neutrals their neighbours' direction."""
    n = len(items)
    for i, it in enumerate(items):  # separators inside numbers ("2.5", "1,000") and % or $ next to them
        if it.kind != "N" or not it.text:
            continue
        cls = bidi_class(it.text)
        prev_d = i > 0 and items[i - 1].kind == "D"
        next_d = i + 1 < n and items[i + 1].kind == "D"
        if (cls in ("CS", "ES") and prev_d and next_d) or (cls == "ET" and (prev_d or next_d)):
            it.kind = "D"
    # UBA W7: European digits that follow Latin text are part of it ("Garmian 6 (1), 2019"). A
    # left-to-right run reads left to right, so the text before a number is on its left.
    i = 0
    while i < n:
        if items[i].kind != "D":
            i += 1
            continue
        j = i
        while j < n and items[j].kind == "D":
            j += 1
        european = any(bidi_class(it.text) == "EN" for it in items[i:j])
        if european and _strong(items, i, -1) == "L":
            for it in items[i:j]:
                it.kind = "L"
        i = j


def _strong(items: list[Item], i: int, step: int) -> str | None:
    j = i + step
    while 0 <= j < len(items):
        k = items[j].kind
        if k in ("R", "L"):
            return k
        if k == "D":
            return "R"  # numbers act as right-to-left context for neutrals (UBA N1)
        j += step
    return None


def assign_levels(items: list[Item], rtl: bool) -> None:
    for i, it in enumerate(items):
        if it.kind in ("R", "L", "D"):
            direction = it.kind
        else:
            left, right = _strong(items, i, -1), _strong(items, i, 1)
            direction = left if left is not None and left == right else ("R" if rtl else "L")
        if rtl:
            it.level = 1 if direction == "R" else 2
        elif direction == "R":
            it.level = 1
        elif it.kind == "D":
            it.level = 2 if _strong(items, i, -1) == "R" else 0
        else:
            it.level = 0


def to_logical(items: list[Item]) -> list[Item]:
    """Undo bidi reordering: reverse runs from the lowest odd level up (the inverse of UBA L2)."""
    seq = list(items)
    top = max((it.level for it in seq), default=0)
    for level in range(1, top + 1):
        i = 0
        while i < len(seq):
            if seq[i].level >= level:
                j = i
                while j < len(seq) and seq[j].level >= level:
                    j += 1
                seq[i:j] = seq[i:j][::-1]
                i = j
            else:
                i += 1
    return seq


def _add_joiners(logical: list[Item]) -> None:
    """A dual-joining letter drawn in a non-joining form directly before another letter: the
    producer broke the join on purpose, which Unicode writes as ZWNJ (FR-49)."""
    for it, nxt in zip(logical, logical[1:], strict=False):
        if (
            it.form in ("isol", "fina")
            and _arabic(nxt)
            and it.text
            and "\u200c" not in it.text
            and joining(it.text.rstrip(MARK_CHARS)[-1:] or " ") == "D"
        ):
            it.text += ZWNJ


def join_text(logical: list[Item]) -> str:
    return "".join(
        MIRROR[it.text] if it.visual and it.level % 2 == 1 and it.text in MIRROR else it.text for it in logical
    )


def order_line(glyphs: list[Glyph], mark_unresolved: bool = False) -> Line:
    items = add_spaces(_items(glyphs, mark_unresolved))
    r = sum(len(it.text) for it in items if it.kind == "R")
    left = sum(len(it.text) for it in items if it.kind == "L")
    rtl = r >= left and r > 0
    _resolve_kinds(items)
    assign_levels(items, rtl)
    line = Line(y=glyphs[0].origin[1] if glyphs else 0.0, items=items, rtl=rtl)
    logical = to_logical(items)
    _add_joiners(logical)
    line.logical = logical
    line.text = join_text(logical).strip()
    return line


def _drawn(g: Glyph) -> bool:
    """False for a blank filler glyph (a resolved glyph that writes nothing): it neither splits nor joins columns.

    Word draws tab runs and justified gaps as rows of blank filler glyphs: a running head's leader
    and the gap between the two folios of an imposed sheet cross the gutter between its book pages.
    Spaces count: they keep a strip between words from looking like a gutter. Unresolved glyphs
    count, since they draw something.
    """
    return g.source is None or g.chars != ""


def _inked(g: Glyph) -> bool:
    """True for a glyph that draws ink: only ink makes a row cross the gutter (a space laid over it does not)."""
    return g.source is None or bool(g.chars.strip())


def _gutter(rows: list[list[Glyph]], size: float) -> tuple[float, float] | None:
    """The widest strip in the middle of the text that (almost) no row draws in."""
    rows = [kept for row in rows if (kept := [g for g in row if _drawn(g)])]
    if not rows:
        return None
    lo = min(g.bbox[0] for row in rows for g in row)
    hi = max(g.bbox[2] for row in rows for g in row)
    if hi - lo < 4 * GUTTER_WIDTH * size:
        return None
    covered = [0] * (int(hi - lo) + 2)
    for row in rows:
        hit = set()
        for g in row:
            hit.update(range(int(g.bbox[0] - lo), int(g.bbox[2] - lo) + 1))
        for x in hit:
            covered[x] += 1
    limit = max(1, int(GUTTER_ROWS * len(rows)))
    start, end = int(GUTTER_EDGE * (hi - lo)), int((1 - GUTTER_EDGE) * (hi - lo))
    best, run = None, None
    for x in range(start, end + 1):
        if covered[x] <= limit:
            run = (run[0], x) if run else (x, x)
            if best is None or run[1] - run[0] > best[1] - best[0]:
                best = run
        else:
            run = None
    if best is None or best[1] - best[0] < GUTTER_WIDTH * size:
        return None
    g0, g1 = lo + best[0], lo + best[1] + 1
    # the few rows let into the strip (a wide title letter, a label in a picture) narrow it from
    # the edge they lie nearer, so those rows stay on their side instead of crossing the gutter;
    # a row reaching in from both sides leaves too narrow a strip and still crosses
    t0, t1 = g0, g1
    for row in rows:
        for g in row:
            if _inked(g) and g.bbox[0] < g1 - CROSS_SLACK and g.bbox[2] > g0 + CROSS_SLACK:
                if g.bbox[0] + g.bbox[2] < g0 + g1:
                    t0 = max(t0, g.bbox[2])
                else:
                    t1 = min(t1, g.bbox[0])
    if t1 - t0 >= GUTTER_WIDTH * size:
        return t0, t1
    return g0, g1


def _mostly_rtl(glyphs: list[Glyph]) -> bool:
    return sum(is_arabic_letter(ch) for g in glyphs for ch in g.chars) >= sum(
        ch.isascii() and ch.isalpha() for g in glyphs for ch in g.chars
    )


def _ending(glyphs: list[Glyph], rtl: bool) -> str:
    """The last two letters of a half line in reading order (compared, never output)."""
    letters = []
    for g in sorted(glyphs, key=lambda g: g.bbox[0], reverse=not rtl):
        letters.extend(ch for ch in (g.chars[::-1] if rtl else g.chars) if ch.isalpha())
        if len(letters) >= 2:
            break
    return "".join(letters[:2])


def _prose_columns(rows: list[list[Glyph]], g0: float, g1: float, rtl: bool) -> bool:
    """Two columns of justified prose that happen to share baselines, not verse or a table.

    Verse halves and table columns are kept whole because their rows belong together. Prose
    columns are wide, about equally wide, close together, mostly filled edge to edge, and their
    lines do not rhyme (a ghazal repeats the end of every second half; a masnavi rhymes the two
    halves of each line).
    """
    size = median(g.size for row in rows for g in row) or 1.0
    sides = []
    for left in (True, False):
        spans, edges = [], []
        for row in rows:
            part = [g for g in row if (g.bbox[2] <= g0 if left else g.bbox[0] >= g1)]
            if drawn := [g for g in part if _drawn(g)]:
                spans.append((min(g.bbox[0] for g in part), max(g.bbox[2] for g in part)))
                edges.append((min(g.bbox[0] for g in drawn), max(g.bbox[2] for g in drawn)))
        # the side's edges come from what its rows draw; filler runs (tabs, indents) fill a row
        # out towards an edge but never move it
        x0, x1 = min(a for a, _ in edges), max(b for _, b in edges)
        spans = [(max(a, x0), min(b, x1)) for a, b in spans]
        full = sum(b - a >= 0.92 * (x1 - x0) for a, b in spans) / len(spans)
        start = sum((x1 - b if rtl else a - x0) <= size for a, b in spans) / len(spans)
        sides.append((x0, x1, full, start))
    (lx0, lx1, lfull, lstart), (rx0, rx1, rfull, rstart) = sides
    lw, rw = lx1 - lx0, rx1 - rx0
    if min(lw, rw) < PROSE_WIDTH * size or min(lw, rw) < PROSE_SIMILAR * max(lw, rw):
        return False
    if min(lw, rw) >= PAGE_WIDTH * size:  # two book pages on one sheet: wide margins, text wrapped round boxes
        if min(lstart, rstart) < PROSE_FULL:
            return False
    elif min(lfull, rfull) < PROSE_FULL or rx0 - lx1 > PROSE_GAP * size:
        return False
    pairs = []
    for row in rows:
        left = [g for g in row if g.bbox[2] <= g0]
        right = [g for g in row if g.bbox[0] >= g1]
        if left and right:
            first, last = (right, left) if rtl else (left, right)
            pairs.append((_ending(first, rtl), _ending(last, rtl)))
    if not pairs:
        return True
    ends = Counter(b for _, b in pairs if b)
    ghazal = ends.most_common(1)[0][1] / len(pairs) if ends else 0.0
    masnavi = sum(bool(a) and a == b for a, b in pairs) / len(pairs)
    return ghazal < RHYME and masnavi < RHYME


def split_columns(glyphs: list[Glyph]) -> list[list[Glyph]]:
    """Visible glyphs as regions in reading order: columns split at a gutter, rows across it.

    Columns with their own baselines are split (two book pages on one sheet). When rows on both
    sides share baselines the page is kept whole (verse in two halves, unruled tables), unless
    both sides are justified prose columns (:func:`_prose_columns`).
    """
    rows = group_lines(glyphs)
    flat = [g for row in rows for g in row]
    if len(rows) < 2 * COLUMN_ROWS:
        return [flat] if flat else []
    gutter = _gutter(rows, median(g.size for g in flat) or 1.0)
    if gutter is None:
        return [flat]
    g0, g1 = gutter
    left_rows = right_rows = both = 0
    for row in rows:
        has_l = any(_drawn(g) and g.bbox[2] <= g0 for g in row)
        has_r = any(_drawn(g) and g.bbox[0] >= g1 for g in row)
        left_rows += has_l
        right_rows += has_r
        both += has_l and has_r
    if min(left_rows, right_rows) < COLUMN_ROWS:
        return [flat]
    rtl = _mostly_rtl(flat)
    if both > ALIGNED * min(left_rows, right_rows) and not _prose_columns(rows, g0, g1, rtl):
        return [flat]
    regions: list[list[Glyph]] = []
    left: list[Glyph] = []
    right: list[Glyph] = []

    def flush() -> None:
        for side in (right, left) if rtl else (left, right):
            if side:
                regions.append(list(side))
                side.clear()

    for row in rows:
        # a row across the gutter; a glyph that only touches its edge (the one that bounds it) is no crossing
        if any(_inked(g) and g.bbox[0] < g1 - CROSS_SLACK and g.bbox[2] > g0 + CROSS_SLACK for g in row):
            flush()
            regions.append(row)
            continue
        for g in row:  # a blank over the gutter goes with the side its middle is on
            (left if (g.bbox[2] <= g0 if _inked(g) else g.bbox[0] + g.bbox[2] < g0 + g1) else right).append(g)
    flush()
    return regions


def _table_lines(table: Table, index: int, mark_unresolved: bool) -> list[Line]:
    """A table's lines row by row, cells in reading order, each line tagged with its cell."""
    rtl = _mostly_rtl([g for gs in table.cells.values() for g in gs])
    out = []
    for r in range(table.rows):
        for k, c in enumerate(reversed(range(table.cols)) if rtl else range(table.cols)):
            for row in group_lines(table.cells.get((r, c), [])):
                line = order_line(row, mark_unresolved)
                line.cell = Cell(index, r, k, table.rows, table.cols)
                out.append(line)
    return out


def _x_range(line: Line) -> tuple[float, float]:
    boxes = [g.bbox for it in line.items for g in it.glyphs]
    return (min(b[0] for b in boxes), max(b[2] for b in boxes)) if boxes else (0.0, 0.0)


def _insert_at(lines: list[Line], bbox: tuple[float, float, float, float]) -> int:
    """Index for a table in the reading order: before the first line below it in its column."""

    def beside(line: Line) -> bool:
        x0, x1 = _x_range(line)
        return line.cell is None and x0 < bbox[2] and x1 > bbox[0]

    for i, line in enumerate(lines):
        if beside(line) and line.y > bbox[1]:
            return i
    above = [i for i, line in enumerate(lines) if beside(line) and line.y <= bbox[1]]
    return above[-1] + 1 if above else len(lines)


def _inside(g: Glyph, box: tuple[float, float, float, float]) -> bool:
    cx, cy = (g.bbox[0] + g.bbox[2]) / 2, (g.bbox[1] + g.bbox[3]) / 2
    return box[0] <= cx <= box[2] and box[1] <= cy <= box[3]


def _contains(outer: tuple[float, ...], inner: tuple[float, ...]) -> bool:
    return outer[0] <= inner[0] and outer[1] <= inner[1] and outer[2] >= inner[2] and outer[3] >= inner[3]


def _frames(glyphs: list[Glyph], frames) -> list[tuple[tuple[float, float, float, float], list[Glyph]]]:
    """The outermost drawn frames that hold whole lines, each with its glyphs.

    A frame is a text box or an imposed page only when it holds ``FRAME_ROWS`` lines, no glyph
    outside it reaches into it, no text outside continues its lines (``FRAME_GAP``) and most of its
    rows are on no line outside it (``FRAME_ROW``): a shaded word, a box behind part of a
    paragraph and the framed columns of a table are no regions.
    """
    found = []
    for box in frames:
        inner = [g for g in glyphs if _inside(g, box)]
        rows = [row for row in group_lines(inner) if any("".join(g.chars).strip() for g in row)]
        if len(inner) == len(glyphs) or len(rows) < FRAME_ROWS:  # rows of spaces alone do not count
            continue
        x0, y0, x1, y1 = box[0] + FRAME_EDGE, box[1] + FRAME_EDGE, box[2] - FRAME_EDGE, box[3] - FRAME_EDGE
        outside = [g for g in glyphs if not _inside(g, box)]
        if any(g.bbox[0] < x1 and g.bbox[2] > x0 and g.bbox[1] < y1 and g.bbox[3] > y0 for g in outside):
            continue
        spans = [
            (
                min(g.bbox[0] for g in row) - FRAME_GAP * row[0].size,
                min(g.bbox[1] for g in row),
                max(g.bbox[2] for g in row) + FRAME_GAP * row[0].size,
                max(g.bbox[3] for g in row),
            )
            for row in rows
        ]
        if any(
            g.bbox[0] < r and g.bbox[2] > a and g.bbox[1] < b and g.bbox[3] > t for g in outside for a, t, r, b in spans
        ):
            continue
        bases = sorted(g.origin[1] for g in outside if "".join(g.chars).strip())
        shared = 0
        for row in rows:  # rows that go on outside the frame: a framed table column or page, not a box
            base, near = median(g.origin[1] for g in row), FRAME_ROW * row[0].size
            at = bisect_left(bases, base - near)
            shared += at < len(bases) and bases[at] <= base + near
        if shared >= ALIGNED * len(rows):
            continue
        found.append((tuple(box), inner))
    found.sort(key=lambda f: -(f[0][2] - f[0][0]) * (f[0][3] - f[0][1]))
    kept: list[tuple[tuple[float, float, float, float], list[Glyph]]] = []
    for box, inner in found:  # nested frames are ordered inside the outer one; overlaps keep the larger
        if not any(k[0] < box[2] and k[2] > box[0] and k[1] < box[3] and k[3] > box[1] for k, _ in kept):
            kept.append((box, inner))
    return kept


def _order_region(glyphs: list[Glyph], frames, mark_unresolved: bool) -> list[Line]:
    """Lines of a region: columns of the glyphs outside its frames, each frame's lines (ordered the
    same way) put before the first line below the frame in its column (a sidebar after the text
    beside it), frames side by side in reading order."""
    regions = _frames(glyphs, frames) if frames else []
    taken = {id(g) for _, inner in regions for g in inner}
    rest = [g for g in glyphs if id(g) not in taken]
    lines = [order_line(g, mark_unresolved) for region in split_columns(rest) for g in group_lines(region)]
    rtl = _mostly_rtl(glyphs)
    for box, inner in sorted(regions, key=lambda f: (f[0][1], -f[0][2] if rtl else f[0][0])):
        sub = _order_region(inner, [f for f in frames if f != box and _contains(box, f)], mark_unresolved)
        at = _insert_at(lines, (box[0], box[3], box[2], box[3]))
        lines[at:at] = sub
    return lines


def order_page(glyphs: list[Glyph], mark_unresolved: bool = False, grids=(), frames=()) -> list[Line]:
    """Lines in reading order. ``grids`` are ruled table grids (``tables.find_grids``) on the page,
    ``frames`` drawn rectangles (``tables.find_frames``) that may hold text boxes or imposed pages."""
    rest, tables = assign([g for g in glyphs if not g.invisible], grids) if grids else (glyphs, [])
    lines = _order_region(rest, [tuple(f) for f in frames], mark_unresolved)
    for index, table in enumerate(sorted(tables, key=lambda t: t.bbox[1])):
        at = _insert_at(lines, table.bbox)
        lines[at:at] = _table_lines(table, index, mark_unresolved)
    return lines
