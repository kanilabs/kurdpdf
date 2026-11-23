"""Glyph runs: every drawn glyph with its font program, position and fingerprint (PRD FR-21).

PyMuPDF's text trace names a span's font by the name *inside* the font program, which often
differs from the PDF ``BaseFont`` (``Unikugor`` vs ``UnikurHI``), and two subsets of one font can
share a name on a page. Spans are therefore matched to font xrefs by name first, then by evidence:
glyph IDs must exist in the program and HarfBuzz advances must agree with the glyph positions.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import pymupdf

from ..glyphs.faces import FontLoadError, LoadedFace, face_names, load_face
from ..glyphs.fingerprint import FingerprintCache
from ..model import Glyph

SUBSET_TAG = re.compile(r"^([A-Z]{6})\+")
INVISIBLE_SPAN = 3  # text trace span type for render mode 3 (e.g. an OCR layer)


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
    )


def _span_score(font: PdfFont, chars: list, size: float, ink: bool = False) -> float:
    """How well a span fits a font program: valid glyph IDs and agreeing advances. With ``ink``
    (candidates of one name), also whether the program draws every glyph of the span: a subset
    embeds each glyph it is used for, and subsets of one font on one
    page keep every advance but only their own outlines."""
    if font.face is None:
        return 0.0
    count = font.face.glyph_count
    gids = [c[1] for c in chars]
    valid = sum(1 for g in gids if 0 <= g < count) / len(gids)
    if valid < 1:
        return valid
    hbfont, upem = font.face.font, font.face.upem
    drawn = {c[1] for c in chars if not chr(c[0]).isspace()} if ink else set()
    inked = sum(1 for g in drawn if (e := hbfont.get_glyph_extents(g)) is not None and e.width)
    share = 1.0 if drawn and inked == len(drawn) else 0.0  # a share would favour the largest subset
    if len(chars) < 2:
        return valid + share
    agree = total = 0
    for a, b in zip(chars, chars[1:], strict=False):
        dx = abs(b[2][0] - a[2][0])
        predicted = hbfont.get_glyph_h_advance(a[1]) * size / upem
        if dx == 0 and predicted == 0:
            continue
        total += 1
        agree += abs(dx - predicted) <= 0.5 + 0.03 * predicted
    return valid + (agree / total if total else 0) + share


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
    return max(pool, key=lambda f: _span_score(f, chars, span["size"], ink=bool(named)))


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
    for span in page.get_texttrace():
        font = match_span_font(span, on_page)
        if font is None:
            unmatched.add(span["font"])
        invisible = span.get("type") == INVISIBLE_SPAN or span.get("opacity", 1) == 0
        color = span.get("color")
        color_int = None
        if isinstance(color, (tuple, list)) and len(color) == 3:
            color_int = (round(color[0] * 255) << 16) | (round(color[1] * 255) << 8) | round(color[2] * 255)
        first = len(glyphs)
        for cp, gid, origin, bbox in span["chars"]:
            if rotation is not None:
                origin, bbox = pymupdf.Point(origin) * rotation, pymupdf.Rect(bbox) * rotation
            ch = chr(cp) if cp >= 0 else ""
            if gid < 0 and len(glyphs) > first and ch:
                # more characters of the previous glyph's ToUnicode value (a ligature such as لا)
                glyphs[-1].unicode += ch
                if font is not None and collect and not invisible:
                    font.chars.append(ch)
                continue
            fp = None
            if font is not None:
                if font.face is not None and gid >= 0:
                    fp = cache.get(font.xref, font.face.font, gid, font.face.upem)
                if collect and not invisible:
                    font.pages.add(pno)
                    font.chars.append(ch)
                    font.gids.add(gid)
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
                    invisible=invisible,
                    fingerprint=fp,
                )
            )
    return glyphs, unmatched
