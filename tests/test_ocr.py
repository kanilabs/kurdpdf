"""OCR (phase 6): TSV parsing, line building, preprocessing, provider errors and page/line OCR.

Tests that run Tesseract need it and a Central Kurdish model (``ckb_tessdata``) and skip otherwise.
The rest use a stub provider.
"""

from __future__ import annotations

import json

import jsonschema
import pymupdf
import pytest
from PIL import Image

from kurdpdf import KurdPDF, PageMethod
from kurdpdf.converters import to_dict
from kurdpdf.layout.order import Item, Line
from kurdpdf.metrics import cer
from kurdpdf.model import Glyph, Page
from kurdpdf.ocr import OcrError, OcrWord, fix_mirrored, provider, to_lines
from kurdpdf.ocr import preprocess as pre
from kurdpdf.ocr.tesseract import parse_tsv

from .conftest import ROOT, SORANI_SAMPLE

HEADER = "level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"


def row(level, line, word, box, conf, text):
    x, y, w, h = box
    return f"{level}\t1\t1\t1\t{line}\t{word}\t{x}\t{y}\t{w}\t{h}\t{conf}\t{text}\n"


def test_parse_tsv_keeps_words_and_drops_bidi_marks():
    tsv = HEADER + row(4, 1, 0, (0, 0, 100, 20), -1, "") + row(5, 1, 1, (60, 0, 40, 20), 91.5, "‏کورد")
    tsv += row(5, 1, 2, (10, 0, 40, 20), 80, "‎زمان") + row(5, 2, 1, (10, 30, 40, 20), -1, " ")
    words = parse_tsv(tsv)
    assert [w.text for w in words] == ["کورد", "زمان"]
    assert words[0].bbox == (60, 0, 100, 20) and words[0].confidence == 0.915 and words[0].line == (1, 1, 1)


def test_to_lines_scale_offset_padding_and_mirroring():
    words = [
        OcrWord("(کورد", (140, 40, 240, 80), 0.9, (1, 1, 1)),
        OcrWord("زمان)", (40, 40, 130, 80), 0.6, (1, 1, 1)),
        OcrWord("یەکەم", (40, 140, 240, 180), 0.8, (1, 1, 2)),
    ]
    first, second = to_lines(words, 72 / 300, offset=(10, 20), pad=40)
    assert first.text == ")کورد زمان(" and first.rtl  # the visual brackets become the logical ones
    assert first.bbox == (10.0, 20.0, 58.0, 29.6)
    assert first.confidence == pytest.approx((0.9 * 5 + 0.6 * 5) / 10)
    assert second.text == "یەکەم" and second.bbox[1] > first.bbox[1]
    assert fix_mirrored("a(b)") == "a)b(" and to_lines([OcrWord("f(x)", (0, 0, 9, 9), 1, ())], 1)[0].text == "f(x)"


def test_preprocess_chain_parsing_and_geometry():
    assert pre.parse_chain(None) == pre.DEFAULT and pre.parse_chain("none") == () and pre.parse_chain("") == ()
    assert pre.parse_chain("gray, border") == ("gray", "border")
    with pytest.raises(ValueError, match="unknown preprocessing step"):
        pre.parse_chain("gray,sharpen")
    img = Image.new("RGB", (150, 100), "white")
    out, dpi, pad = pre.apply(img, ("gray", "upscale", "border"), 150)
    assert out.mode == "L" and dpi == 300 and pad == pre.BORDER
    assert out.size == (300 + 2 * pre.BORDER, 200 + 2 * pre.BORDER)
    out, dpi, pad = pre.apply(img, ("border", "upscale"), 150)  # padding added before upscaling grows with it
    assert pad == 2 * pre.BORDER and dpi == 300


def test_binarize_and_invert_dark():
    dark = Image.new("L", (64, 64), 20)
    dark.paste(230, (10, 10, 30, 30))
    inverted = pre.invert_dark(dark, 300)
    assert inverted.getpixel((0, 0)) == 235
    assert [i for i, n in enumerate(pre.binarize(dark, 300).histogram()) if n] == [0, 255]
    assert pre.otsu_threshold([10] * 50 + [0] * 150 + [10] * 56) in range(49, 200)


def test_no_tesseract_model_is_a_warning_not_a_crash(scanned_pdf, tmp_path):
    with pytest.raises(OcrError, match="install"):
        provider("auto", tmp_path)  # an empty tessdata folder
    doc = KurdPDF(scanned_pdf, tessdata=tmp_path).extract()
    assert doc.pages[0].method == PageMethod.NO_TEXT
    assert [w.code for w in doc.pages[0].warnings] == ["scanned"]
    assert [w.code for w in doc.warnings].count("ocr-unavailable") == 1
    assert "install" in next(w.message for w in doc.warnings if w.code == "ocr-unavailable")


def test_ocr_mode_is_checked(scanned_pdf):
    with pytest.raises(ValueError, match="ocr must be"):
        KurdPDF(scanned_pdf, ocr="sometimes")


class StubProvider:
    """Answers every image with one fixed line; records the image sizes and segmentation modes."""

    name, version, lang = "stub", "1", "ckb"

    def __init__(self, text="دەقی ناسراو"):
        self.text = text
        self.calls: list[tuple[tuple[int, int], int]] = []

    def recognize(self, image, psm=3):
        self.calls.append((image.size, psm))
        w, h = image.size
        return [OcrWord(self.text, (pre.BORDER, pre.BORDER, w - pre.BORDER, h - pre.BORDER), 0.9, (1, 1, 1))]


def test_scanned_page_is_read_with_a_stub_provider(scanned_pdf):
    stub = StubProvider()
    doc = KurdPDF(scanned_pdf, ocr_provider=stub).extract()
    page = doc.pages[0]
    assert page.method == PageMethod.OCR and page.resolved == "دەقی ناسراو"
    assert page.ocr.provider == "stub 1" and page.ocr.regions == 0 and page.ocr.lines == 1
    assert page.coverage is None and page.verification is None
    assert not any(w.code == "scanned" for w in page.warnings)
    assert [b.kind for b in page.blocks] == ["paragraph"]
    assert stub.calls[0][1] == 3 and doc.tools["ocr"] == "stub 1 (ckb)"
    jsonschema.validate(to_dict(doc), json.loads((ROOT / "src/kurdpdf/data/kurdpdf.schema.json").read_text()))


def test_ocr_never_and_always(scanned_pdf, latin_pdf):
    page = KurdPDF(scanned_pdf, ocr="never", ocr_provider=StubProvider()).extract().pages[0]
    assert page.method == PageMethod.NO_TEXT
    doc = KurdPDF(latin_pdf, ocr="always", ocr_provider=StubProvider("text")).extract()
    assert [p.method for p in doc.pages] == [PageMethod.OCR, PageMethod.OCR]
    assert doc.pages[0].raw.startswith("Hello")  # the raw layer is kept


def _glyph(x, source, chars="ب"):
    return Glyph(
        gid=1,
        unicode="",
        font_xref=1,
        origin=(x, 100.0),
        bbox=(x, 90.0, x + 6, 102.0),
        size=12.0,
        color=0,
        invisible=False,
        chars=chars if source else "",
        source=source,
    )


def test_lines_with_many_unresolved_glyphs_are_read_by_ocr(tmp_path):
    path = tmp_path / "blank.pdf"
    doc = pymupdf.open()
    doc.new_page()
    doc.save(path)

    def line(y, sources, text):
        return Line(
            y=y, items=[Item(text="", glyphs=[_glyph(100 + 6 * i, src) for i, src in enumerate(sources)])], text=text
        )

    good = line(100.0, ["atlas"] * 6, "بببببب")
    bad = line(130.0, [None] * 4 + ["atlas"] * 2, "بب")
    few = line(160.0, [None] + ["atlas"] * 5, "ببببب")  # one unresolved glyph is not enough
    stub = StubProvider()
    extractor = KurdPDF(path, ocr_provider=stub)
    page = Page(number=1, method=PageMethod.RECOVERED, width=595, height=842, glyph_count=15, image_count=0, raw="")
    with pymupdf.open(path) as pdf:
        weak, boxes, total = extractor._weak_lines([good, bad, few])
        assert weak == [1] and total == 3
        read = extractor._ocr_lines(pdf, page, [good, bad, few], weak, boxes)
    assert read == {1} and bad.text == "دەقی ناسراو" and good.text == "بببببب" and few.text == "ببببب"
    assert page.ocr.regions == 1 and page.ocr.lines == 1
    ((size, psm),) = stub.calls
    assert psm == 7 and size[0] > size[1]  # one line, cropped


def test_item_and_line_fields_used_by_region_ocr():
    # _ocr_lines relies on Line.items[].glyphs and Glyph.source; keep this in step with layout/order.py
    assert {"items", "text", "rtl"} <= set(Line.__dataclass_fields__)
    assert "glyphs" in Item.__dataclass_fields__


@pytest.fixture
def sorani_scan(tmp_path, shaped_pdf) -> pymupdf.Document:
    """A page that is only a 200 dpi image of Sorani text (C7)."""
    pix = pymupdf.open(shaped_pdf)[0].get_pixmap(dpi=200)
    path = tmp_path / "sorani-scan.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image(page.rect, pixmap=pix)
    doc.save(path)
    return path


def test_tesseract_reads_a_scanned_sorani_page(sorani_scan, ckb_tessdata):
    doc = KurdPDF(sorani_scan, tessdata=ckb_tessdata).extract()
    page = doc.pages[0]
    assert page.method == PageMethod.OCR and page.ocr.provider.startswith("tesseract ")
    assert page.ocr.model.startswith("ckb") and page.ocr.confidence > 0.6
    assert cer(page.resolved, SORANI_SAMPLE) <= 0.1
    assert not any(w.code in ("ocr-model", "ocr-unavailable") for w in doc.warnings)
