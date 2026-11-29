"""Shadda pairs drawn as one glyph that the font's subset can no longer shape.

A producer that shapes Arabic text with harakat may draw shadda and the vowel on it as one glyph
(a composite of the font's own shadda and vowel outlines). Once the font is subset, GSUB, glyph
names and the cmap entries of that glyph are gone and ToUnicode gives U+FFFD, so neither the atlas
(the design is not a reference font), self-shaping nor names read it: 004's UniSIRWAN draws about
700 such marks on Arabic quotations. Other subsets of the same font still map shadda and the vowels
in their cmap, so the glyph is read from its contours: it must be exactly the shadda's contours
plus one vowel's contours, each group moved as a whole. Fatha and kasra often share one outline;
then the vowel's place in the pair decides: above the shadda a vowel written above the letter,
below it one written below.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from .faces import LoadedFace
from .fingerprint import EM

SHADDA = "ّ"
VOWELS = "ًٌٍَُِْ"  # tanween, fatha, damma, kasra, sukun

# a contour: where it starts, and its commands relative to that point (font units scaled to EM)
Contour = tuple[tuple[int, int], tuple]


class _ContourPen:
    __slots__ = ("contours", "scale", "_start", "_cmds")

    def __init__(self, upem: int) -> None:
        self.scale = EM / (upem or EM)
        self.contours: list[Contour] = []
        self._start = (0, 0)
        self._cmds: list = []

    def _pt(self, p) -> tuple[int, int]:
        # relative to the contour's start before scaling: a composite moves a part by whole units
        return (round((p[0] - self._start[0]) * self.scale), round((p[1] - self._start[1]) * self.scale))

    def moveTo(self, p):  # noqa: N802 - pen protocol names
        self._start = p
        self._cmds = []

    def lineTo(self, p):  # noqa: N802
        self._cmds.append(("L", self._pt(p)))

    def qCurveTo(self, *pts):  # noqa: N802
        self._cmds.append(("Q", *map(self._pt, pts)))

    def curveTo(self, *pts):  # noqa: N802
        self._cmds.append(("C", *map(self._pt, pts)))

    def closePath(self):  # noqa: N802
        start = (round(self._start[0] * self.scale), round(self._start[1] * self.scale))
        self.contours.append((start, tuple(self._cmds)))

    endPath = closePath  # noqa: N815


def contours(loaded: LoadedFace, gid: int) -> list[Contour]:
    pen = _ContourPen(loaded.face.upem)
    try:
        loaded.font.draw_glyph_with_pen(gid, pen)
    except OverflowError, ValueError:
        return []
    return pen.contours


@dataclass(frozen=True, slots=True)
class Mark:
    char: str
    shapes: tuple  # contour shapes with their offsets from the first contour, in a fixed order
    above: bool  # drawn above the baseline in the font's own glyph


def _group(cs: list[Contour]) -> tuple:
    cs = sorted(cs, key=lambda c: (c[1], c[0]))
    x0, y0 = cs[0][0]
    return tuple((shape, (x - x0, y - y0)) for (x, y), shape in cs)


def _find(group: tuple, cs: list[Contour], used: frozenset[int]) -> list[tuple[frozenset[int], float]]:
    """Ways ``group`` lies in ``cs`` moved as a whole: the contours it takes and its mean height."""
    out = []
    first, _ = group[0]
    for i, ((x, y), shape) in enumerate(cs):
        if i in used or shape != first:
            continue
        taken: list[int] = []
        for s, (dx, dy) in group:
            j = next(
                (
                    k
                    for k, (p, sh) in enumerate(cs)
                    if k not in used and k not in taken and sh == s and p == (x + dx, y + dy)
                ),
                None,
            )
            if j is None:
                break
            taken.append(j)
        else:
            out.append((frozenset(taken), sum(cs[k][0][1] for k in taken) / len(taken)))
    return out


def font_marks(loaded: LoadedFace) -> list[Mark]:
    """Shadda and vowels the font's cmap maps to glyphs with outlines."""
    out = []
    for ch in SHADDA + VOWELS:
        gid = loaded.font.get_nominal_glyph(ord(ch))
        if not gid or not (cs := contours(loaded, gid)):
            continue
        out.append(Mark(ch, _group(cs), sum(c[0][1] for c in cs) / len(cs) > 0))
    return out


def read_pair(cs: list[Contour], shaddas: Iterable[tuple], vowels: list[Mark]) -> str:
    """Shadda + vowel when ``cs`` is exactly one of each, else ""."""
    if len(cs) < 2:
        return ""
    found = set()
    for shadda in shaddas:
        for taken, sy in _find(shadda, cs, frozenset()):
            for v in vowels:
                for vt, vy in _find(v.shapes, cs, taken):
                    if len(taken) + len(vt) == len(cs) and v.above == (vy > sy):
                        found.add(v.char)
    return SHADDA + found.pop() if len(found) == 1 else ""


def composed_marks(faces: dict[int, LoadedFace], unread: dict[int, Iterable[int]]) -> dict[int, dict[int, str]]:
    """Font xref -> glyph id -> shadda pair, for ``unread`` glyphs with no advance.

    Shadda and vowel outlines are pooled over every font of the document, since a subset rarely
    keeps the shadda it composed with.
    """
    shaddas: set[tuple] = set()
    vowels: set[Mark] = set()
    for loaded in faces.values():
        for m in font_marks(loaded):
            if m.char == SHADDA:
                shaddas.add(m.shapes)
            else:
                vowels.add(m)
    if not shaddas or not vowels:
        return {}
    pool = sorted(vowels, key=lambda m: m.char)
    out: dict[int, dict[int, str]] = {}
    for xref, gids in unread.items():
        loaded = faces.get(xref)
        if loaded is None:
            continue
        for gid in gids:
            if loaded.font.get_glyph_h_advance(gid) != 0:
                continue
            if chars := read_pair(contours(loaded, gid), shaddas, pool):
                out.setdefault(xref, {})[gid] = chars
    return out
