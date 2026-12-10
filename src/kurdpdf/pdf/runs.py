"""Glyph runs: every drawn glyph with its font program, position and fingerprint (PRD FR-21).

PyMuPDF's text trace names a span's font by the name *inside* the font program, which often
differs from the PDF ``BaseFont`` (``Unikugor`` vs ``UnikurHI``), and two subsets of one font can
share a name on a page. Spans are therefore matched to font xrefs by name first, then by evidence:
glyph IDs must exist in the program and HarfBuzz advances must agree with the glyph positions.
"""

from __future__ import annotations

import functools
import re
from collections import Counter
from dataclasses import dataclass, field

import pymupdf

from ..glyphs.faces import FontLoadError, LoadedFace, face_names, load_face
from ..glyphs.fingerprint import FingerprintCache
from ..model import Glyph

SUBSET_TAG = re.compile(r"^([A-Z]{6})\+")
INVISIBLE_SPAN = 3  # text trace span type for render mode 3 (e.g. an OCR layer)
COVER_EDGE = 1.0  # points a covered glyph's box may reach past the opaque fill drawn over it
COVER_ZOOM = 2.0  # render scale for checking that covered glyphs leave no ink
COVER_SEEN = 1 / 3  # share of a covered glyph's box that visible glyphs may not overlap
FIT_ADVANCES = 0.5  # share of a span's advances a program must agree with to have drawn it (beside a font with none)
SAMPLE_GLYPHS = 4000  # glyph IDs kept per font in drawing order (reading a font without a map)
COVER_FLAT = 32  # largest difference of a colour channel between the render and the fill over a glyph


def split_subset(basefont: str) -> tuple[str | None, str]:
    m = SUBSET_TAG.match(basefont)
    return (m.group(1), basefont[m.end() :]) if m else (None, basefont)


def norm_name(name: str) -> str:
    """Compare font names loosely: drop subset tags, case and punctuation."""
    while (m := SUBSET_TAG.match(name)) is not None:
        name = name[m.end() :]
    return re.sub(r"[^0-9a-z+]", "", name.lower())


@dataclass(slots=True)
class PdfFont:
    """A font dictionary of the document with its loaded program (once per xref)."""

    xref: int
    basefont: str
    type: str
    encoding: str
    program: str
    embedded: bool
    to_unicode: bool
    face: LoadedFace | None
    load_error: str | None
    names: set[str] = field(default_factory=set)  # normalized names for span matching
    unicodes: set[int] = field(default_factory=set)
    pages: set[int] = field(default_factory=set)
    chars: list[str] = field(default_factory=list)
    gids: set[int] = field(default_factory=set)
    fingerprints: set[str] = field(default_factory=set)
    sample: list[int] = field(default_factory=list)  # the first SAMPLE_GLYPHS glyph IDs drawn, in order
    cid_text: dict[int, str] = field(default_factory=dict)  # Identity-H/V ToUnicode: glyph ID -> text


_HEX = re.compile(rb"<([0-9A-Fa-f]*)>|\[|\]")
MAX_RANGE = 0x10000  # widest bfrange read


def _utf16(token: bytes) -> str:
    """The text of a CMap destination; an odd digit count is read as if a 0 led (as viewers do)."""
    digits = token.decode("ascii", "replace")
    try:
        return bytes.fromhex(digits.zfill(len(digits) + len(digits) % 2)).decode("utf-16-be", "replace")
    except ValueError:
        return ""


def identity_text(doc: pymupdf.Document, xref: int) -> dict[int, str]:
    """Glyph ID -> text from the ToUnicode CMap of an Identity-H/V font (whose codes are its
    glyph IDs); empty when the font has none or it cannot be read."""
    kind, value = doc.xref_get_key(xref, "ToUnicode")
    if kind != "xref":
        return {}
    try:
        data = doc.xref_stream(int(value.split()[0])) or b""
    except Exception:  # a broken stream: no evidence
        return {}
    try:
        return _cmap_text(data)
    except ValueError, IndexError, OverflowError:  # a malformed CMap gives no evidence
        return {}


def _cmap_text(data: bytes) -> dict[int, str]:
    out: dict[int, str] = {}
    for body in re.findall(rb"beginbfchar(.*?)endbfchar", data, re.S):
        hexes = [m.group(1) for m in _HEX.finditer(body) if m.group(1) is not None]
        for src, dst in zip(hexes[::2], hexes[1::2], strict=False):
            if src:
                out[int(src, 16)] = _utf16(dst)
    for body in re.findall(rb"beginbfrange(.*?)endbfrange", data, re.S):
        tokens = [m.group(1) if m.group(1) is not None else m.group(0) for m in _HEX.finditer(body)]
        i = 0
        while i + 2 < len(tokens):
            a, b, dst = tokens[i : i + 3]
            if not a or not b or a in (b"[", b"]") or b in (b"[", b"]"):
                break
            lo, hi = int(a, 16), int(b, 16)
            if dst == b"[":
                end = tokens.index(b"]", i + 3) if b"]" in tokens[i + 3 :] else len(tokens)
                for code, item in zip(range(lo, hi + 1), tokens[i + 3 : end], strict=False):
                    out[code] = _utf16(item)
                i = end + 1
                continue
            if hi - lo < MAX_RANGE and dst:
                first = _utf16(dst)
                for code in range(lo, hi + 1):
                    out[code] = first[:-1] + chr(ord(first[-1]) + code - lo) if first else ""
            i += 3
    return out


def load_pdf_font(doc: pymupdf.Document, entry: tuple) -> PdfFont:
    """Build a :class:`PdfFont` from one ``page.get_fonts(full=True)`` entry."""
    xref, ext, ftype, basefont, _ref, encoding = entry[:6]
    to_unicode = doc.xref_get_key(xref, "ToUnicode")[0] not in ("null", "")
    face, error, data = None, None, None
    try:
        _name, ext2, _t, data = doc.extract_font(xref)
        ext = ext2 or ext
    except Exception as exc:  # malformed font dictionary
        error = f"cannot extract font program: {exc.__class__.__name__}"
    embedded = bool(data) and ext != "n/a"
    if embedded:
        try:
            face = load_face(data, ext)
        except (FontLoadError, Exception) as exc:  # HarfBuzz rejects broken programs
            error = str(exc) or exc.__class__.__name__
    elif error is None:
        error = "font program not embedded"
    names = {norm_name(basefont)}
    unicodes: set[int] = set()
    if face is not None:
        names |= {norm_name(n) for n in face_names(face)}
        if face.kind == "sfnt":
            unicodes = set(face.face.unicodes)
    return PdfFont(
        xref=xref,
        basefont=basefont,
        type=ftype,
        encoding=encoding or "",
        program=ext,
        embedded=embedded,
        to_unicode=to_unicode,
        face=face,
        load_error=error,
        names={n for n in names if n},
        unicodes=unicodes,
        cid_text=identity_text(doc, xref) if embedded and to_unicode and "Identity" in (encoding or "") else {},
    )


def _fit(font: PdfFont, chars: list, size: float, ink: bool) -> tuple[float, float | None, float]:
    """How a span fits a font program: the share of valid glyph IDs, the share of advances that
    agree with the program's (None for fewer than two glyphs) and, with ``ink``, 1.0 when the
    program draws every visible glyph of the span (else 0.0)."""
    count = font.face.glyph_count
    gids = [c[1] for c in chars]
    valid = sum(1 for g in gids if 0 <= g < count) / len(gids)
    if valid < 1:
        return valid, None, 0.0
    hbfont, upem = font.face.font, font.face.upem
    drawn = {c[1] for c in chars if not chr(c[0]).isspace()} if ink else set()
    inked = sum(1 for g in drawn if (e := hbfont.get_glyph_extents(g)) is not None and e.width)
    share = 1.0 if drawn and inked == len(drawn) else 0.0  # a share would favour the largest subset
    if len(chars) < 2:
        return valid, None, share
    agree = total = 0
    for a, b in zip(chars, chars[1:], strict=False):
        dx = abs(b[2][0] - a[2][0])
        predicted = hbfont.get_glyph_h_advance(a[1]) * size / upem
        if dx == 0 and predicted == 0:
            continue
        total += 1
        agree += abs(dx - predicted) <= 0.5 + 0.03 * predicted
    return valid, (agree / total if total else None), share


def _span_score(font: PdfFont, chars: list, size: float, ink: bool = False) -> float:
    """How well a span fits a font program: valid glyph IDs and agreeing advances. With ``ink``
    (candidates of one name), also whether the program draws every glyph of the span: a subset
    embeds each glyph it is used for, and subsets of one font on one
    page keep every advance but only their own outlines."""
    if font.face is None:
        return 0.0
    valid, agree, share = _fit(font, chars, size, ink)
    return valid if valid < 1 else valid + (agree or 0) + share


@functools.cache
def _stand_in() -> pymupdf.Font:
    """The engine's built-in Times, whose glyph order its Helvetica and Courier share: the
    stand-in it draws fonts left out of the PDF with."""
    return pymupdf.Font("Times-Roman")


def _drawn_by_stand_in(font: PdfFont, chars: list) -> bool:
    """Whether the stand-in gives every glyph ID of the span for its character while ``font``'s
    own maps say otherwise for one of them: its cmap gives the character another glyph, or its
    Identity ToUnicode gives the glyph ID another character."""
    stand_in, hbfont = _stand_in(), font.face.font
    other = False
    for cp, gid, *_ in chars:
        if cp < 0 or gid < 0 or stand_in.has_glyph(cp) != gid:
            return False
        nominal = hbfont.get_nominal_glyph(cp)
        text = font.cid_text.get(gid)
        other |= (nominal is not None and nominal != gid) or (bool(text) and text[0] != chr(cp))
    return other


def _map_says(font: PdfFont, chars: list) -> bool | None:
    """What the font's Identity ToUnicode says of the span's visible glyphs: True when it gives
    each glyph it lists the span's character, False when it gives one another, None when it lists
    none (the engine reports a program's own glyphs through that map)."""
    listed = False
    for cp, gid, *_ in chars:
        if cp < 0 or chr(cp).isspace() or (text := font.cid_text.get(gid)) is None:
            continue
        if not text or text[0] != chr(cp):
            return False
        listed = True
    return True if listed else None


def _own_glyphs(font: PdfFont, chars: list, size: float) -> bool:
    """Whether a span's glyph IDs can be the program's own: not the stand-in's, and either what
    the font's Identity ToUnicode gives them, or (without that map) all valid, every visible
    glyph inked and at least ``FIT_ADVANCES`` of the advances agreeing. A span with nothing
    visible fits unless the stand-in drew it."""
    if _drawn_by_stand_in(font, chars):
        return False
    if (said := _map_says(font, chars)) is not None:
        return said
    if not any(not chr(c[0]).isspace() for c in chars if c[0] >= 0):
        return True
    valid, agree, share = _fit(font, chars, size, ink=True)
    return valid == 1 and share == 1 and (agree is None or agree >= FIT_ADVANCES)


def match_span_font(span: dict, candidates: list[PdfFont]) -> PdfFont | None:
    if not candidates:
        return None
    key = norm_name(span["font"])
    named = [f for f in candidates if key in f.names]
    # A bold program's face names often include the family name; the BaseFont says which it is.
    exact = [f for f in named if norm_name(f.basefont) == key]
    pool = exact or named or candidates
    if len(pool) == 1:
        return pool[0]
    chars = span["chars"]
    if not chars:
        return pool[0]
    programs = [f for f in pool if f.face is not None]
    # glyph ID 0 is .notdef in every program and tells none of them apart
    if len(programs) < len(pool) and any(c[1] > 0 for c in chars if c[0] >= 0 and not chr(c[0]).isspace()):
        # A font without a loaded program shares the name of one with a program (a font left out
        # of the PDF beside an embedded subset of it). The engine draws the former with a stand-in
        # whose glyph IDs mean nothing in the subset, so the span goes to the subset only when its
        # glyph IDs are the subset's own; otherwise its codes are read through its own encoding.
        if not any(_own_glyphs(f, chars, span["size"]) for f in programs):
            return next(f for f in pool if f.face is None)
        pool = programs
        if len(pool) == 1:
            return pool[0]
    # Programs of one name may put other glyphs at the same glyph IDs (subsets numbered apart, other
    # designs). The engine reports a glyph through its own font's ToUnicode, so a font whose map gives
    # the span's glyph IDs other characters did not draw it while another font's map agrees. Spans of
    # one glyph give no advances to compare, and full programs ink every glyph ID. A simple font
    # (no Identity map at all) beside a Type0 font whose map contradicts the span takes it too; a
    # subset whose map only leaves the glyph out is no such evidence (047's Mirza subsets).
    said = {id(f): _map_says(f, chars) for f in pool if f.face is not None}
    if any(v is True for v in said.values()) or (
        any(v is False for v in said.values()) and any(f.face is not None and not f.cid_text for f in pool)
    ):
        pool = [f for f in pool if said.get(id(f)) is not False]
    return max(pool, key=lambda f: _span_score(f, chars, span["size"], ink=bool(named)))


Fill = tuple[int, tuple[float, float, float, float], tuple[int, int, int]]


def _rgb(color) -> tuple[int, int, int] | None:
    """A drawing's fill colour as 0-255 RGB (gray and CMYK converted), or None."""
    if not isinstance(color, (tuple, list)):
        return None
    if len(color) == 1:
        color = (color[0],) * 3
    elif len(color) == 4:
        c, m, y, k = color
        color = ((1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k))
    return tuple(round(v * 255) for v in color) if len(color) == 3 else None


def opaque_fills(page: pymupdf.Page) -> list[Fill]:
    """(drawing order, rectangle, colour) of the opaque filled rectangles on ``page``, unrotated.

    Text that such a fill covers and that was drawn before it is hidden from the reader (050 draws a
    running head twice and paints a white box over each copy); it is treated as invisible text. A
    fill is cut to the clip paths around it, and a fill inside a transparency group is skipped: the
    group may carry a soft mask (text drawn as a gradient through its own outline) that the drawing
    list does not show.
    """
    fills = []
    stack: list[dict] = []  # enclosing clips and groups
    for d in page.get_drawings(extended=True):
        level = d.get("level", 0)
        while stack and stack[-1].get("level", 0) >= level:
            stack.pop()
        kind = d.get("type") or ""
        if kind in ("clip", "group"):
            stack.append(d)
            continue
        items = d.get("items") or ()
        if (
            "f" not in kind
            or _rgb(d.get("fill")) is None
            or (d.get("fill_opacity") is not None and d["fill_opacity"] < 1)
            or len(items) != 1
            or items[0][0] not in ("re", "qu")
            or any(e.get("type") == "group" for e in stack)
        ):
            continue
        r = pymupdf.Rect(d["rect"])
        for e in stack:
            if e.get("scissor") is not None:
                r &= pymupdf.Rect(e["scissor"])
        if not r.is_empty:
            fills.append((d.get("seqno", -1), (r.x0, r.y0, r.x1, r.y1), _rgb(d["fill"])))
    return fills


def _covered(bbox, seqno: int, fills) -> bool:
    """True when an opaque fill drawn after ``seqno`` covers all of ``bbox``."""
    x0, y0, x1, y1 = bbox
    e = COVER_EDGE
    return any(
        n > seqno and fx0 - e <= x0 and fy0 - e <= y0 and x1 <= fx1 + e and y1 <= fy1 + e
        for n, (fx0, fy0, fx1, fy1), _ in fills
    )


def _painted(pix: pymupdf.Pixmap, box: pymupdf.IRect, near: list[tuple], paint: list[tuple]) -> bool:
    """True when ``box`` renders as the fills in ``paint`` (pixel box, colour; in drawing order).

    Pixels under the visible glyph boxes in ``near``, on a fill's edge (anti-aliased) or under no
    fill are not compared, and at least ``COVER_SEEN`` of the box must be compared.
    """
    samples, n, stride = pix.samples_mv, pix.n, pix.stride
    seen = 0
    for y in range(box.y0, box.y1):
        segs = [(box.x0, box.x1, None)]  # colour runs on this row, painted fill by fill
        for (fx0, fy0, fx1, fy1), color in paint:
            if not fy0 <= y < fy1:
                continue
            edge = y in (fy0, fy1 - 1)
            for a0, a1, col in ((fx0, fx1, None if edge else color), (fx0, fx0 + 1, None), (fx1 - 1, fx1, None)):
                segs = [
                    part
                    for s0, s1, old in segs
                    for part in ((s0, min(s1, a0), old), (max(s0, a0), min(s1, a1), col), (max(s0, a1), s1, old))
                    if part[0] < part[1]
                ]
        for r in near:
            if r[1] <= y < r[3]:
                segs = [
                    part
                    for s0, s1, old in segs
                    for part in (
                        (s0, min(s1, r[0]), old),
                        (max(s0, r[0]), min(s1, r[2]), None),
                        (max(s0, r[2]), s1, old),
                    )
                    if part[0] < part[1]
                ]
        for x0, x1, color in segs:
            if color is None:
                continue
            row = samples[(y - pix.y) * stride + (x0 - pix.x) * n : (y - pix.y) * stride + (x1 - pix.x) * n]
            for k in range(min(n, 3)):
                part = row[k::n]
                if max(part) - color[k] > COVER_FLAT or color[k] - min(part) > COVER_FLAT:
                    return False
            seen += x1 - x0
    # too little of the box left to compare (visible glyphs drawn on it): not confirmed
    return seen >= COVER_SEEN * box.width * box.height


def hidden_chars(page: pymupdf.Page, spans: list[dict]) -> set[tuple[int, int]]:
    """(span, char) indexes of glyphs an opaque fill drawn later hides from the reader.

    The trace's drawing order is not always right (002 draws visible callout text over white boxes
    and the trace puts the text first), so each covered glyph is checked in the page render too: its
    box, without the boxes of glyphs that stay visible (a third of it at least), must render in the
    colours of the fills drawn over it. A covered space goes with the nearest glyph before it in its
    span (after it at the start), so a page whose boxes cover only spaces is not rendered.
    """
    fills = opaque_fills(page)
    if not fills:
        return set()
    covered = {
        (i, j)
        for i, span in enumerate(spans)
        if span.get("type") != INVISIBLE_SPAN
        for j, c in enumerate(span["chars"])
        if _covered(c[3], span.get("seqno", -1), fills)
    }
    if not any(spans[i]["chars"][j][0] > 32 for i, j in covered):
        return set()
    to_pixels = page.rotation_matrix * pymupdf.Matrix(COVER_ZOOM, COVER_ZOOM)
    area = pymupdf.Rect()
    for i, j in covered:
        area |= spans[i]["chars"][j][3]
    shown = [  # visible glyphs that may overlap a covered one, as pixel boxes
        tuple((pymupdf.Rect(c[3]) * to_pixels).irect)
        for i, span in enumerate(spans)
        if span.get("type") != INVISIBLE_SPAN
        for j, c in enumerate(span["chars"])
        if c[0] > 32 and (i, j) not in covered and area.intersects(c[3])
    ]
    pix = page.get_pixmap(matrix=pymupdf.Matrix(COVER_ZOOM, COVER_ZOOM), alpha=False)
    hidden: set[tuple[int, int]] = set()
    for i, j in sorted(covered):
        c = spans[i]["chars"][j]
        if c[0] <= 32:
            continue
        box = (pymupdf.Rect(c[3]) * to_pixels).irect & pix.irect
        if box.is_empty:
            continue
        x0, y0, x1, y1 = box
        near = [r for r in shown if r[0] < x1 and x0 < r[2] and r[1] < y1 and y0 < r[3]]
        seqno = spans[i].get("seqno", -1)
        paint = [(tuple((pymupdf.Rect(r) * to_pixels).irect), col) for n, r, col in fills if n > seqno]
        paint = [(r, col) for r, col in paint if r[0] < x1 and x0 < r[2] and r[1] < y1 and y0 < r[3]]
        if _painted(pix, box, near, paint):
            hidden.add((i, j))
    for i, j in covered:
        chars = spans[i]["chars"]
        if chars[j][0] > 32:
            continue
        inked = [k for k in range(j - 1, -1, -1) if chars[k][0] > 32] or [
            k for k in range(j + 1, len(chars)) if chars[k][0] > 32
        ]
        if inked and (i, inked[0]) in hidden:
            hidden.add((i, j))
    return hidden


def _origins(page: pymupdf.Page, flags: int) -> Counter:
    """Origins (rounded to 0.1 pt) of the inked characters MuPDF's text extraction keeps."""
    found: Counter = Counter()
    for block in page.get_text("rawdict", flags=flags)["blocks"]:
        for line in block.get("lines", ()):
            for span in line["spans"]:
                for c in span["chars"]:
                    if not c["c"].isspace():
                        found[(round(c["origin"][0], 1), round(c["origin"][1], 1))] += 1
    return found


def clipped_chars(page: pymupdf.Page, spans: list[dict]) -> set[tuple[int, int]]:
    """(span, char) indexes of glyphs a clipping path cuts away wholly: they draw nothing.

    Word text boxes write their overflow below the box, cut by the box's clip (ZİMANE KURDI02
    p12 repeats each alphabet box three more times down the page); the text trace keeps those
    glyphs. MuPDF's extraction with ``TEXT_CLIP`` drops them, so a glyph found without the flag and
    not with it is clipped. Spaces go with the nearest inked glyph before them in their span.
    """
    flags = pymupdf.TEXTFLAGS_RAWDICT & ~pymupdf.TEXT_MEDIABOX_CLIP
    every = _origins(page, flags & ~pymupdf.TEXT_CLIP)
    kept = _origins(page, flags | pymupdf.TEXT_CLIP)
    gone = every - kept
    if not gone:
        return set()
    to_trace = ~page.rotation_matrix if page.rotation % 360 else None  # extraction is upright
    keys = Counter()
    for (x, y), n in gone.items():
        if to_trace is not None:
            p = pymupdf.Point(x, y) * to_trace
            x, y = round(p.x, 1), round(p.y, 1)
        keys[(x, y)] += n
    clipped: set[tuple[int, int]] = set()
    for i, span in enumerate(spans):
        chars = span["chars"]
        for j, c in enumerate(chars):
            key = (round(c[2][0], 1), round(c[2][1], 1))
            if c[0] > 32 and keys[key] > 0:
                keys[key] -= 1
                clipped.add((i, j))
        for j, c in enumerate(chars):
            if c[0] <= 32:
                inked = [k for k in range(j - 1, -1, -1) if chars[k][0] > 32] or [
                    k for k in range(j + 1, len(chars)) if chars[k][0] > 32
                ]
                if inked and (i, inked[0]) in clipped:
                    clipped.add((i, j))
    return clipped


def page_glyphs(
    page: pymupdf.Page,
    fonts: dict[int, PdfFont],
    cache: FingerprintCache,
    collect: bool = True,
) -> tuple[list[Glyph], set[str]]:
    """All glyphs drawn on ``page``. Updates per-font statistics in ``fonts`` when ``collect``.

    Returns the glyphs and the names of spans that matched no font program. Positions are in the
    page's displayed orientation: the text trace reports unrotated coordinates, so on a page with
    /Rotate they are turned the way the reader sees the page, and lines run left to right again.
    """
    rotation = page.rotation_matrix if page.rotation % 360 else None
    on_page = [fonts[e[0]] for e in page.get_fonts(full=True) if e[0] in fonts]
    glyphs: list[Glyph] = []
    unmatched: set[str] = set()
    pno = page.number + 1
    spans = page.get_texttrace()
    try:
        hidden_at = hidden_chars(page, spans) if spans else set()
    except Exception:  # hidden-text detection is optional; the glyphs stay visible
        hidden_at = set()
    try:
        hidden_at |= clipped_chars(page, spans) if spans else set()
    except Exception:  # likewise for clipped text
        pass
    for si, span in enumerate(spans):
        font = match_span_font(span, on_page)
        if font is None:
            unmatched.add(span["font"])
        invisible = span.get("type") == INVISIBLE_SPAN or span.get("opacity", 1) == 0
        color = span.get("color")
        color_int = None
        if isinstance(color, (tuple, list)) and len(color) == 3:
            color_int = (round(color[0] * 255) << 16) | (round(color[1] * 255) << 8) | round(color[2] * 255)
        first = len(glyphs)
        for ci, (cp, gid, origin, bbox) in enumerate(span["chars"]):
            hidden = invisible or (si, ci) in hidden_at
            if rotation is not None:
                origin, bbox = pymupdf.Point(origin) * rotation, pymupdf.Rect(bbox) * rotation
            ch = chr(cp) if cp >= 0 else ""
            if gid < 0 and len(glyphs) > first and ch:
                # more characters of the previous glyph's ToUnicode value (a ligature such as لا)
                glyphs[-1].unicode += ch
                if font is not None and collect and not hidden:
                    font.chars.append(ch)
                continue
            fp = None
            if font is not None:
                if font.face is not None and gid >= 0:
                    fp = cache.get(font.xref, font.face.font, gid, font.face.upem)
                if collect and not hidden:
                    font.pages.add(pno)
                    font.chars.append(ch)
                    font.gids.add(gid)
                    if len(font.sample) < SAMPLE_GLYPHS:
                        font.sample.append(gid)
                    if fp:
                        font.fingerprints.add(fp)
            glyphs.append(
                Glyph(
                    gid=gid,
                    unicode=ch,
                    font_xref=font.xref if font else None,
                    origin=(round(origin[0], 2), round(origin[1], 2)),
                    bbox=tuple(round(v, 2) for v in bbox),
                    size=round(span["size"], 2),
                    color=color_int,
                    invisible=hidden,
                    fingerprint=fp,
                )
            )
    return glyphs, unmatched
