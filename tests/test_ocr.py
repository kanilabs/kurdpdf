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
from kurdpdf.converters import export, to_dict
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


MOJIBAKE = ["ÆÍÜ×É ÚÉÏÛÜ ÑÉÍ¿Ü ×ÆÉ", "ÛÉÑÏÜ ×ÉÆÜ ÍÜÚÆ¿ ÏÉÛ", "¿ÆÍ ÚÜ×É ÑÏÛÉ ÆÜ"]


@pytest.fixture
def legacy_pdf(tmp_path):
    """Latin-1 bytes in an embedded Latin font, the way legacy Kurdish fonts are written: class C4,
    no table matches it, so none of its glyphs is resolved."""
    path = tmp_path / "legacy.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_font(fontname="AliK", fontbuffer=pymupdf.Font("helv").buffer)
    for i, text in enumerate(MOJIBAKE * 3):
        page.insert_text((72, 72 + 24 * i), text, fontname="AliK", fontsize=14)
    doc.save(path)
    return path


def test_a_legacy_page_without_a_table_is_read_by_ocr(legacy_pdf):
    doc = KurdPDF(legacy_pdf, ocr_provider=StubProvider()).extract()
    page = doc.pages[0]
    assert page.method == PageMethod.OCR and page.resolved == "دەقی ناسراو"
    assert page.ocr.reason.startswith("low-coverage: only 0% of the glyphs")
    assert "(C4, no table) 100%" in page.ocr.reason
    assert page.raw.startswith(MOJIBAKE[0])  # the raw layer is kept
    assert not any(w.code in ("low-coverage", "text-withheld") for w in page.warnings)
    jsonschema.validate(to_dict(doc), json.loads((ROOT / "src/kurdpdf/data/kurdpdf.schema.json").read_text()))


def test_a_legacy_page_without_ocr_withholds_its_mojibake(legacy_pdf):
    doc = KurdPDF(legacy_pdf, ocr="never").extract()
    page = doc.pages[0]
    assert page.method == PageMethod.RAW and page.coverage == 0.0
    assert page.resolved == "" and page.text == ""
    assert {w.code for w in page.warnings} >= {"low-coverage", "text-withheld"}
    assert page.raw.startswith(MOJIBAKE[0]) and page.best_text("raw") == page.raw
    assert page.best_text() == "" and page.best_text("resolved") == ""
    for fmt in ("txt", "md", "html"):
        assert not any(t in export(doc, fmt) for t in MOJIBAKE)
    assert MOJIBAKE[0] in export(doc, "txt", layer="raw")
    assert json.loads(export(doc, "json"))["document"]["pages"][0]["raw"].startswith(MOJIBAKE[0])


def test_min_coverage_sets_the_withholding_threshold(legacy_pdf, latin_pdf):
    page = KurdPDF(legacy_pdf, ocr="never", min_coverage=0.0).extract().pages[0]
    assert not any(w.code in ("low-coverage", "text-withheld") for w in page.warnings)
    page = KurdPDF(latin_pdf, ocr="never", min_coverage=1.0).extract().pages[0]
    assert page.resolved.startswith("Hello")  # a fully read page is never withheld


def test_ocr_record_names_the_model_folder_and_hash(tmp_path, monkeypatch):
    import hashlib
    import subprocess

    from kurdpdf.ocr import tesseract

    (tmp_path / "ckb.traineddata").write_bytes(b"model")
    listing = f'List of available languages in "{tmp_path}/" (1):\nckb\n'
    monkeypatch.setattr(tesseract, "_call", lambda *a: subprocess.CompletedProcess(a, 0, listing, ""))
    assert tesseract.data_folder(binary="tesseract") == tmp_path
    assert tesseract.data_folder(tmp_path / "x") == tmp_path / "x"
    sha = hashlib.sha256(b"model").hexdigest()
    assert tesseract.model_hashes(tmp_path, "ckb") == f"ckb={sha}"
    assert tesseract.model_hashes(tmp_path, "ckb+eng") == ""  # eng.traineddata is not there
    stub = StubProvider()
    stub.data = (str(tmp_path), f"ckb={sha}")
    with pymupdf.open() as pdf:
        pdf.new_page()
        from kurdpdf.ocr.run import read_page

        _, info = read_page(stub, pdf[0], ())
    assert info.tessdata == str(tmp_path) and info.model_sha256 == f"ckb={sha}"


class LineStub:
    """Answers each call with the next (text, confidence) of ``answers``, the last one repeated."""

    name, version = "stub", "1"

    def __init__(self, lang, *answers):
        self.lang, self.answers, self.calls = lang, list(answers), 0

    def recognize(self, image, psm=3):
        text, conf = self.answers[min(self.calls, len(self.answers) - 1)]
        self.calls += 1
        w, h = image.size
        return [OcrWord(text, (pre.BORDER, pre.BORDER, w - pre.BORDER, h - pre.BORDER), conf, (1, 1, 1))]


def test_weak_lines_take_a_clearly_better_latin_reading(scanned_pdf):
    from kurdpdf.ocr.run import read_page

    with pymupdf.open(scanned_pdf) as pdf:
        lines, info = read_page(LineStub("ckb", ("٨ا١[", 0.2)), pdf[0], pre.DEFAULT, LineStub("kmr", ("20", 0.95)))
        assert [ln.text for ln in lines] == ["20"] and not lines[0].rtl
        assert info.latin_model == "kmr" and info.latin_lines == 1
        # a confident Kurdish line is not tried; a Latin reading that is not Latin letters is not taken
        latin = LineStub("kmr", ("20", 0.95))
        lines, info = read_page(LineStub("ckb", ("دەقی ناسراو", 0.8)), pdf[0], pre.DEFAULT, latin)
        assert lines[0].text == "دەقی ناسراو" and latin.calls == 0 and info.latin_lines == 0
        lines, _ = read_page(LineStub("ckb", ("دەقی", 0.3)), pdf[0], pre.DEFAULT, LineStub("kmr", ("دەقی xy", 0.9)))
        assert lines[0].text == "دەقی"
        lines, _ = read_page(LineStub("ckb", ("ڕێ", 0.5)), pdf[0], pre.DEFAULT, LineStub("kmr", ("rê", 0.55)))
        assert lines[0].text == "ڕێ"  # not LATIN_MARGIN more confident
        lines, _ = read_page(LineStub("ckb", ("ڕێ", 0.2)), pdf[0], pre.DEFAULT, LineStub("kmr", ("ur4 ORı", 0.38)))
        assert lines[0].text == "ڕێ"  # under LATIN_MIN: junk read from Kurdish text


def test_mixed_lines_take_only_the_latin_regions_the_latin_model_reads_better():
    from kurdpdf.ocr import OcrLine, OcrWord
    from kurdpdf.ocr.run import merge_latin

    def line(words, rtl):
        return OcrLine(" ".join(w.text for w in words), (0, 0, 400, 20), 0.5, rtl, words)

    # Kurdish gloss on the right, Latin etymology on the left, page and Latin renders at other scales
    kurdish = line(
        [
            OcrWord("ئێش", (300, 0, 340, 20), 0.9),
            OcrWord("ئازار", (200, 0, 280, 20), 0.85),
            OcrWord("ڕه٢", (0, 0, 90, 20), 0.2),
        ],
        True,
    )
    latin = line(
        [
            OcrWord("xj", (1200, 0, 1360, 40), 0.3),
            OcrWord("e2rg", (800, 0, 1120, 40), 0.35),
            OcrWord("pain", (400, 0, 760, 40), 0.92),
        ],
        False,
    )
    merged = merge_latin(kurdish, latin)
    assert merged is not None and merged.rtl and merged.text == "ئێش ئازار pain"
    # Latin reading of every region: the Latin line; no region better: nothing changes
    latin_all = line([OcrWord("20", (0, 0, 40, 20), 0.95)], False)
    assert merge_latin(line([OcrWord("٨ا١[", (0, 0, 30, 20), 0.2)], True), latin_all).text == "20"
    weak = line([OcrWord("pain", (400, 0, 760, 40), 0.5)], False)
    assert merge_latin(kurdish, weak) is None


def test_auto_preprocessing_keeps_the_reading_with_most_known_words(scanned_pdf):
    from kurdpdf.ocr.preprocess import AUTO, parse_chains
    from kurdpdf.text.lexicon import Lexicon, key

    assert parse_chains("auto") == AUTO and parse_chains(None) == (pre.DEFAULT,) and parse_chains("none") == ((),)
    known = " ".join(["کوردستان", "زمانەوانی", "نووسەر"] * 8)
    junk = " ".join(["کورذستان", "زمانهوانی", "نووسهر"] * 8)
    lexicon = Lexicon({key(w): 1 for w in ("کوردستان", "زمانەوانی", "نووسەر")}, "test")
    stub = LineStub("ckb", (junk, 0.9), (known, 0.7), (junk, 0.95))
    doc = KurdPDF(scanned_pdf, ocr_provider=stub, ocr_preprocess="auto", lexicon=lexicon).extract()
    page = doc.pages[0]
    assert stub.calls == 3 and page.resolved == known
    assert page.ocr.preprocessing == "auto: gray,denoise,border" and doc.tools["config"]["ocr_preprocess"] == "auto"
    jsonschema.validate(to_dict(doc), json.loads((ROOT / "src/kurdpdf/data/kurdpdf.schema.json").read_text()))
