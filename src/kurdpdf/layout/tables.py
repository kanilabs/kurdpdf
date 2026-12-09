"""Ruled tables (phase 9): cell grids from the PDF's drawn lines, filled with resolved glyphs.

PyMuPDF finds the grid (``find_tables`` with the ``lines`` strategy reads only the vector lines
and rectangles, which is PDF structure); its own text is never used. Every glyph whose centre
lies in a cell belongs to that cell. A grid only becomes a table when its content looks like one:

* page frames and image borders that reach the page edge are not tables;
* rows and columns without a glyph are dropped (thin border strips make empty columns);
* double rules and merged cells give rows different column indices, so columns are rebuilt from
  positions: the row with the most filled cells sets them and every cell joins the column under
  its centre;
* at least two rows and two columns remain, at least ``MIN_FILLED`` cells hold text, and at least
  ``FILLED_SHARE`` of the cells do (a box around one paragraph is not a table).

Rotated pages are left alone: their glyphs are mapped to upright coordinates and the grid is not.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..model import Glyph

EDGE = 1.0  # points: a grid this close to the page edge is a frame
MIN_FILLED = 3
FILLED_SHARE = 0.5
FRAME_MIN = 24.0  # points: smaller rectangles box a word or a mark, not a text frame
RULE_MIN, RULE_MAX = 0.1, 0.45  # share of the page width a footnote separator spans (corpus: 0.17-0.36)
RULE_THICK = 2.0  # points: thicker bars are boxes, not rules
RULE_SLOPE = 0.5  # points of rise allowed along a stroked rule
RULE_TOP = 0.5  # footnote separators are looked for in the lower half of the page (corpus: from 0.54)


@dataclass(slots=True)
class Table:
    bbox: tuple[float, float, float, float]
    rows: int
    cols: int
    cells: dict[tuple[int, int], list[Glyph]] = field(default_factory=dict)  # (row, col) -> glyphs, filled only


def find_grids(page) -> list[tuple[tuple[float, float, float, float], list[list[tuple | None]]]]:
    """(bbox, rows of cell boxes or None for merged cells) for each ruled grid on a PyMuPDF page."""
    if page.rotation or not page.get_drawings():
        return []
    width, height = page.rect.width, page.rect.height
    out = []
    for t in page.find_tables(strategy="lines").tables:
        x0, y0, x1, y1 = t.bbox
        if x0 <= EDGE or y0 <= EDGE or x1 >= width - EDGE or y1 >= height - EDGE:
            continue
        rows = [list(r.cells) for r in t.rows]
        if len(rows) >= 2 and max(len(r) for r in rows) >= 2:
            out.append((tuple(t.bbox), rows))
    return out


def find_frames(page) -> list[tuple[float, float, float, float]]:
    """Drawn rectangles at least ``FRAME_MIN`` points each way: candidate text boxes and imposed
    pages for the reading order (``order._frames`` keeps the ones that hold whole lines)."""
    if page.rotation:
        return []
    out = set()
    for drawing in page.get_drawings():
        for item in drawing["items"]:
            rect = item[1] if item[0] == "re" else item[1].rect if item[0] == "qu" else None
            if rect is not None and rect.width >= FRAME_MIN and rect.height >= FRAME_MIN:
                out.add((round(rect.x0, 1), round(rect.y0, 1), round(rect.x1, 1), round(rect.y1, 1)))
    return sorted(out)


def find_rules(page) -> list[tuple[float, float, float]]:
    """Short horizontal rules in the lower part of the page, (x0, x1, y): candidate footnote
    separators (``blocks.mark_footnotes`` keeps the ones with smaller text under them). A stroked
    line or a filled bar at most ``RULE_THICK`` thick, ``RULE_MIN``–``RULE_MAX`` of the page width
    long, below ``RULE_TOP`` of its height."""
    if page.rotation:
        return []
    width, height = page.rect.width, page.rect.height
    out = set()
    for drawing in page.get_drawings():
        for item in drawing["items"]:
            if item[0] == "l":
                a, b = item[1], item[2]
                if abs(a.y - b.y) > RULE_SLOPE or (drawing.get("width") or 0) > RULE_THICK:
                    continue
                x0, x1, y = min(a.x, b.x), max(a.x, b.x), (a.y + b.y) / 2
            elif item[0] == "re" and item[1].height <= RULE_THICK:
                x0, x1, y = item[1].x0, item[1].x1, (item[1].y0 + item[1].y1) / 2
            else:
                continue
            if RULE_MIN * width <= x1 - x0 <= RULE_MAX * width and y > RULE_TOP * height:
                out.add((round(x0, 1), round(x1, 1), round(y, 1)))
    return sorted(out)


def _center(g: Glyph) -> tuple[float, float]:
    return (g.bbox[0] + g.bbox[2]) / 2, (g.bbox[1] + g.bbox[3]) / 2


def _normalise(bbox, rows, cells: dict[tuple[int, int], list[Glyph]]) -> Table | None:
    """Filled cells on logical rows and columns, or None when they do not make a table."""
    used_rows = sorted({r for r, _ in cells})
    if len(used_rows) < 2 or len(cells) < MIN_FILLED:
        return None
    widest = max(used_rows, key=lambda r: (sum(1 for rr, _ in cells if rr == r), -r))
    spans = sorted((rows[widest][c][0], rows[widest][c][2]) for r, c in cells if r == widest)
    cuts = [(spans[i][1] + spans[i + 1][0]) / 2 for i in range(len(spans) - 1)]
    out: dict[tuple[int, int], list[Glyph]] = {}
    for (r, c), gs in sorted(cells.items()):
        box = rows[r][c]
        cx = (box[0] + box[2]) / 2
        out.setdefault((used_rows.index(r), sum(cx > cut for cut in cuts)), []).extend(gs)
    n_rows, n_cols = len(used_rows), len(spans)
    if n_cols < 2 or len(out) < MIN_FILLED or len(out) < FILLED_SHARE * n_rows * n_cols:
        return None
    return Table(bbox=bbox, rows=n_rows, cols=n_cols, cells=out)


def assign(glyphs: list[Glyph], grids) -> tuple[list[Glyph], list[Table]]:
    """Split visible glyphs into the ones outside tables and the tables that hold the rest."""
    rest = list(glyphs)
    tables: list[Table] = []
    for bbox, rows in grids:
        cells: dict[tuple[int, int], list[Glyph]] = {}
        outside: list[Glyph] = []
        for g in rest:
            cx, cy = _center(g)
            hit = None
            if bbox[0] <= cx <= bbox[2] and bbox[1] <= cy <= bbox[3]:
                for r, row in enumerate(rows):
                    for c, box in enumerate(row):
                        if box and box[0] <= cx <= box[2] and box[1] <= cy <= box[3]:
                            hit = (r, c)
                            break
                    if hit:
                        break
            if hit is None:
                outside.append(g)
            else:
                cells.setdefault(hit, []).append(g)
        table = _normalise(bbox, rows, cells)
        if table is None:
            continue  # not a table: its glyphs stay in the page flow
        tables.append(table)
        rest = outside
    return rest, tables
