"""Letters drawn as another letter of the same font plus dots.

Arabic pairs letters that differ only by dots: ط ظ, ص ض, ع غ, ر ز, د ذ, ح خ ج, س ش. A font draws the
dotted letter from the very contours of the dotless one, at the same place and with the same advance,
and adds the dots. When nothing reads the dotted glyph (005's Traditional Arabic,Bold draws ظ in
three forms at gids 474-476, which no reference font holds, while its ط at 470-472 is read), its
contours give it away: exactly a read letter's contours plus small dot contours, all on one side.
The base letter's form carries over (medial ط plus a dot is medial ظ).
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable

from .faces import LoadedFace
from .fingerprint import EM
from .markpairs import Contour, contours

# (base letter, side of the dots, number of dot contours) -> the dotted letter
DOTTED = {
    ("ط", "above", 1): "ظ",
    ("ص", "above", 1): "ض",
    ("ع", "above", 1): "غ",
    ("ر", "above", 1): "ز",
    ("د", "above", 1): "ذ",
    ("ح", "above", 1): "خ",
    ("ح", "below", 1): "ج",
    ("س", "above", 3): "ش",
    ("س", "above", 2): "ش",  # two of the three dots drawn as one contour
    ("ر", "above", 3): "ژ",
    ("ر", "above", 2): "ژ",
    ("ر", "below", 1): "ڕ",  # the Sorani v; not on و ی ى, where a mark above may be a hamza (ؤ ئ)
    ("ل", "above", 1): "ڵ",  # or a dot on a dotless tooth (ن drawn from the ی body)
}
DOT_SIZE = 0.25 * EM  # a dot contour's width and height at most


def _points(c: Contour) -> list[tuple[int, int]]:
    (x0, y0), cmds = c
    pts = [(x0, y0)]
    for cmd in cmds:
        pts += [(x0 + dx, y0 + dy) for dx, dy in cmd[1:]]
    return pts


def _box(cs: list[Contour]) -> tuple[int, int, int, int]:
    pts = [p for c in cs for p in _points(c)]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def _dots(base: list[Contour], cs: list[Contour]) -> tuple[str, int] | None:
    """(side, count) when ``cs`` is exactly ``base`` plus small contours all on one side of it."""
    if not base or len(cs) <= len(base):
        return None
    extra = Counter(cs)
    extra.subtract(Counter(base))
    if any(n < 0 for n in extra.values()):
        return None
    dots = list(extra.elements())
    _, low, _, high = _box(base)
    middle = (low + high) / 2
    sides = set()
    for d in dots:
        x0, y0, x1, y1 = _box([d])
        if x1 - x0 > DOT_SIZE or y1 - y0 > DOT_SIZE:
            return None
        sides.add("above" if (y0 + y1) / 2 > middle else "below")
    return (sides.pop(), len(dots)) if len(sides) == 1 else None


def dotted_letter(
    loaded: LoadedFace, gid: int, reading: Callable[[int], tuple[str, str] | None]
) -> tuple[str, str] | None:
    """(letter, form) of an unread glyph drawn as a read letter of its font plus dots, or None.

    ``reading`` gives a glyph id's (letter, form) when the font's other glyphs are read. The base
    must have the glyph's advance; a glyph drawing exactly the base's contours is the base's letter
    again (a font may keep one outline under two glyph ids). Readings that disagree give None.
    """
    cs = contours(loaded, gid)
    if not cs:
        return None
    advance = loaded.font.get_glyph_h_advance(gid)
    same = Counter(cs)
    found = set()
    for b in range(loaded.face.glyph_count):
        if b == gid or loaded.font.get_glyph_h_advance(b) != advance:
            continue
        base_cs = contours(loaded, b)
        if base_cs and Counter(base_cs) == same:
            if base := reading(b):
                found.add(base)
            continue
        if len(cs) < 2 or (dots := _dots(base_cs, cs)) is None:
            continue
        base = reading(b)
        if base and (letter := DOTTED.get((base[0], *dots))):
            found.add((letter, base[1]))
    return found.pop() if len(found) == 1 else None
