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


# -- a font left out of the PDF beside an embedded subset of the same name -----------------------

TNR_ORDER_FONTS = (  # Times New Roman's glyph order (W=58, 1=20), not the engine stand-in's (W=56, 1=18)
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",  # with Arabic letters, so the atlas takes it
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
)
BOLD_TNR = "/Times#20New#20Roman,Bold"


def _latin_ttf():
    from pathlib import Path

    import pymupdf

    for name in TNR_ORDER_FONTS:
        path = Path(name)
        if path.is_file() and pymupdf.Font(fontfile=str(path)).has_glyph(ord("W")) != 56:
            return path
    pytest.skip("no DejaVu Sans Bold (Latin in Times New Roman's glyph order, and Arabic letters)")


def _font_resources(doc, page):
    """The xref and key path of a page's font resource dictionary ("" when it is its own object)."""
    owner, path = page.xref, "Resources"
    for key in ("Resources", "Font"):
        kind, value = doc.xref_get_key(owner, path)
        if kind == "xref":
            owner, path = int(value.split()[0]), ""
        if key == "Resources":
            path = f"{path}/Font" if path else "Font"
    return owner, path


def _stand_in_pdf(path, ttf, embedded_text="Ucjarê kgl /0 Mcncb"):
    """A page in two fonts named Times New Roman,Bold: an embedded Identity-H subset drawing
    ``embedded_text``, and a WinAnsi TrueType font left out of the PDF, without ToUnicode, drawing
    "Welatê min 12" (the engine draws it with its stand-in, whose glyph IDs are 2 lower)."""
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_font(fontname="F10", fontbuffer=ttf.read_bytes())
    page.insert_text((72, 100), embedded_text, fontname="F10", fontsize=12)
    font = doc.get_new_xref()
    doc.update_object(font, f"<</Type/Font/Subtype/TrueType/BaseFont{BOLD_TNR}/Encoding/WinAnsiEncoding>>")
    owner, key = _font_resources(doc, page)
    doc.xref_set_key(owner, f"{key}/F2" if key else "F2", f"{font} 0 R")
    stream = doc.get_new_xref()
    doc.update_object(stream, "<<>>")
    doc.update_stream(stream, b"BT /F2 12 Tf 72 140 Td (Welat\xea min 12) Tj ET")
    contents = [*page.get_contents(), stream]
    doc.xref_set_key(page.xref, "Contents", "[" + " ".join(f"{x} 0 R" for x in contents) + "]")
    doc.subset_fonts()  # drops the program's cmap, as many producers do
    for xref, *_ in page.get_fonts(full=True):
        if doc.xref_get_key(xref, "Subtype")[1] != "/Type0":
            continue
        doc.xref_set_key(xref, "BaseFont", BOLD_TNR)
        kind, kids = doc.xref_get_key(xref, "DescendantFonts")
        if kind == "array":
            doc.xref_set_key(int(kids.strip("[]").split()[0]), "BaseFont", BOLD_TNR)
    doc.save(path)
    return path


def test_font_left_out_is_not_read_through_a_same_named_subset(tmp_path, monkeypatch):
    # ZİMANE KURDI05: "1- Welatê min" read "/- Ucjarê kgl": the stand-in's glyph IDs were looked up in
    # the embedded subset's outlines, which an atlas holding that design reads as other letters
    from kurdpdf.glyphs.atlas import build

    ttf = _latin_ttf()
    atlas, _ = build([ttf])
    atlas.save(tmp_path / "atlas.json.gz")
    monkeypatch.setenv("KURDPDF_ATLAS", str(tmp_path / "atlas.json.gz"))
    pdf = _stand_in_pdf(tmp_path / "standin.pdf", ttf)
    doc = KurdPDF(pdf, ocr="never").extract(keep_glyphs=True)
    text = doc.pages[0].resolved
    assert "Welatê min 12" in text and "Ucjarê kgl /0" in text  # each font keeps its own text
    assert text.count("Ucjarê") == 1
    left_out = {f.xref for f in doc.fonts if not f.embedded}
    standin = [g for g in doc.pages[0].glyphs if g.origin[1] > 120 and g.unicode.strip()]
    assert standin and all(g.font_xref in left_out and g.fingerprint is None for g in standin)


def test_single_glyph_spans_of_a_font_left_out(tmp_path):
    # list numbers drawn alone ("1", "-") give no advances to compare: the stand-in's glyph order tells
    pdf = _stand_in_pdf(tmp_path / "standin.pdf", _latin_ttf(), embedded_text="/0+")
    import pymupdf

    from kurdpdf.pdf.runs import load_pdf_font, match_span_font

    with pymupdf.open(pdf) as doc:
        page = doc[0]
        fonts = [load_pdf_font(doc, e) for e in page.get_fonts(full=True)]
        embedded = next(f for f in fonts if f.face is not None)
        left_out = next(f for f in fonts if f.face is None)
        for cp, gid in ((ord("1"), 18), (ord("-"), 14)):
            span = {"font": "Times New Roman,Bold", "size": 12.0, "chars": [(cp, gid, (72, 140), (72, 130, 78, 142))]}
            assert match_span_font(span, fonts) is left_out
        own = next(gid for gid, text in embedded.cid_text.items() if text == "/")
        span = {"font": "Times New Roman,Bold", "size": 12.0, "chars": [(ord("/"), own, (72, 100), (72, 90, 76, 102))]}
        assert match_span_font(span, fonts) is embedded
        # glyph ID 0 (.notdef: a character the stand-in lacks) tells neither font: scored as before,
        # so Arabic digits do not make the left-out Latin font an Arabic one (binchinekanikurd ٢٤)
        span = {"font": "Times New Roman,Bold", "size": 12.0, "chars": [(0x0662, 0, (72, 100), (72, 90, 76, 102))]}
        assert match_span_font(span, fonts) is embedded


def _stand_in_atlas(tmp_path, monkeypatch, ttf):
    from kurdpdf.glyphs.atlas import build

    atlas, _ = build([ttf])
    atlas.save(tmp_path / "atlas.json.gz")
    monkeypatch.setenv("KURDPDF_ATLAS", str(tmp_path / "atlas.json.gz"))


def test_latin_agreement_of_two_fonts_with_one_name(tmp_path, monkeypatch):
    ttf = _latin_ttf()
    _stand_in_atlas(tmp_path, monkeypatch, ttf)
    page = KurdPDF(_stand_in_pdf(tmp_path / "standin.pdf", ttf), ocr="never").extract().pages[0]
    assert page.latin_agreement == pytest.approx(1.0)
    assert not any(w.code == "latin-mismatch" for w in page.warnings)


def test_latin_text_read_through_the_wrong_font_is_flagged(tmp_path, monkeypatch):
    # the bug before the fix: every span went to the embedded subset, whose outlines the atlas reads
    # as other letters (Welatê read Ucjarê); the PDF engine still reports W, so the page is flagged
    from kurdpdf.pdf import runs

    ttf = _latin_ttf()
    _stand_in_atlas(tmp_path, monkeypatch, ttf)
    pdf = _stand_in_pdf(tmp_path / "standin.pdf", ttf)
    monkeypatch.setattr(runs, "match_span_font", lambda span, fonts: next(f for f in fonts if f.face is not None))
    page = KurdPDF(pdf, ocr="never").extract().pages[0]
    assert "Ucjarê kgl /0" in page.resolved and "Welatê" not in page.resolved
    assert page.latin_agreement is not None and page.latin_agreement < 0.8
    assert any(w.code == "latin-mismatch" for w in page.warnings)


def test_latin_agreement_counts_changed_letters_of_trusted_fonts_only():
    from kurdpdf.model import FontClass, Glyph
    from kurdpdf.text.quality import LATIN_MIN, latin_agreement

    def glyph(xref, unicode, chars):
        return Glyph(0, unicode, xref, (0, 0), (0, 0, 1, 1), 10, None, False, "fp", chars, "atlas")

    good = [glyph(1, "a", "a") for _ in range(LATIN_MIN)]
    assert latin_agreement(good, {1: FontClass.LATIN}) == (1.0, LATIN_MIN)
    shifted = [glyph(1, "W", "U")] * 5 + good[5:]
    assert latin_agreement(shifted, {1: FontClass.C1}) == (0.75, LATIN_MIN)
    # a legacy font's map is Latin by design: its letters are no evidence
    assert latin_agreement(shifted, {1: FontClass.C4}) == (None, 0)
    assert latin_agreement(good[:5], {1: FontClass.LATIN}) == (None, 5)
    # figures the atlas reads by outline are corrections of the map, not misreads
    figures = [glyph(1, "5", "٥")] * 5 + good[5:]
    assert latin_agreement(figures, {1: FontClass.C1}) == (None, LATIN_MIN - 5)


def test_known_words_score_each_language_with_its_list():
    from kurdpdf.text.lexicon import Lexicon, key
    from kurdpdf.text.quality import known_ratio, known_words

    ckb = Lexicon({key(w): 1 for w in ("کوردستان", "زمانی")}, "test")
    kmr = Lexicon({key(w, "kmr"): 1 for w in ("welatê", "zimanê")}, "test", "kmr")
    lines = ["زمانی کوردستان ناوەکان", "Welatê min Zimanê Ucjar", "Hello world again"]
    counts = known_words(lines, ["ckb", "kmr", "eng"], {"ckb": ckb, "kmr": kmr}.get)
    assert counts == {"ckb": (2, 3), "kmr": (2, 4)}  # English is not scored
    assert known_ratio(counts) is None  # too few words for a ratio
    assert known_ratio({"kmr": (10, 40)}) == 0.25
    # a language whose list is only the fallback is not scored
    assert known_words(lines, ["ckb", "kmr", "eng"], {"ckb": ckb}.get) == {"ckb": (2, 3)}


def test_low_known_words_warns_and_fails_strict(tmp_path, monkeypatch):
    from kurdpdf.text.lexicon import Lexicon, key

    pdf = tmp_path / "kmr.pdf"
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    words = "Welatê min xweş e û zimanê me kurdî ye".split()
    text = "\n".join(" ".join(words) for _ in range(6))
    page.insert_font(fontname="F1", fontfile=str(_latin_ttf()))
    page.insert_text((72, 72), text, fontname="F1", fontsize=11)
    # letters two places back, as when glyph IDs are read in a font two glyphs off (W -> U, e -> c)
    shift = str.maketrans({c: chr(ord(c) - 2) for c in "abcdefghijklmnopqrstuvwxyzW" if c not in "ab"})
    shifted = "\n".join(" ".join(w.translate(shift) for w in words) for _ in range(6))
    page.insert_text((72, 300), shifted, fontname="F1", fontsize=11)
    doc.save(pdf)
    kmr = Lexicon({key(w, "kmr"): 1 for w in words}, "test", "kmr")
    ckb = Lexicon({"x": 1}, "test")
    page = KurdPDF(pdf, ocr="never", lexicon=ckb, kmr_lexicon=kmr, language="auto").extract().pages[0]
    assert page.known_words.get("kmr") and page.known_word_ratio is not None
    assert 0.3 < page.known_word_ratio < 0.7
    strict = KurdPDF(pdf, ocr="never", lexicon=ckb, kmr_lexicon=kmr, min_known_words=0.9).extract().pages[0]
    assert any(w.code == "low-known-words" for w in strict.warnings)
    from kurdpdf.cli import main

    kmr.save(tmp_path / "kmr.tsv.gz")
    ckb.save(tmp_path / "ckb.tsv.gz")
    monkeypatch.setenv("KURDPDF_LEXICON_KMR", str(tmp_path / "kmr.tsv.gz"))
    monkeypatch.setenv("KURDPDF_LEXICON", str(tmp_path / "ckb.tsv.gz"))
    args = [str(pdf), "--format", "txt", "--out", str(tmp_path / "out"), "--ocr", "never", "--overwrite", "--strict"]
    assert main([*args, "--min-known-words", "0.9"]) == 6
    assert main([*args, "--min-known-words", "0.3"]) == 0


UBUNTU_FONTS = ("/usr/share/fonts/truetype/ubuntu/Ubuntu-R.ttf", "/usr/share/fonts/TTF/Ubuntu-R.ttf")


def _same_name_pdf(path, first, second, text):
    """``text`` drawn twice, in two embedded Identity-H fonts both named /Shared: the second's glyph
    IDs draw other glyphs (Greek, Cyrillic) in the first."""
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_font(fontname="F1", fontfile=str(first))
    page.insert_font(fontname="F2", fontfile=str(second))
    page.insert_text((72, 100), text, fontname="F1", fontsize=12)
    page.insert_text((72, 140), text, fontname="F2", fontsize=12)
    page.insert_text((72, 180), text[0], fontname="F2", fontsize=12)  # one glyph: no advances to compare
    page.insert_text((72, 220), text[0], fontname="F1", fontsize=12)
    for xref, *_ in page.get_fonts(full=True):
        doc.xref_set_key(xref, "BaseFont", "/Shared")
        kind, kids = doc.xref_get_key(xref, "DescendantFonts")
        if kind == "array":
            doc.xref_set_key(int(kids.strip("[]").split()[0]), "BaseFont", "/Shared")
    doc.save(path)
    return path


def test_fonts_of_one_name_keep_their_own_glyph_ids(tmp_path, monkeypatch):
    # two embedded programs of one name: a span goes to the one whose glyphs it draws, so the second
    # font's glyph IDs are never read through the first font's outlines (which the atlas knows)
    from pathlib import Path

    import pymupdf

    second = next((Path(p) for p in UBUNTU_FONTS if Path(p).is_file()), None)
    if second is None:
        pytest.skip("no Ubuntu font (a glyph order other than DejaVu's)")
    first = _latin_ttf()
    text = "Welatê min xweş e kurdî"
    a, b = pymupdf.Font(fontfile=str(first)), pymupdf.Font(fontfile=str(second))
    assert any(a.has_glyph(ord(c)) != b.has_glyph(ord(c)) for c in text)
    _stand_in_atlas(tmp_path, monkeypatch, first)
    doc = KurdPDF(_same_name_pdf(tmp_path / "same.pdf", first, second, text), ocr="never").extract(keep_glyphs=True)
    page = doc.pages[0]
    assert page.resolved.split("\n") == [text, text, text[0], text[0]]
    assert page.latin_agreement == pytest.approx(1.0)
    rows = {}
    for g in page.glyphs:
        if g.unicode.strip():
            rows.setdefault(round(g.origin[1]), set()).add(g.font_xref)
    assert all(len(xrefs) == 1 for xrefs in rows.values()) and len(set().union(*rows.values())) == 2
    first_rows, second_rows = sorted(rows, key=lambda y: y)[0::3], sorted(rows)[1:3]
    assert rows[first_rows[0]] == rows[first_rows[1]] and rows[second_rows[0]] == rows[second_rows[1]]


def test_identity_tounicode_is_read_glyph_by_glyph():
    from kurdpdf.pdf.runs import _cmap_text

    cmap = (
        b"2 beginbfchar <0012> <002F> <013> <0031> endbfchar "  # an odd digit count reads as if a 0 led
        b"2 beginbfrange <0024> <0026> <0041> <0030> <0031> [<0061> <0062>] endbfrange"
    )
    assert _cmap_text(cmap) == {0x12: "/", 0x13: "1", 0x24: "A", 0x25: "B", 0x26: "C", 0x30: "a", 0x31: "b"}


def test_a_simple_font_takes_spans_a_type0_font_of_its_name_maps_otherwise(monkeypatch):
    from types import SimpleNamespace

    from kurdpdf.pdf import runs

    monkeypatch.setattr(runs, "_span_score", lambda *a, **k: 0)  # ties: the first font would win
    face = object()
    type0 = SimpleNamespace(names={"shared"}, basefont="Shared", face=face, cid_text={5: "x"})
    simple = SimpleNamespace(names={"shared"}, basefont="Shared", face=face, cid_text={})
    span = {"font": "Shared", "chars": [(ord("a"), 5, (0, 0), (0, 0, 1, 1))], "size": 10}
    assert runs.match_span_font(span, [type0, simple]) is simple
    # the Type0 map agreeing keeps the span with it
    agree = {**span, "chars": [(ord("x"), 5, (0, 0), (0, 0, 1, 1))]}
    assert runs.match_span_font(agree, [type0, simple]) is type0


def test_tools_record_versions_data_files_and_settings(latin_pdf, tmp_path):
    import hashlib

    from kurdpdf import __version__
    from kurdpdf.glyphs.atlas import Atlas
    from kurdpdf.text.lexicon import Lexicon

    atlas_path, words = tmp_path / "atlas.json.gz", tmp_path / "words.tsv.gz"
    Atlas().save(atlas_path)
    Lexicon({"وشە": 3, "کورد": 2}, "x").save(words)
    doc = KurdPDF(
        latin_pdf, atlas=atlas_path, lexicon=words, review_labels={"fp": "ب"}, min_coverage=0.7, language="ckb"
    ).extract()
    tools = doc.tools
    assert tools["kurdpdf"] == __version__ and tools["zimankit"]
    data = tools["data"]
    assert data["atlas"] == [
        {"path": str(atlas_path.resolve()), "sha256": hashlib.sha256(atlas_path.read_bytes()).hexdigest(), "entries": 0}
    ]
    if "lexicon" in data:  # loaded only when a page needed it
        assert data["lexicon"]["sha256"] == hashlib.sha256(words.read_bytes()).hexdigest()
    assert data["review-labels"]["labels"] == 1 and len(data["review-labels"]["sha256"]) == 64
    config = tools["config"]
    assert config["min_coverage"] == 0.7 and config["language"] == "ckb" and config["ocr"] == "auto"
    assert config["orthography"]["final-hamza"] is True
    json.loads(to_json(doc))  # serializable


def test_an_atlas_file_is_used_alone(tmp_path, monkeypatch):
    """``--atlas FILE`` replaces the user and shipped atlases; nothing else is merged in."""
    from kurdpdf.glyphs import atlas as atlas_mod

    user = tmp_path / "user.json.gz"
    atlas_mod.Atlas().save(user)
    monkeypatch.setenv("KURDPDF_ATLAS", str(user))
    other = tmp_path / "other.json.gz"
    atlas_mod.Atlas().save(other)
    extractor = KurdPDF(tmp_path / "none.pdf", atlas=other)
    assert [p for p, _ in extractor.atlas.sources] == [str(other.resolve())]
    assert [p for p, _ in KurdPDF(tmp_path / "none.pdf").atlas.sources][:1] == [str(user.resolve())]
