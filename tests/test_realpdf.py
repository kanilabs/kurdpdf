"""Checks against the local real PDFs (PRD section 4). Skipped when the folder is missing."""

from collections import Counter

import pytest

from kurdpdf import FontClass, KurdPDF, PageMethod

from .conftest import REAL_PDFS

pytestmark = pytest.mark.realpdf


def classes(name, pages=None):
    doc = KurdPDF(REAL_PDFS / name).extract(pages=pages)
    return doc, Counter(f.font_class for f in doc.fonts)


def test_scanned_sample():
    doc, _ = classes("0001.pdf")
    assert all(p.method == PageMethod.NO_TEXT for p in doc.pages)


def test_indesign_textbook_is_unicode():
    _, c = classes("کوردی پۆلی نۆیەم.pdf", pages=list(range(1, 11)))
    assert c[FontClass.C1] >= 3 and not c[FontClass.C4]


def test_legacy_fonts_are_c4():
    _, c = classes("Adabiyat-pdf4kurd2.pdf", pages=[1, 2, 3, 4])
    assert c[FontClass.C4] >= 4


def test_distiller_presentation_forms_and_alik():
    _, c = classes("برایانی کارامازۆف (2)...6_1.pdf", pages=list(range(1, 6)))
    assert c[FontClass.C3] and c[FontClass.C4]


def test_mstt_fonts_are_opaque_and_cff_loads():
    doc, c = classes("چاوه_كانی بوزورگ عه_له_وی  ئازاد به_رزنجی...46_1.pdf", pages=[2, 3, 4])
    assert c[FontClass.C5]
    assert all(f.loadable for f in doc.fonts if f.program == "cff")
