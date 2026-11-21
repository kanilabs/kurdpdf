import json

import pytest

from kurdpdf import FontClass, KurdPDF, PageMethod
from kurdpdf.converters import to_json, to_txt
from kurdpdf.errors import (
    CorruptPDFError,
    EmptyDocumentError,
    InputError,
    LimitError,
    NotAPDFError,
    PasswordError,
)

from .conftest import SORANI_SAMPLE


def test_latin_pdf(latin_pdf):
    doc = KurdPDF(latin_pdf).extract(keep_glyphs=True)
    assert doc.page_count == 2
    assert [p.method for p in doc.pages] == [PageMethod.UNICODE, PageMethod.UNICODE]
    assert "Hello Kurdish world" in doc.pages[0].raw
    assert doc.pages[0].glyphs and doc.pages[0].glyphs[0].unicode == "H"
    assert doc.fonts[0].font_class == FontClass.LATIN
    assert not doc.fonts[0].embedded


def test_page_selection(latin_pdf):
    doc = KurdPDF(latin_pdf).extract(pages=[2])
    assert [p.number for p in doc.pages] == [2]
    with pytest.raises(InputError):
        KurdPDF(latin_pdf).extract(pages=[3])


def test_unicode_font_is_c1(unicode_pdf):
    doc = KurdPDF(unicode_pdf).extract(keep_glyphs=True)
    (font,) = [f for f in doc.fonts if f.font_class != FontClass.UNUSED]
    assert font.font_class == FontClass.C1
    assert font.embedded and font.loadable and font.to_unicode
    assert all(g.fingerprint for g in doc.pages[0].glyphs if not g.unicode.isspace())
    # insert_text has no bidi, so the raw layer is in visual order; check the letters survived
    assert set(SORANI_SAMPLE) - {" "} <= set(doc.pages[0].raw)


def test_shaped_text_is_c3(shaped_pdf):
    doc = KurdPDF(shaped_pdf).extract()
    classes = {f.font_class for f in doc.fonts}
    assert FontClass.C3 in classes
    assert any(w.code == "font-c3" for w in doc.warnings)


def test_scanned_page(scanned_pdf):
    doc = KurdPDF(scanned_pdf).extract()
    page = doc.pages[0]
    assert page.method == PageMethod.NO_TEXT
    assert page.image_count == 1
    assert [w.code for w in page.warnings] == ["scanned"]


def test_password(encrypted_pdf):
    with pytest.raises(PasswordError):
        KurdPDF(encrypted_pdf).extract()
    with pytest.raises(PasswordError):
        KurdPDF(encrypted_pdf, "wrong").extract()
    assert "secret" in KurdPDF(encrypted_pdf, "pw123").extract().pages[0].raw


def test_bad_inputs(tmp_path):
    missing = tmp_path / "missing.pdf"
    with pytest.raises(InputError):
        KurdPDF(missing).extract()
    txt = tmp_path / "a.pdf"
    txt.write_text("hello")
    with pytest.raises(NotAPDFError):
        KurdPDF(txt).extract()
    broken = tmp_path / "b.pdf"
    broken.write_bytes(b"%PDF-1.7\n" + b"\x00garbage" * 50)
    with pytest.raises((CorruptPDFError, EmptyDocumentError)):
        KurdPDF(broken).extract()


def test_limits(latin_pdf):
    with pytest.raises(LimitError):
        KurdPDF(latin_pdf, max_pages=1).extract()
    with pytest.raises(LimitError):
        KurdPDF(latin_pdf, max_file_mb=0.0001).extract()


def test_exports(latin_pdf):
    doc = KurdPDF(latin_pdf).extract(keep_glyphs=True)
    txt = to_txt(doc, page_separators=True)
    assert txt.startswith("--- page 1 ---\nHello") and "--- page 2 ---" in txt
    data = json.loads(to_json(doc))
    assert data["schema_version"] == 1
    page = data["document"]["pages"][0]
    assert page["method"] == "unicode" and page["resolved"].startswith("Hello") and "glyphs" not in page
    assert page["coverage"] == 1.0 and set(page["sources"]) == {"tounicode"}
    assert data["document"]["fonts"][0]["font_class"] == "latin"
    with_glyphs = json.loads(to_json(doc, glyphs=True, compact=True))
    assert with_glyphs["document"]["pages"][0]["glyphs"][0]["unicode"] == "H"


def test_json_keeps_kurdish_unescaped(unicode_pdf):
    out = to_json(KurdPDF(unicode_pdf).extract())
    assert "\\u06" not in out and "ک" in out
