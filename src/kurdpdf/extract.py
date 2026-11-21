"""Extraction entry point: open, census, glyph runs, page text (PRD FR-70 to FR-73).

Phase 1 delivers the raw text layer, the font census and glyph runs with fingerprints. Glyph
resolution, reading order and orthography fill ``Page.resolved`` and ``Page.text`` in later phases.
"""

from __future__ import annotations

from pathlib import Path

import pymupdf

from .errors import InputError
from .glyphs.faces import face_names
from .glyphs.fingerprint import FingerprintCache
from .model import Document, ExtractionWarning, FontClass, FontInfo, Page, PageMethod
from .pdf.census import classify_font, has_symbol_cmap
from .pdf.document import open_pdf
from .pdf.runs import PdfFont, load_pdf_font, page_glyphs, split_subset

SCANNED_IMAGE_SHARE = 0.5  # image area / page area above which a text-less page counts as scanned
NEEDS_RECOVERY = {FontClass.C2, FontClass.C3, FontClass.C4, FontClass.C5, FontClass.C6}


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
    ) -> None:
        self.path = Path(path)
        self._password = password
        self._limits = {"max_pages": max_pages, "max_file_mb": max_file_mb}

    def extract(self, *, keep_glyphs: bool = False, pages: list[int] | None = None) -> Document:
        """Run extraction once. ``pages`` is a list of 1-based page numbers (default: all)."""
        doc = open_pdf(self.path, self._password, **self._limits)
        try:
            return self._extract(doc, keep_glyphs, pages)
        finally:
            doc.close()

    def fonts(self) -> list[FontInfo]:
        """Font census only (the same data as ``extract().fonts``)."""
        return self.extract().fonts

    def _extract(self, doc: pymupdf.Document, keep_glyphs: bool, wanted: list[int] | None) -> Document:
        warnings: list[ExtractionWarning] = []
        numbers = list(range(1, doc.page_count + 1))
        if wanted:
            bad = [n for n in wanted if not 1 <= n <= doc.page_count]
            if bad:
                raise InputError(f"{self.path}: page(s) {bad} out of range 1-{doc.page_count}")
            numbers = sorted(set(wanted))

        fonts: dict[int, PdfFont] = {}
        cache = FingerprintCache()
        out_pages: list[Page] = []
        for n in numbers:
            page = doc[n - 1]
            page_warn: list[ExtractionWarning] = []
            try:
                for entry in page.get_fonts(full=True):
                    if entry[0] not in fonts:
                        fonts[entry[0]] = load_pdf_font(doc, entry)
                glyphs, unmatched = page_glyphs(page, fonts, cache)
                raw = page.get_text("text")
            except Exception as exc:  # one broken page must not stop the document (FR-57)
                page_warn.append(ExtractionWarning("page-failed", f"page could not be read: {exc}", n))
                glyphs, unmatched, raw = [], set(), ""
            for name in sorted(unmatched):
                page_warn.append(ExtractionWarning("font-unmatched", f"no font program matched span font {name!r}", n))
            visible = [g for g in glyphs if not g.invisible]
            images, share = _image_share(page)
            if not visible:
                method = PageMethod.NO_TEXT
                if share >= SCANNED_IMAGE_SHARE:
                    page_warn.append(
                        ExtractionWarning("scanned", "page is an image without a text layer; OCR is needed", n))
                elif glyphs:
                    page_warn.append(
                        ExtractionWarning("invisible-text", "page has only invisible text (an existing OCR layer?)", n))
            else:
                method = PageMethod.RAW
            out_pages.append(Page(
                number=n, method=method, width=round(page.rect.width, 2), height=round(page.rect.height, 2),
                glyph_count=len(visible), image_count=images, raw=raw, warnings=page_warn,
                glyphs=glyphs if keep_glyphs else None,
            ))
            warnings.extend(page_warn)

        infos = [_font_info(f) for f in fonts.values()]
        for fi in infos:
            if fi.font_class in NEEDS_RECOVERY:
                warnings.append(ExtractionWarning(
                    f"font-{fi.font_class.value.lower()}",
                    f"{fi.name}: class {fi.font_class.value}, raw text is not reliable ({fi.evidence})",
                ))
        meta = {k: v for k, v in (doc.metadata or {}).items() if v}
        return Document(
            path=str(self.path), page_count=doc.page_count, metadata=meta,
            fonts=infos, pages=out_pages, warnings=warnings,
        )
