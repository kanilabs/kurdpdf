"""Typed document model shared by extraction, inspection and every converter (PRD FR-70)."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum


class FontClass(StrEnum):
    """How a font's text layer relates to the real characters (PRD section 5)."""

    C1 = "C1"  # Unicode font, trustworthy ToUnicode map
    C2 = "C2"  # Unicode font, wrong or missing map (U+FFFD, private use, wrong letters)
    C3 = "C3"  # Arabic presentation forms in the text layer
    C4 = "C4"  # legacy Latin/symbol-mapped Kurdish font (Ali-K, Mewlewi, ...)
    C5 = "C5"  # custom or opaque encoding (e.g. MSTT31 Type 3/1C conversions)
    C6 = "C6"  # no usable font program (not embedded, or HarfBuzz cannot load it)
    LATIN = "latin"  # no Arabic-script text (Latin, symbols, other scripts); no Kurdish recovery needed
    UNUSED = "unused"  # listed on the page but draws no glyphs


class PageMethod(StrEnum):
    RAW = "raw"  # text layer as returned by the PDF engine, not yet verified (phase 1)
    UNICODE = "unicode"  # C1 text layer, verified
    RECOVERED = "recovered"  # glyph resolution changed the text
    OCR = "ocr"
    MIXED = "mixed"
    NO_TEXT = "no-text"  # no text layer: scanned page, needs OCR (C7)


@dataclass(slots=True)
class ExtractionWarning:
    code: str
    message: str
    page: int | None = None


@dataclass(slots=True)
class FontInfo:
    """One entry of the font census (PRD FR-10)."""

    xref: int
    name: str  # BaseFont without the subset tag
    subset_tag: str | None
    internal_name: str | None  # name inside the font program (what text traces report)
    type: str  # Type0, TrueType, Type1, Type3, ...
    encoding: str
    program: str  # ttf, otf, cff, pfa, n/a ...
    embedded: bool
    to_unicode: bool
    loadable: bool  # HarfBuzz could load the program
    glyph_count: int
    upem: int
    tables: list[str]
    font_class: FontClass
    evidence: str
    pages: list[int] = field(default_factory=list)
    glyphs_used: int = 0
    distinct_fingerprints: int = 0


@dataclass(slots=True)
class Glyph:
    """One drawn glyph (PRD FR-21)."""

    gid: int
    unicode: str  # ToUnicode value as reported by the PDF engine ("" when none)
    font_xref: int | None
    origin: tuple[float, float]
    bbox: tuple[float, float, float, float]
    size: float
    color: int | None
    invisible: bool
    fingerprint: str | None = None


@dataclass(slots=True)
class Page:
    number: int  # 1-based
    method: PageMethod
    width: float
    height: float
    glyph_count: int
    image_count: int
    raw: str
    resolved: str | None = None
    text: str | None = None
    warnings: list[ExtractionWarning] = field(default_factory=list)
    glyphs: list[Glyph] | None = None

    def best_text(self) -> str:
        """The most processed text layer available."""
        for layer in (self.text, self.resolved, self.raw):
            if layer is not None:
                return layer
        return ""


@dataclass(slots=True)
class Document:
    path: str
    page_count: int
    metadata: dict[str, str]
    fonts: list[FontInfo]
    pages: list[Page]
    warnings: list[ExtractionWarning] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)
