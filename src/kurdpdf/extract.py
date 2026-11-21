"""Extraction entry point: open, census, glyph runs, page text (PRD FR-70 to FR-73).

Pass 1 reads every page once for the font census and the document-local labels. Pass 2 traces
the pages again, resolves each glyph, rebuilds the reading order from positions and verifies the
result by shaping it back. Ambiguity classes are settled with the word list, and the zimankit
orthography rules make the ``text`` layer from the resolved one (phase 3).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

from .errors import InputError
from .glyphs.atlas import Atlas, default_atlas
from .glyphs.faces import face_names
from .glyphs.fingerprint import FingerprintCache
from .glyphs.gsub import check_font
from .glyphs.legacy import LegacyTable, identify, load_tables
from .glyphs.resolve import FontContext, Resolver, document_labels
from .glyphs.verify import Verifier
from .layout.blocks import LineBox, line_boxes, structure
from .layout.order import order_page
from .model import Document, ExtractionWarning, FontClass, FontInfo, Page, PageMethod
from .pdf.census import classify_font, has_symbol_cmap
from .pdf.document import open_pdf
from .pdf.runs import PdfFont, load_pdf_font, page_glyphs, split_subset
from .text.ambiguity import settle
from .text.lexicon import Lexicon, load_lexicon
from .text.orthography import Orthography, zimankit_version

SCANNED_IMAGE_SHARE = 0.5  # image area / page area above which a text-less page counts as scanned
NEEDS_RECOVERY = {FontClass.C2, FontClass.C3, FontClass.C4, FontClass.C5, FontClass.C6}
MIN_COVERAGE = 0.6  # below this the resolved layer is not used and the page stays raw (FR-25)
MIN_VERIFICATION = 0.8  # shape-back score below which a line or page is reported (FR-51)
MIN_LINE_GLYPHS = 5  # shorter lines are too noisy to report on their own


def _image_share(page: pymupdf.Page) -> tuple[int, float]:
    infos = page.get_image_info()
    area = abs(page.rect)
    covered = sum(abs(pymupdf.Rect(i["bbox"]) & page.rect) for i in infos)
    return len(infos), (covered / area if area else 0.0)


def _font_info(f: PdfFont) -> FontInfo:
    tag, name = split_subset(f.basefont)
    internal = None
    if f.face is not None:
        names = sorted(face_names(f.face))
        internal = names[0] if names else None
    cls, evidence = classify_font(
        "".join(f.chars), name=f"{f.basefont} {internal or ''}", embedded=f.embedded,
        loadable=f.face is not None, symbol_cmap=has_symbol_cmap(f.unicodes), font_type=f.type,
    )
    if f.load_error and cls not in (FontClass.UNUSED, FontClass.LATIN):
        evidence += f"; {f.load_error}"
    return FontInfo(
        xref=f.xref, name=name, subset_tag=tag, internal_name=internal, type=f.type,
        encoding=f.encoding, program=f.program, embedded=f.embedded, to_unicode=f.to_unicode,
        loadable=f.face is not None, glyph_count=f.face.glyph_count if f.face else 0,
        upem=f.face.upem if f.face else 0, tables=f.face.tables if f.face else [],
        font_class=cls, evidence=evidence, pages=sorted(f.pages), glyphs_used=len(f.gids),
        distinct_fingerprints=len(f.fingerprints),
    )


def _family(basefont: str) -> str:
    name = split_subset(basefont)[1]
    return name.split(",")[0].split("-")[0].lower()


def _check_maps(fonts: dict[int, PdfFont], infos: list[FontInfo], gid_labels: dict[int, dict[int, Counter]]):
    """Demote C1 fonts whose ToUnicode values contradict their own GSUB joining forms to C2."""
    checks = {}
    for fi in infos:
        font = fonts[fi.xref]
        if fi.font_class != FontClass.C1 or font.face is None or fi.xref not in gid_labels:
            continue
        family = _family(font.basefont)
        siblings = [f.face for f in fonts.values()
                    if f.face is not None and f.xref != fi.xref and _family(f.basefont) == family]
        check = check_font(font.face, siblings, gid_labels[fi.xref])
        if check is not None and check.wrong:
            fi.font_class = FontClass.C2
            fi.evidence = f"{fi.evidence}; {check.evidence}"
            checks[fi.xref] = check
    return checks


def _legacy_tables(fonts: dict[int, PdfFont], infos: list[FontInfo]) -> dict[int, LegacyTable]:
    """Family tables for legacy fonts (FR-37), identified by outline fingerprints, else by name.

    A font with a bad map (C2) or an opaque one (C5) whose outlines match a family is a legacy font
    and becomes C4 (a PUA ToUnicode map makes an Ali-K font look like C2). A name alone is trusted
    only for fonts already classed C4.
    """
    tables = load_tables()
    found: dict[int, LegacyTable] = {}
    for fi in infos:
        font = fonts[fi.xref]
        if fi.font_class not in (FontClass.C2, FontClass.C4, FontClass.C5):
            continue
        table, how = identify(font.fingerprints, f"{font.basefont} {fi.internal_name or ''}", tables)
        if table is None or (how == "name" and fi.font_class != FontClass.C4):
            if fi.font_class == FontClass.C4:
                fi.evidence += "; no legacy table matched"
            continue
        found[fi.xref] = table
        fi.font_class = FontClass.C4
        fi.evidence += f"; legacy table {table.family} v{table.version} (by {how})"
    return found


@dataclass(slots=True)
class _PageScan:
    """What pass 1 keeps of a page; the glyphs themselves are traced again in pass 2."""

    number: int
    width: float
    height: float
    raw: str
    images: int
    image_share: float
    visible: int
    any_glyphs: bool
    warnings: list[ExtractionWarning] = field(default_factory=list)


class KurdPDF:
    """Extract Central Kurdish text from a PDF.

    >>> result = KurdPDF("book.pdf").extract()      # doctest: +SKIP
    >>> result.fonts[0].font_class                  # doctest: +SKIP
    """

    def __init__(
        self,
        path: str | Path,
        password: str | None = None,
        *,
        max_pages: int | None = None,
        max_file_mb: float | None = None,
        atlas: Atlas | str | Path | None = None,
        mark_unresolved: bool = False,
        orthography: Orthography | bool | None = True,
        lexicon: Lexicon | str | Path | None = None,
        min_verification: float = MIN_VERIFICATION,
    ) -> None:
        self.path = Path(path)
        self._password = password
        self._limits = {"max_pages": max_pages, "max_file_mb": max_file_mb}
        self._atlas_arg = atlas
        self._atlas: Atlas | None = None
        self.mark_unresolved = mark_unresolved
        # True: the default rules; False or None: no text layer, the resolved layer is the best one
        self.orthography = Orthography() if orthography is True else (orthography or None)
        self._lexicon_arg = lexicon
        self._lexicon: Lexicon | None = None
        self.min_verification = min_verification

    @property
    def atlas(self) -> Atlas:
        if self._atlas is None:
            arg = self._atlas_arg
            self._atlas = arg if isinstance(arg, Atlas) else Atlas.load(arg) if arg else default_atlas()
        return self._atlas

    @property
    def lexicon(self) -> Lexicon:
        if self._lexicon is None:
            arg = self._lexicon_arg
            self._lexicon = arg if isinstance(arg, Lexicon) else load_lexicon(arg)
        return self._lexicon

    def extract(self, *, keep_glyphs: bool = False, pages: list[int] | None = None) -> Document:
        """Run extraction once. ``pages`` is a list of 1-based page numbers (default: all)."""
        doc = open_pdf(self.path, self._password, **self._limits)
        try:
            return self._extract(doc, keep_glyphs, pages)
        finally:
            doc.close()

    def fonts(self) -> list[FontInfo]:
        """Font census only (the same data as ``extract().fonts``)."""
        doc = open_pdf(self.path, self._password, **self._limits)
        try:
            fonts, _scans, _labels, gid_labels = self._census(
                doc, list(range(1, doc.page_count + 1)), FingerprintCache())
            infos = [_font_info(f) for f in fonts.values()]
            _check_maps(fonts, infos, gid_labels)
            _legacy_tables(fonts, infos)
            return infos
        finally:
            doc.close()

    def _numbers(self, doc: pymupdf.Document, wanted: list[int] | None) -> list[int]:
        if not wanted:
            return list(range(1, doc.page_count + 1))
        bad = [n for n in wanted if not 1 <= n <= doc.page_count]
        if bad:
            raise InputError(f"{self.path}: page(s) {bad} out of range 1-{doc.page_count}")
        return sorted(set(wanted))

    def _census(self, doc: pymupdf.Document, numbers: list[int], cache: FingerprintCache):
        """Pass 1: fonts, per-page facts and ToUnicode values seen per fingerprint."""
        fonts: dict[int, PdfFont] = {}
        scans: list[_PageScan] = []
        labels: dict[tuple[int, str], Counter] = {}
        gid_labels: dict[int, dict[int, Counter]] = {}
        for n in numbers:
            page = doc[n - 1]
            warn: list[ExtractionWarning] = []
            try:
                for entry in page.get_fonts(full=True):
                    if entry[0] not in fonts:
                        fonts[entry[0]] = load_pdf_font(doc, entry)
                glyphs, unmatched = page_glyphs(page, fonts, cache)
                raw = page.get_text("text")
            except Exception as exc:  # one broken page must not stop the document (FR-57)
                warn.append(ExtractionWarning("page-failed", f"page could not be read: {exc}", n))
                glyphs, unmatched, raw = [], set(), ""
            for name in sorted(unmatched):
                warn.append(ExtractionWarning("font-unmatched", f"no font program matched span font {name!r}", n))
            visible = 0
            for g in glyphs:
                if g.invisible:
                    continue
                visible += 1
                if g.unicode and g.font_xref is not None:
                    gid_labels.setdefault(g.font_xref, {}).setdefault(g.gid, Counter())[g.unicode] += 1
                    if g.fingerprint:
                        labels.setdefault((g.font_xref, g.fingerprint), Counter())[g.unicode] += 1
            images, share = _image_share(page)
            scans.append(_PageScan(n, round(page.rect.width, 2), round(page.rect.height, 2), raw, images, share,
                                   visible, bool(glyphs), warn))
        return fonts, scans, labels, gid_labels

    def _extract(self, doc: pymupdf.Document, keep_glyphs: bool, wanted: list[int] | None) -> Document:
        numbers = self._numbers(doc, wanted)
        cache = FingerprintCache()
        fonts, scans, label_counts, gid_labels = self._census(doc, numbers, cache)
        infos = [_font_info(f) for f in fonts.values()]
        checks = _check_maps(fonts, infos, gid_labels)
        legacy = _legacy_tables(fonts, infos)
        classes = {fi.xref: fi.font_class for fi in infos}
        atlas = self.atlas
        contexts = {x: FontContext(x, classes[x], f.face, map_check=checks.get(x), legacy=legacy.get(x))
                    for x, f in fonts.items()}
        resolver = Resolver(atlas, document_labels(label_counts, classes), contexts)
        verifier = Verifier(atlas, {x: f.face for x, f in fonts.items()})

        warnings: list[ExtractionWarning] = []
        out_pages: list[Page] = []
        laid_out: list[tuple[Page, list[LineBox]]] = []
        for scan in scans:
            page = Page(number=scan.number, method=PageMethod.RAW, width=scan.width, height=scan.height,
                        glyph_count=scan.visible, image_count=scan.images, raw=scan.raw, warnings=scan.warnings)
            if not scan.visible:
                page.method = PageMethod.NO_TEXT
                if scan.image_share >= SCANNED_IMAGE_SHARE:
                    page.warnings.append(ExtractionWarning(
                        "scanned", "page is an image without a text layer; OCR is needed", scan.number))
                elif scan.any_glyphs:
                    page.warnings.append(ExtractionWarning(
                        "invisible-text", "page has only invisible text (an existing OCR layer?)", scan.number))
                if keep_glyphs and scan.any_glyphs:
                    page.glyphs, _ = page_glyphs(doc[scan.number - 1], fonts, cache, collect=False)
            elif not any(w.code == "page-failed" for w in scan.warnings):
                boxes = self._resolve_page(doc, page, fonts, cache, resolver, verifier, keep_glyphs)
                if boxes:
                    laid_out.append((page, boxes))
            out_pages.append(page)
            warnings.extend(page.warnings)

        try:
            structure(laid_out)
        except Exception as exc:  # structure only groups lines; the text layers stay without it
            warnings.append(ExtractionWarning("structure-failed", f"paragraph detection failed: {exc}"))
        for fi in infos:
            if fi.font_class in NEEDS_RECOVERY:
                warnings.append(ExtractionWarning(
                    f"font-{fi.font_class.value.lower()}",
                    f"{fi.name}: class {fi.font_class.value} ({fi.evidence})",
                ))
        meta = {k: v for k, v in (doc.metadata or {}).items() if v}
        tools = {"zimankit": zimankit_version()} if self.orthography else {}
        if self._lexicon is not None:
            tools["lexicon"] = f"{self._lexicon.source} ({len(self._lexicon)} words)"
        return Document(
            path=str(self.path), page_count=doc.page_count, metadata=meta,
            fonts=infos, pages=out_pages, warnings=warnings, tools=tools,
        )

    def _verify(self, page: Page, lines, verifier: Verifier) -> None:
        """Shape-back score for the page, and a warning for lines below the threshold (FR-50, FR-51)."""
        matched = total = low = 0
        try:
            for line in lines:
                m, t = verifier.line(line)
                matched += m
                total += t
                if t >= MIN_LINE_GLYPHS and m / t < self.min_verification:
                    low += 1
        except Exception as exc:  # verification is a check, never a reason to lose the text
            page.warnings.append(ExtractionWarning(
                "verify-failed", f"shape-back verification failed: {exc}", page.number))
            return
        page.verification = round(matched / total, 4) if total else None
        if low:
            page.warnings.append(ExtractionWarning(
                "low-verification", f"{low} line(s) scored below {self.min_verification:.2f} when shaped back; "
                "their text may be wrong", page.number))

    def _resolve_page(self, doc, page: Page, fonts, cache, resolver: Resolver, verifier: Verifier,
                      keep_glyphs: bool) -> list[LineBox] | None:
        """Pass 2 for one page: resolve glyphs, order them, verify, choose the page method.

        Returns the line boxes behind ``page.resolved`` for paragraph detection, or None.
        """
        n = page.number
        try:
            glyphs, _ = page_glyphs(doc[n - 1], fonts, cache, collect=False)
            stats = resolver.resolve_page(glyphs)
            lines = order_page(glyphs, self.mark_unresolved)
        except Exception as exc:  # keep the raw layer when recovery fails on one page (FR-57)
            page.warnings.append(ExtractionWarning("resolve-failed", f"glyph resolution failed: {exc}", n))
            return None
        page.sources = dict(stats.sources.most_common())
        page.coverage = round(1 - stats.unresolved / stats.countable, 4) if stats.countable else None
        if keep_glyphs:
            page.glyphs = glyphs
        if page.coverage is not None and page.coverage < MIN_COVERAGE:
            page.method = PageMethod.RAW
            page.warnings.append(ExtractionWarning(
                "low-coverage", f"only {page.coverage:.0%} of the glyphs could be resolved; raw text kept", n))
            return None
        if any(g.alternatives for g in glyphs):
            settled = settle(lines, self.lexicon)
            if settled.glyphs:
                page.sources = dict(Counter(g.source for g in glyphs if not g.invisible
                                            and g.source not in (None, "blank")).most_common())
            if settled.undecided:
                page.warnings.append(ExtractionWarning(
                    "ambiguous", f"{settled.undecided} word(s) with glyphs that draw more than one letter "
                    "were not found in the word list; the Sorani default was kept", n))
        boxes = line_boxes(lines)
        page.resolved = "\n".join(b.text for b in boxes)
        self._verify(page, lines, verifier)
        if self.orthography is not None and page.resolved:
            try:
                page.text, page.languages = self.orthography.page(page.resolved)
            except Exception as exc:  # the text layer is optional; the resolved layer stays
                page.warnings.append(ExtractionWarning("orthography-failed", f"orthography rules failed: {exc}", n))
        only_map = set(page.sources) <= {"tounicode"} and not stats.replaced and not stats.partial
        page.method = PageMethod.UNICODE if only_map else PageMethod.RECOVERED
        if stats.unresolved:
            page.warnings.append(ExtractionWarning(
                "unresolved", f"{stats.unresolved} glyph(s) could not be resolved"
                + (" and are marked U+FFFD" if self.mark_unresolved else " and were left out"), n))
        if stats.replaced:
            page.warnings.append(ExtractionWarning(
                "tounicode-corrected", f"{stats.replaced} ToUnicode value(s) contradicted the glyph outline", n))
        return boxes
