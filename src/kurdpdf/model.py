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
    RAW = "raw"  # text layer as returned by the PDF engine; glyph resolution covered too little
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
    chars: str = ""  # resolved characters (FR-23); "" when unresolved or blank
    source: str | None = None  # tounicode, atlas, labels, self, name, blank; None = unresolved
    confidence: float = 0.0
    form: str = ""  # joining form when known: isol, init, medi, fina, liga, mark
    alternatives: tuple[str, ...] = ()  # other characters of an undecided ambiguity class (FR-34)


@dataclass(slots=True)
class Block:
    """A run of lines with one role (FR-49, FR-70). ``start``/``end`` index the page's text lines.

    The resolved and text layers have the same lines, so one block list serves both.
    """

    kind: str  # paragraph, heading, list, table, footnote, furniture
    start: int  # first line (0-based) of ``Page.resolved`` / ``Page.text``
    end: int  # one past the last line
    direction: str  # rtl or ltr
    level: int = 0  # heading level 1-3; 0 for other kinds
    size: float = 0.0  # median font size of the block's glyphs
    bbox: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    furniture: str = ""  # page-number, header-footer or repeated, when kind is furniture
    rows: int = 0  # table size, when kind is table
    cols: int = 0
    cells: list[tuple[int, int, int, int]] = field(default_factory=list)  # (row, col, start, end); col in reading order
    lang: str = ""  # the language most of its lines are in (zimankit code: ckb, fas, arb, eng ...), "" unknown


@dataclass(slots=True)
class OcrInfo:
    """How a page or some of its lines were read by OCR (FR-64)."""

    provider: str  # engine and version, such as "tesseract 5.5.0"
    model: str  # language model, such as "ckb"
    confidence: float  # character-weighted mean word confidence, 0..1
    lines: int  # lines that came from OCR
    regions: int  # 0 when the whole page was read, else the number of regions read
    preprocessing: str  # the image steps applied, such as "gray,upscale,otsu,border"
    raw: str  # provider output before bidi marks were removed and brackets mirrored
    reason: str = ""  # why OCR ran: scanned, low coverage, weak lines, --ocr always
    tessdata: str = ""  # the folder the model was read from
    model_sha256: str = ""  # "ckb=<sha256>" per .traineddata, "+" between models
    latin_model: str = ""  # the model that re-read weak Latin lines, when it replaced any
    latin_lines: int = 0  # lines whose reading came from the Latin model


@dataclass(slots=True)
class Page:
    number: int  # 1-based
    method: PageMethod
    width: float
    height: float
    glyph_count: int
    image_count: int
    raw: str
    resolved: str | None = None  # text rebuilt from resolved glyphs in logical order (FR-48)
    text: str | None = None  # resolved text after the orthography rules (FR-03, FR-52)
    languages: dict[str, int] = field(default_factory=dict)  # lines per language (FR-54)
    line_languages: list[str] = field(default_factory=list)  # one per line of ``resolved``; "" without letters
    coverage: float | None = None  # resolved glyphs / visible glyphs with an outline or a code (FR-25)
    sources: dict[str, int] = field(default_factory=dict)  # glyph count per resolution source
    verification: float | None = None  # shape-back score 0..1, None when nothing could be shaped (FR-50)
    latin_agreement: float | None = None  # Latin letters of trusted fonts read as the PDF reports them, 0..1
    known_word_ratio: float | None = None  # share of words the Sorani/Kurmanji word lists know, 0..1
    known_words: dict[str, list[int]] = field(default_factory=dict)  # language -> [known, words]
    warnings: list[ExtractionWarning] = field(default_factory=list)
    blocks: list[Block] = field(default_factory=list)  # paragraphs, headings, lists, furniture (FR-49)
    ocr: OcrInfo | None = None  # set when OCR produced some of the resolved text (FR-64)
    glyphs: list[Glyph] | None = None

    def best_text(self, layer: str = "best") -> str:
        """The most processed text layer available, or one named layer (raw, resolved, best)."""
        if layer == "raw":
            return self.raw
        if layer == "resolved":
            return self.resolved if self.resolved is not None else self.raw
        for value in (self.text, self.resolved, self.raw):
            if value is not None:
                return value
        return ""


@dataclass(slots=True)
class Document:
    path: str
    page_count: int
    metadata: dict[str, str]
    fonts: list[FontInfo]
    pages: list[Page]
    warnings: list[ExtractionWarning] = field(default_factory=list)
    # versions of the tools behind the text layers; ``data`` (atlas, word lists, review labels:
    # path, sha256, count) and ``config`` (the settings used) are objects
    tools: dict[str, object] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)

    # exports (FR-73); the converters read this same result (FR-72)
    def to_txt(self, **options) -> str:
        from .converters import to_txt

        return to_txt(self, **options)

    def to_markdown(self, **options) -> str:
        from .converters import to_markdown

        return to_markdown(self, **options)

    def to_docx(self, **options) -> bytes:
        from .converters import to_docx

        return to_docx(self, **options)

    def to_json(self, **options) -> str:
        from .converters import to_json

        return to_json(self, **options)
