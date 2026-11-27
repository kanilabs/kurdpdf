"""Letters drawn as a dotless body and separate dot glyphs (PRD FR-24).

Some fonts (Mirza, Nizar Ruqaa) build dotted letters through GSUB from a dotless body and dot
glyphs, and applications that keep the shaped glyphs (Canva on iOS) write them apart. Their
ToUnicode maps send the dots to the Arabic dot symbols (U+FBB2 to U+FBC1), marks to the Arabic
combining marks (small v, hamza), and the bodies to U+FFFD or to the dotless letter (ح for خ,
ر for ز). The dots are folded back into the letter they sit on.

A dot belongs to the base glyph of the same size and line whose ink is nearest to the dot's ink
(producers may draw the dot from a sibling subset of the font):
dots have no advance, and the boxes of the text trace are advance boxes, so the font's glyph
extents give the ink. A body mapped to U+FFFD is a tooth (ب ت ن ی پ) or a feh (ف ق ڤ); the dots
it carries across the document tell which: a dot below only fits a tooth, and a body that often
carries dots but (strays aside) never one below is a feh (ب, ی and پ are among the commonest
letters). Producers
embed one subset per page, so the evidence is pooled by the body's outline fingerprint.

An unmapped glyph without advance is a mark. Only on letters that take a single mark in Kurdish
does its side decide the letter (the bar of گ above ک, the v of ڕ below ر).
"""

from __future__ import annotations

import unicodedata
from collections import Counter
from collections.abc import Callable

from ..model import Glyph
from .charset import TATWEEL, is_arabic_letter, is_mark
from .faces import LoadedFace

# dot symbols and the marks such fonts draw as separate glyphs -> what they add to a body
DOTS = {
    "﮲": "1a",
    "﮳": "1b",
    "﮴": "2a",
    "﮵": "2b",
    "﮶": "3a",
    "﮷": "3b",
    "﮸": "3a",
    "﮹": "3b",
    "﮽": "2a",
    "﮾": "2b",
}
MARKS = {"ٚ": "v", "ٛ": "v", "ٔ": "h", "ٕ": "hb"}
KINDS = DOTS | MARKS
UNKNOWN_ABOVE, UNKNOWN_BELOW = "?a", "?b"  # unmapped glyphs without advance
TOOTH, FEH = "ٮ", "ڡ"
FEH_MIN = 5  # dotted occurrences that fit a feh before a body counts as one
FEH_STRAY = 0.1  # share of a feh's occurrences that may carry a stray mark of a neighbour
WINDOW = 8  # glyphs before and after a dot in drawing order that may be its base
NEAR_Y = 0.45  # font sizes a dot's ink centre may lie above or below its base's ink
MARK_GAP = 1.0  # overlap share a mark loses per font size of vertical gap to a letter's ink
MARK_FULL = 0.9  # overlap share from which a letter covers the mark and the gap does not count
SLACK = 0.1  # font sizes a dot's centre may lie outside its base's ink
UNREAD_SIZE = 0.35  # ems an unread mark's ink may span either way (a v, not a letter)
# letters that take one mark in Kurdish -> what an unread mark above or below makes of them
UNREAD = {"above": {"و": "ۆ", "ل": "ڵ", "ی": "ێ", "ي": "ێ"}, "below": {"ر": "ڕ"}}

# base letter -> {its dots and marks, sorted and joined by spaces: the letter they make}
COMPOSE: dict[str, dict[str, str]] = {
    TOOTH: {"1b": "ب", "2a": "ت", "3a": "ث", "1a": "ن", "2b": "ی", "3b": "پ", "2b v": "ێ", "h": "ئ"},
    FEH: {"1a": "ف", "2a": "ق", "3a": "ڤ"},
    "ى": {"2b": "ي", "v": "ێ", "2b v": "ێ", "h": "ئ"},
    "ی": {"v": "ێ", "h": "ئ"},
    "ں": {"1a": "ن"},
    "ٯ": {"2a": "ق"},
    "ح": {"1b": "ج", "1a": "خ", "3b": "چ"},
    "ر": {"1a": "ز", "3a": "ژ", "v": "ڕ", UNKNOWN_BELOW: "ڕ"},
    "د": {"1a": "ذ"},
    "س": {"3a": "ش"},
    "ص": {"1a": "ض"},
    "ط": {"1a": "ظ"},
    "ع": {"1a": "غ"},
    "ه": {"2a": "ة"},
    "ا": {"h": "أ", "hb": "إ"},
    "و": {"v": "ۆ", "h": "ؤ", UNKNOWN_ABOVE: "ۆ"},
    "ل": {"v": "ڵ", UNKNOWN_ABOVE: "ڵ"},
    "ک": {UNKNOWN_ABOVE: "گ"},
}
FEH_FITS = {"1a", "2a", "3a"}

# (xref, glyph id) -> (x bearing, ink width, advance, ink top, ink bottom), in ems, y up; None without ink
Metrics = dict[tuple[int, int], tuple[float, float, float, float, float] | None]


def dot_font(chars: list[str] | set[str]) -> bool:
    """True when a font's ToUnicode values include the Arabic dot symbols."""
    return any(c in DOTS for c in chars)


def _metrics(g: Glyph, faces: dict[int, LoadedFace | None], cache: Metrics):
    key = (g.font_xref or 0, g.gid)
    if key not in cache:
        cache[key] = None
        face = faces.get(g.font_xref)
        if face is not None and g.gid >= 0:
            try:
                e = face.font.get_glyph_extents(g.gid)
                adv = face.font.get_glyph_h_advance(g.gid)
            except OverflowError, ValueError:
                e = None
            if e is not None and e.width > 0:
                u = face.upem
                cache[key] = (e.x_bearing / u, e.width / u, adv / u, e.y_bearing / u, (e.y_bearing + e.height) / u)
    return cache[key]


def ink_box(g: Glyph, faces, cache: Metrics) -> tuple[float, float, float, float] | None:
    """Ink box (x0, y0, x1, y1) of a glyph on the page, y down; its text-trace box when the font
    gives no extents. Dots are drawn high and moved down onto low letters (ں), so
    only their ink tells where they sit."""
    m = _metrics(g, faces, cache)
    if m is None:
        return g.bbox if g.bbox[2] > g.bbox[0] else None
    x0 = g.origin[0] + m[0] * g.size
    return x0, g.origin[1] - m[3] * g.size, x0 + m[1] * g.size, g.origin[1] - m[4] * g.size


def _ink_base(g: Glyph) -> bool:
    return bool(g.chars) and g.form not in ("part", "mark") and is_arabic_letter(g.chars[0])


def place_marks(glyphs: list[Glyph], faces: dict[int, LoadedFace | None], cache: Metrics) -> int:
    """Move each mark glyph's box onto the letter its ink is drawn on. Returns the marks moved.

    A mark's text-trace box is its advance: without advance it is the pen position, on the edge
    between two letters, and some legacy fonts give marks a full advance that spans the next letter
    too (they draw the mark after its letter, with the ink pulled back over it). Letters reach past
    their advance as well (the tail of ر under the next letter, where Zanest draws the v of ڕ), so
    the mark goes to the letter whose ink overlaps its ink most, and its box becomes the part of its
    ink over that letter's advance (the letter's middle when none is). A mark whose ink is on no
    Arabic letter keeps its box. The vertical gap between the inks counts against a letter
    (``MARK_GAP`` of the overlap share per font size) when the letter covers only part of the
    mark: Ali-K draws the v of ڵ on the edge between ل and the letter before it, overlapping both
    about equally, and only the stem of ل reaches it. A mark that lies wholly over two letters (a
    sukun over ب under a tall ع) goes by the overlap and then the nearer middle. A placed mark
    takes its letter's baseline: KFGQPC KSA raises each mark's origin to where it is drawn, nearly a
    line above, and the mark would otherwise make a line of its own.
    """
    moved = 0
    for i, m in enumerate(glyphs):
        if m.invisible or m.form == "part" or not (m.form == "mark" or is_mark(m.chars)):
            continue
        if _metrics(m, faces, cache) is None:
            continue
        ink = ink_box(m, faces, cache)
        middle, size = (ink[1] + ink[3]) / 2, max(m.size, 1.0)
        best, best_key = None, None
        for j in range(max(0, i - WINDOW), min(len(glyphs), i + WINDOW + 1)):
            b = glyphs[j]
            if j == i or abs(b.size - m.size) > 0.5 or b.invisible or not _ink_base(b):
                continue
            box = ink_box(b, faces, cache)
            if box is None or not box[1] - NEAR_Y * size <= middle <= box[3] + NEAR_Y * size:
                continue
            overlap = min(ink[2], box[2]) - max(ink[0], box[0])
            if overlap <= 0:
                continue
            gap = max(box[1] - ink[3], ink[1] - box[3], 0.0)
            share = overlap / max(ink[2] - ink[0], 1e-6)
            if share < MARK_FULL:
                share -= MARK_GAP * gap / size
            key = (share, -abs((box[0] + box[2]) / 2 - (ink[0] + ink[2]) / 2))
            if best_key is None or key > best_key:
                best, best_key = b, key
        if best is None:  # on no letter (a letter mapped to a mark, a mark on a digit): left alone
            continue
        x0, x1 = max(ink[0], best.bbox[0]), min(ink[2], best.bbox[2])
        if x0 >= x1:
            x0 = x1 = (best.bbox[0] + best.bbox[2]) / 2
        m.bbox = (x0, m.bbox[1], x1, m.bbox[3])
        m.origin = (m.origin[0], best.origin[1])  # on its letter's line, however far it was raised
        moved += 1
    return moved


def _unknown_mark(g: Glyph, faces, cache: Metrics) -> str | None:
    """UNKNOWN_ABOVE/BELOW for an unmapped glyph that has ink but no advance."""
    m = _metrics(g, faces, cache)
    if m is None or m[2] > 0:
        return None
    return UNKNOWN_ABOVE if m[3] + m[4] > 0 else UNKNOWN_BELOW


def attach(
    glyphs: list[Glyph],
    faces: dict[int, LoadedFace | None],
    kind: Callable[[Glyph], str | None],
    base: Callable[[Glyph], bool],
    cache: Metrics,
) -> dict[int, list[tuple[int, str]]]:
    """Index of each base glyph -> (index, kind) of the dot and mark glyphs drawn on it."""
    out: dict[int, list[tuple[int, str]]] = {}
    for i, m in enumerate(glyphs):
        k = None if m.invisible else kind(m)
        if k is None:
            continue
        ink = ink_box(m, faces, cache)
        if ink is None:
            continue
        centre, middle, size = (ink[0] + ink[2]) / 2, (ink[1] + ink[3]) / 2, max(m.size, 1.0)
        best, best_d = None, None
        for j in range(max(0, i - WINDOW), min(len(glyphs), i + WINDOW + 1)):
            b = glyphs[j]
            if j == i or abs(b.size - m.size) > 0.5 or b.invisible or not base(b):
                continue
            box = ink_box(b, faces, cache)
            if box is None or not box[0] - SLACK * size <= centre <= box[2] + SLACK * size:
                continue
            if not box[1] - NEAR_Y * size <= middle <= box[3] + NEAR_Y * size:
                continue
            d = abs((box[0] + box[2]) / 2 - centre)
            if best_d is None or d < best_d:
                best, best_d = j, d
        if best is not None:
            out.setdefault(best, []).append((i, k))
    return out


def _is_base(value: str) -> bool:
    if not value:
        return True  # an unmapped body
    ch = value[0]
    return not (ch.isspace() or ch == TATWEEL or ch in KINDS or unicodedata.category(ch) in ("Mn", "Me"))


def _key(marks: list[tuple[int, str]]) -> str:
    return " ".join(sorted(k for _, k in marks))


def collect_evidence(
    glyphs: list[Glyph],
    faces: dict[int, LoadedFace | None],
    clean: Callable[[str], str],
    evidence: dict[str, Counter],
    cache: Metrics,
) -> None:
    """Count the dots each unmapped body carries on one page (census pass, ToUnicode values)."""

    def kind(g: Glyph) -> str | None:
        return KINDS.get(g.unicode) or (_unknown_mark(g, faces, cache) if not clean(g.unicode) else None)

    def base(g: Glyph) -> bool:
        return g.fingerprint is not None and _is_base(clean(g.unicode)) and kind(g) is None

    for j, marks in attach(glyphs, faces, kind, base, cache).items():
        b = glyphs[j]
        if not clean(b.unicode):
            evidence.setdefault(b.fingerprint, Counter())[_key(marks)] += 1


def body_letters(evidence: dict[str, Counter]) -> dict[str, str]:
    """Outline fingerprint of an unmapped body -> TOOTH or FEH, from the dots it carries."""
    out: dict[str, str] = {}
    for fp, counter in evidence.items():
        kinds = {k for key in counter for k in key.split()}
        if not kinds & (set(KINDS.values())):
            continue  # only unknown marks: nothing says what the body is
        fits = sum(n for key, n in counter.items() if key in FEH_FITS)
        feh = fits >= FEH_MIN and sum(counter.values()) - fits <= FEH_STRAY * sum(counter.values())
        out[fp] = FEH if feh else TOOTH
    return out


def compose_dots(glyphs: list[Glyph], fonts: dict, cache: Metrics) -> int:
    """Fold the dot and mark glyphs of dot fonts into their letters. Returns the letters composed.

    ``fonts`` maps xref -> FontContext; only fonts with ``dots`` set (body fingerprint -> TOOTH or
    FEH, shared by every font of a document with dot fonts) take part.
    """
    faces = {x: ctx.face for x, ctx in fonts.items() if ctx.dots is not None}
    if not faces:
        return 0

    def kind(g: Glyph) -> str | None:
        if g.font_xref not in faces or g.form == "part":
            return None
        if g.chars:
            return KINDS.get(g.chars)
        return _unknown_mark(g, faces, cache) if g.source is None and g.fingerprint else None

    def base(g: Glyph) -> bool:
        return g.font_xref in faces and g.fingerprint is not None and g.form != "part" and _is_base(g.chars)

    composed = 0
    for j, marks in attach(glyphs, faces, kind, base, cache).items():
        b = glyphs[j]
        key = _key(marks)
        letter, i0 = None, 0
        if not b.chars:
            skeleton = fonts[b.font_xref].dots.get(b.fingerprint)
            letter = COMPOSE.get(skeleton, {}).get(key) if skeleton else None
        else:
            tables = [COMPOSE[TOOTH] if c == "ى" and b.form in ("init", "medi") else COMPOSE.get(c) for c in b.chars]
            i0 = next((i for i, t in enumerate(tables) if t is not None), None)
            letter = tables[i0].get(key) if i0 is not None else None
        if letter is None:
            continue
        if b.chars:
            b.chars = b.chars[:i0] + letter + b.chars[i0 + 1 :]
        else:
            b.chars, b.source, b.confidence = letter, "dots", 0.8
        for i, _ in marks:
            m = glyphs[i]
            m.chars, m.source, m.confidence, m.form, m.alternatives = "", b.source, b.confidence, "part", ()
        composed += 1
    return composed


def unread_side(face: LoadedFace | None, gid: int) -> str | None:
    """ "above" or "below" for a glyph small enough to be a mark whose ink lies wholly above the
    baseline or wholly below it; None otherwise. Its advance does not matter: some producers draw
    the v of ێ ۆ ڵ ڕ as a spacing glyph and pull the pen back over the letter."""
    if face is None or gid <= 0:
        return None
    try:
        e = face.font.get_glyph_extents(gid)
    except OverflowError, ValueError:
        return None
    if e is None or e.width <= 0 or e.width > UNREAD_SIZE * face.upem or -e.height > UNREAD_SIZE * face.upem:
        return None
    if e.y_bearing + e.height > 0:  # the ink's bottom is above the baseline
        return "above"
    return "below" if e.y_bearing < 0 else None


def compose_unread_marks(glyphs: list[Glyph], fonts: dict, cache: Metrics) -> int:
    """Fold glyphs nothing could read that are drawn as a mark on a letter taking one Kurdish mark
    on that side (و ل ی above, ر below) into it, in fonts with ``unread_marks`` (U+FFFD maps whose
    letters the atlas reads): 002 adds a v of its own design. Returns the letters composed.

    Two marks on one letter stay unread (ی with a hamza is ئ), and so does a glyph that lands on a
    letter taking no such mark anywhere on the page (a vowel sign).
    """
    faces = {x: c.face for x, c in fonts.items() if c.face is not None and c.unread_marks}
    if not faces:
        return 0
    sides: dict[int, str | None] = {}

    def kind(g: Glyph) -> str | None:
        if g.font_xref not in faces or g.source is not None or g.chars or not g.fingerprint:
            return None
        if id(g) not in sides:
            sides[id(g)] = unread_side(faces[g.font_xref], g.gid)
        return sides[id(g)]

    def base(g: Glyph) -> bool:
        return g.source is not None and _ink_base(g)

    found = attach(glyphs, faces, kind, base, cache)
    # a glyph that also sits on a letter taking no such mark is a vowel sign, not a v
    other = {
        (glyphs[i].font_xref, glyphs[i].gid)
        for j, marks in found.items()
        for i, side in marks
        if not any(c in UNREAD[side] for c in glyphs[j].chars)
    }
    composed = 0
    for j, marks in found.items():
        b = glyphs[j]
        m = glyphs[marks[0][0]]
        if len(marks) != 1 or b.font_xref != m.font_xref or (m.font_xref, m.gid) in other:
            continue
        table = UNREAD[marks[0][1]]
        hits = [i for i, c in enumerate(b.chars) if c in table]
        if len(hits) != 1:
            continue
        i = hits[0]
        b.chars = b.chars[:i] + table[b.chars[i]] + b.chars[i + 1 :]
        m.chars, m.source, m.confidence, m.form, m.alternatives = "", b.source, b.confidence, "part", ()
        composed += 1
    return composed
