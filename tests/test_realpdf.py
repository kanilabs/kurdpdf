"""Checks against the local real PDFs (PRD section 4). Skipped when the folder is missing."""

from collections import Counter

import pytest

from kurdpdf import FontClass, KurdPDF, PageMethod
from kurdpdf.text.lexicon import import_lexicon, load_lexicon

from .conftest import REAL_PDFS

pytestmark = pytest.mark.realpdf


def classes(name, pages=None):
    doc = KurdPDF(REAL_PDFS / name).extract(pages=pages)
    return doc, Counter(f.font_class for f in doc.fonts)


def test_scanned_sample():
    doc, _ = classes("0001.pdf")
    assert all(p.method == PageMethod.NO_TEXT for p in doc.pages)


def test_scanned_sample_is_read_by_ocr(ckb_tessdata):
    page = KurdPDF(REAL_PDFS / "0001.pdf", tessdata=ckb_tessdata).extract().pages[0]
    assert page.method == PageMethod.OCR and page.ocr.confidence > 0.6
    assert "منداڵ" in page.resolved and "ئەگەر" in page.resolved
    assert [b.kind for b in page.blocks].count("paragraph") >= 1


def test_page_with_many_unresolved_lines_is_read_by_ocr(ckb_tessdata):
    # rezman.pdf: an opaque font leaves a third of the glyphs unresolved, spread over most lines
    plain = KurdPDF(REAL_PDFS / "rezman.pdf", ocr="never").extract(pages=[2]).pages[0]
    page = KurdPDF(REAL_PDFS / "rezman.pdf", tessdata=ckb_tessdata).extract(pages=[2]).pages[0]
    assert plain.method == PageMethod.RECOVERED and "بناغەی وشەکان" not in plain.resolved
    assert page.method == PageMethod.OCR and "بناغەی وشەکان" in page.resolved
    assert page.raw == plain.raw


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


def test_driver_downloaded_alik_and_latin_fonts_are_read_by_glyph_order():
    # MSTT31 Type 1/CFF fonts named G05...: the body and headings by Ali-K's glyph order, numbers by the
    # Macintosh order; before, every line went to OCR
    k = KurdPDF(REAL_PDFS / "چاوه_كانی بوزورگ عه_له_وی  ئازاد به_رزنجی...46_1.pdf", ocr="never")
    doc = k.extract(pages=[5, 21])
    by_class = Counter(f.font_class for f in k.fonts())
    assert by_class[FontClass.C4] >= 6 and by_class[FontClass.LATIN] >= 2
    assert all(p.method == PageMethod.RECOVERED for p in doc.pages)
    assert "ئازاد بەرزنجی" in doc.pages[0].text and "www.sardam.net" in doc.pages[0].text
    assert "1941" in doc.pages[1].text and "بوزورگ عەلەوی" in doc.pages[1].text
    assert all(p.coverage > 0.98 and p.sources.get("legacy", 0) > 250 for p in doc.pages)


@pytest.fixture(scope="module")
def local_atlas(tmp_path_factory):
    from kurdpdf.glyphs.atlas import build

    from .conftest import ROOT

    fonts = ROOT / "temp" / "fonts" / "unicode-kurdish"
    if not fonts.is_dir():
        pytest.skip("temp/fonts/unicode-kurdish is missing")
    atlas, _ = build([fonts])
    return atlas


def test_indesign_textbook_verifies(local_atlas):
    doc = KurdPDF(REAL_PDFS / "کوردی پۆلی نۆیەم.pdf", atlas=local_atlas).extract(pages=list(range(5, 15)))
    scores = [p.verification for p in doc.pages if p.verification is not None]
    assert scores and min(scores) >= 0.95
    assert all(p.coverage == 1.0 for p in doc.pages if p.glyph_count)


def test_word_sequential_tounicode_is_c2():
    doc, c = classes("rezman.pdf", pages=[2, 3])
    assert c[FontClass.C2]
    assert any("joining forms" in f.evidence for f in doc.fonts if f.font_class == FontClass.C2)


@pytest.fixture(scope="module")
def word_list(tmp_path_factory):
    bundles = sorted((REAL_PDFS.parent / "temp" / "data" / "zimankit-lexicon").glob("zimankit-lexicon-*.tar.zst"))
    if not bundles:
        pytest.skip("no local zimankit lexicon bundle")
    dest, _ = import_lexicon(bundles[-1], tmp_path_factory.mktemp("lexicon") / "lexicon-ckb.tsv.gz")
    return load_lexicon(dest)


def test_broken_word_map_letters_are_chosen_with_the_word_list(word_list):
    doc = KurdPDF(REAL_PDFS / "rezman.pdf", lexicon=word_list, ocr="never").extract(pages=[3, 4])
    for page in doc.pages:
        assert page.sources.get("wordlist", 0) > 400 and page.coverage >= 0.9
    text = doc.pages[0].resolved
    assert "بەرهەمهێنرێت" in text and "هاوکات" in text and "فەرهەنگیی" in text
    plain = KurdPDF(REAL_PDFS / "rezman.pdf", ocr="never").extract(pages=[3])  # no word list imported
    assert any(w.code == "wordlist-needed" for w in plain.warnings)
    assert "wordlist" not in plain.pages[0].sources


def test_alik_book_reads_through_legacy_table():
    doc = KurdPDF(REAL_PDFS / "Adabiyat-pdf4kurd75.pdf").extract(pages=[10, 11, 12])
    assert any("legacy table ali-k" in f.evidence for f in doc.fonts if f.font_class == FontClass.C4)
    for page in doc.pages:
        assert page.coverage >= 0.99 and page.sources.get("legacy", 0) > 2000
    assert "بەڵام" in doc.pages[0].resolved


def test_rotated_distiller_book_reads_in_lines():
    doc = KurdPDF(REAL_PDFS / "برایانی کارامازۆف (2)...6_1.pdf").extract(pages=[7])
    page = doc.pages[0]  # /Rotate 90: glyph positions must be turned before ordering
    assert page.coverage >= 0.95 and "گرووشنكا" in page.resolved


def test_textbook_running_heads_and_page_numbers_are_furniture():
    doc = KurdPDF(REAL_PDFS / "کوردی پۆلی نۆیەم.pdf").extract(pages=[10, 11, 12, 13])
    for page in doc.pages:
        lines = page.resolved.split("\n")
        furniture = {(b.furniture, lines[b.start]) for b in page.blocks if b.kind == "furniture"}
        assert ("page-number", str(page.number)) in furniture
        assert any(kind == "header-footer" for kind, _ in furniture)
        assert any(b.kind == "paragraph" for b in page.blocks)


def test_two_book_pages_on_one_sheet_read_right_page_first():
    doc = KurdPDF(REAL_PDFS / "برایانی کارامازۆف (2)...6_1.pdf").extract(pages=[7])
    lines = doc.pages[0].resolved.split("\n")
    numbers = [lines[b.start] for b in doc.pages[0].blocks if b.furniture == "page-number"]
    assert numbers == ["٦٠٥", "٦٠٦"]  # the right-hand page comes first in a right-to-left book


def test_journal_columns_on_shared_baselines_are_split():
    # rezman.pdf: two justified columns whose lines share baselines; read across they were one line
    doc = KurdPDF(REAL_PDFS / "rezman.pdf", ocr="never").extract(pages=[3, 6])
    for page in doc.pages:
        lines = page.resolved.split("\n")
        assert len(lines) > 70 and max(len(line) for line in lines) < 75


def test_ruled_tables_become_table_blocks():
    shapes = {}
    for name, n in [("rezman.pdf", 9), ("کوردی پۆلی نۆیەم.pdf", 24)]:
        page = KurdPDF(REAL_PDFS / name, ocr="never").extract(pages=[n]).pages[0]
        shapes[name] = [(b.rows, b.cols) for b in page.blocks if b.kind == "table"]
    assert shapes == {"rezman.pdf": [(6, 4)], "کوردی پۆلی نۆیەم.pdf": [(12, 4)]}


def test_alik_font_with_arabic_map_in_wrong_order_reads_through_legacy_table(word_list):
    path = next((REAL_PDFS / "corpus").glob("005_*.pdf"), None)
    if path is None:
        pytest.skip("corpus/005 is not available")
    doc = KurdPDF(path, lexicon=word_list, ocr="never").extract(pages=[30, 31, 32])
    sahifa = next(f for f in doc.fonts if f.xref == 16)
    assert sahifa.font_class == FontClass.C4 and "legacy table ali-k" in sahifa.evidence
    assert all(f.font_class == FontClass.C1 for f in doc.fonts if f.xref in (5, 33))  # their maps agree
    text = doc.pages[-1].resolved
    assert "هەموو" in text and "ئێوەوەیە" in text


def test_alik_font_whose_arabic_map_mostly_agrees_reads_through_legacy_table(word_list):
    # corpus/005 page 1: Ali_K_Traditional agrees with the table above MAP_AGREE, but the word list
    # knows many more words of the table's reading; its brackets keep the map's logical values
    path = next((REAL_PDFS / "corpus").glob("005_*.pdf"), None)
    if path is None:
        pytest.skip("corpus/005 is not available")
    text = KurdPDF(path, lexicon=word_list, ocr="never").extract(pages=[1]).pages[0].text
    assert "ئەم کتێبەی بەردەستتان کۆکراوەی شەش کتێبە" in text and "نووسراوە" in text
    assert "بەناوی (ئایا قورئان پارێزراوە)؟" in text
    # Ali_K_Samik's headings (about 90 glyphs on these pages; on pages 30-32 alone too few words to decide)
    doc = KurdPDF(path, lexicon=word_list, ocr="never").extract(pages=[32, 699])
    samik = next(f for f in doc.fonts if "Samik" in f.name)
    assert samik.font_class == FontClass.C4 and "word list knows" in samik.evidence
    assert "خاوەن کتێبەکان بە قورئان دڵخۆشن" in doc.pages[0].text
    assert "پەکخستنی شاهێدی دان" in doc.pages[1].text


def test_separate_dot_glyphs_fold_into_their_letters():
    # corpus/047: Mirza subsets written with dotless bodies (U+FFFD) and dots (U+FBB2...) apart
    path = next((REAL_PDFS / "corpus").glob("047_*.pdf"), None)
    if path is None:
        pytest.skip("corpus/047 is not available")
    page = KurdPDF(path, ocr="never").extract(pages=[4]).pages[0]
    assert page.coverage == 1.0 and page.sources.get("dots", 0) > 150
    text = page.resolved
    assert "به‌موسڵمان" in text and "پارێزراوە" in text and "گه‌ر" in text
    assert "القتل" in text and "موقوف" in text and "من حاله" in text  # feh bodies, dot of final ں
    assert not any("﮲" <= c <= "﯁" or c == "�" for c in text)


def test_legacy_encoded_heh_inside_words_is_fixed_in_the_text_layer(word_list):
    # corpus/017: Unicode text typed with plain ه for ە; the page is mostly German
    path = next((REAL_PDFS / "corpus").glob("017_*.pdf"), None)
    if path is None:
        pytest.skip("corpus/017 is not available")
    page = KurdPDF(path, lexicon=word_list, ocr="never").extract(pages=[5]).pages[0]
    assert "ئهوه دهقی" in page.resolved  # the resolved layer stays as written
    assert "ئەوە دەقی ئیمەیلەکەی منە بۆ نووسەر" in page.text
    assert "Sehr geehrter Herr Martin Auer," in page.text


def test_private_use_letters_are_chosen_with_the_word_list(word_list):
    # corpus/004: UniSIRWAN Adelle subsets map ڵ ێ ڵا and medial ە to U+E000-E009; ه typed for ە
    path = next((REAL_PDFS / "corpus").glob("004_*.pdf"), None)
    if path is None:
        pytest.skip("corpus/004 is not available")
    page = KurdPDF(path, lexicon=word_list, ocr="never").extract(pages=[7]).pages[0]
    assert page.coverage >= 0.99 and page.sources.get("wordlist", 0) > 30
    resolved = page.resolved.replace("ه", "ە")  # U+E000 is drawn as medial ه but read as ە: either is right
    assert "خەڵک" in resolved and "بەڵکو" in resolved and "کـاتێک" in resolved
    assert "دەسەڵاتدارەکە" in resolved  # the ڵا ligature
    assert "خەڵک" in page.text and "دەسەڵاتدارەکە" in page.text
    plain = KurdPDF(path, ocr="never").extract(pages=[7])  # no word list imported
    assert any(w.code == "wordlist-needed" for w in plain.warnings)


def test_kurdish_letters_the_atlas_misses_are_chosen_with_the_word_list(local_atlas, word_list):
    # corpus/002: a U+FFFD subset whose Arabic letters the atlas reads; its ۆ پ چ گ ک come from
    # another design no reference font draws
    path = next((REAL_PDFS / "corpus").glob("002_*.pdf"), None)
    if path is None:
        pytest.skip("corpus/002 is not available")
    page = KurdPDF(path, atlas=local_atlas, lexicon=word_list, ocr="never").extract(pages=[35]).pages[0]
    assert page.sources.get("wordlist", 0) > 100 and page.coverage >= 0.95
    assert all(w in page.resolved for w in ("بۆ", "چەند", "کۆد"))
    assert all(w in page.resolved for w in ("دابنێیت", "دابنرێت", "کاتێک", "بەڵام"))  # spacing v marks


def test_untrusted_map_settles_a_period_drawn_like_an_apostrophe(local_atlas):
    # corpus/002: the subset's period has the outline a reference font draws for both . and '
    path = next((REAL_PDFS / "corpus").glob("002_*.pdf"), None)
    if path is None:
        pytest.skip("corpus/002 is not available")
    page = KurdPDF(path, atlas=local_atlas, ocr="never").extract(pages=[22]).pages[0]
    assert "بکە...." in page.resolved and "'" not in page.resolved


def test_symbol_font_bullets_and_boxes_are_read_by_outline():
    # corpus/016: Symbol's bullet (U+F0B7) became a word-list variable and read ە; corpus/055:
    # Wingdings' box (U+FFFD map) stayed unresolved
    paths = [next((REAL_PDFS / "corpus").glob(f"{n}_*.pdf"), None) for n in ("016", "055")]
    if None in paths:
        pytest.skip("corpus/016 or corpus/055 is not available")
    bullets = KurdPDF(paths[0], ocr="never").extract(pages=[4]).pages[0]
    assert sum(line.startswith("• (") for line in bullets.resolved.splitlines()) == 5
    boxes = KurdPDF(paths[1], ocr="never").extract(pages=[2]).pages[0]
    assert boxes.resolved.count("❑") == 4 and "❑ سێ جۆرەکەی ئەنتراکس" in boxes.resolved


def test_imposed_pages_and_sidebar_are_read_in_order():
    # corpus/055 prints four book pages on one sheet, two in each framed half, the halves sharing
    # baselines; book page 7 wraps its text round a framed sidebar
    path = next((REAL_PDFS / "corpus").glob("055_*.pdf"), None)
    if path is None:
        pytest.skip("corpus/055 is not available")
    lines = KurdPDF(path, ocr="never").extract(pages=[2]).pages[0].resolved.splitlines()
    assert [line for line in lines if line.strip().isdigit()] == ["6", "5", "8", "7"]  # folios end each page
    at = {
        key: next(i for i, line in enumerate(lines) if key in line)
        for key in ("هەیــە و ئــەو", "❑ سێ", "تووشبوون بگرێ", "پێست تووش دەکات")
    }
    assert at["هەیــە و ئــەو"] < at["❑ سێ"] < at["تووشبوون بگرێ"] < at["پێست تووش دەکات"]


def test_running_head_under_white_boxes_is_hidden():
    # corpus/050 draws the running head twice, a few points apart, and paints a white box over each
    # copy on page 6 (over one copy on page 8); the hidden copies interleaved with the shown one
    path = next((REAL_PDFS / "corpus").glob("050_*.pdf"), None)
    if path is None:
        pytest.skip("corpus/050 is not available")
    pages = KurdPDF(path, ocr="never").extract(pages=[6, 8]).pages
    assert "مرواری" not in pages[0].resolved and "لەلبەن" not in pages[0].resolved
    assert pages[1].resolved.splitlines()[0].startswith("لە بنی دەریا.. مرواری")


def test_line_drawn_twice_in_two_fonts_is_read_once():
    # corpus/030: the title line is drawn twice in place, once in a subset without outlines
    path = next((REAL_PDFS / "corpus").glob("030_*.pdf"), None)
    if path is None:
        pytest.skip("corpus/030 is not available")
    page = KurdPDF(path, ocr="never").extract(pages=[1]).pages[0]
    assert "مــــامۆستا ئـوسامە" in page.resolved and "ئئــوو" not in page.resolved


def test_arabic_names_in_kurdish_lines_keep_their_alef(word_list):
    # corpus/037: Kurdish prose quoting Arabic chains of narrators (إبن, ابن ...)
    path = REAL_PDFS / "corpus/037_20200330_20200330_1335.pdf"
    if not path.exists():
        pytest.skip("corpus/037 is not available")
    text = KurdPDF(path, lexicon=word_list, ocr="never").extract(pages=[41]).pages[0].text
    assert "إبن" in text and "ابن" in text and "ئیبن" not in text and "ئابن" not in text


def test_suffix_after_a_closing_bracket_takes_no_hamza():
    # Adabiyat-pdf4kurd2: ەوە written after the bracket that closes the word it belongs to
    text = KurdPDF(REAL_PDFS / "Adabiyat-pdf4kurd2.pdf", ocr="never").extract(pages=[5]).pages[0].text
    assert "ڕوانگە(ەوە" in text and "ڕوانگە(ئەوە" not in text


def test_kashida_stays_where_it_was_drawn_when_legacy_heh_becomes_ae():
    # Ali-K text with ه for ە drawn after a kashida: ئـهو reads ئـەو, not ئەـو
    path = REAL_PDFS / "برایانی کارامازۆف (2)...6_1.pdf"
    text = KurdPDF(path, ocr="never").extract(pages=[8]).pages[0].text
    assert text.count("ئـەو") >= 10 and "ئەـو" not in text


def test_font_with_only_quotation_marks_is_not_a_legacy_font():
    # a Unikugor subset that draws only spaces, « » ! ( ): « » are Latin-1 code points, not Ali-K
    doc = KurdPDF(REAL_PDFS / "برایانی کارامازۆف (2)...6_1.pdf", ocr="never").extract(pages=list(range(5, 25)))
    quotes = next(f for f in doc.fonts if f.xref == 250)
    assert quotes.font_class == FontClass.LATIN
    assert any(f.font_class == FontClass.C4 for f in doc.fonts)  # the book's Ali-K fonts stay C4
    assert any("«" in p.resolved and "»" in p.resolved for p in doc.pages)


def test_regular_spans_do_not_go_to_the_bold_subset():
    # Shasanam Goran regular and bold: the bold program's face names include the family name, and
    # the regular map gives some forms presentation code points; both maps are good
    doc = KurdPDF(REAL_PDFS / "corpus/037_20200330_20200330_1335.pdf", ocr="never").extract(pages=[69])
    shasanam = [f for f in doc.fonts if f.name.startswith("Shasanam") and f.font_class != FontClass.UNUSED]
    assert shasanam and all(f.font_class in (FontClass.C1, FontClass.C3) for f in shasanam)  # not C2
    assert "يملك رجل من أهل بيتي" in doc.pages[0].resolved


def test_reencoded_unicode_font_is_read_by_near_outlines(tmp_path):
    # corpus/033 embeds UnikurdWeb with coordinates moved by a unit; exact fingerprints miss the
    # initial and medial tooth letters, near outlines of the reference font find them
    from kurdpdf.glyphs.atlas import build

    from .conftest import ROOT

    ref = ROOT / "temp" / "fonts" / "unicode-kurdish" / "Unikurd_Web"
    if not ref.is_dir():
        pytest.skip("temp/fonts/unicode-kurdish/Unikurd_Web is missing")
    atlas, _ = build([ref])
    doc = KurdPDF(REAL_PDFS / "corpus" / "033_456789cvbn.pdf", atlas=atlas, ocr="never").extract(
        pages=[1], keep_glyphs=True
    )
    page = doc.pages[0]
    assert "نووسینی" in page.resolved and "وەرگێڕانی" in page.resolved
    web = {f.xref for f in doc.fonts if f.name.endswith("UnikurdWeb")}
    drawn = [g for g in page.glyphs if g.font_xref in web and not g.invisible and g.form != "mark"]
    assert drawn and not [g for g in drawn if g.source is None]


def test_halabja_family_fonts_read_through_their_legacy_table():
    # corpus/041 sets HalabjaRegular (and its +1/+2 subsets with reassigned codes), 024 NaliRegular:
    # one byte encoding drawn by different designs
    corpus = REAL_PDFS / "corpus"
    for pattern, page, words in (
        ("041_*.pdf", 31, ("بەتەواوی", "زمانناسە")),
        ("024_*.pdf", 10, ("خەیاڵات", "بەڵام", "ڕۆمانەدا", "ژیانی")),
    ):
        path = next(corpus.glob(pattern), None)
        if path is None:
            pytest.skip(f"corpus/{pattern} is not available")
        doc = KurdPDF(path, ocr="never").extract(pages=[page])
        c4 = [f for f in doc.fonts if f.font_class == FontClass.C4]
        # a +2 subset drawing only ڕ ژ ۆ (census: Latin ˙ ˛ ˘) is read by its name and outlines
        how = ("by fingerprint", "every outline in the table")
        assert c4 and all("legacy table halabja" in f.evidence and any(h in f.evidence for h in how) for f in c4)
        text = doc.pages[0].resolved.replace("ـ", "")
        assert doc.pages[0].coverage >= 0.99 and all(w in text for w in words)


def test_ali_fonts_read_by_their_family_glyph_order():
    # corpus/050 (Word, Ali-K Sahifa Bold) and 026: Word renumbers the subset codes and gives the
    # kashida and ligatures codes such as "!", but keeps the glyph IDs of the family order
    corpus = REAL_PDFS / "corpus"
    for pattern, page, words in (("050_*.pdf", 5, ("پێناسەی", "نووسینی")), ("026_*.pdf", 10, ("نووسەر", "دەوڵەمەندی"))):
        path = next(corpus.glob(pattern), None)
        if path is None:
            pytest.skip(f"corpus/{pattern} is not available")
        doc = KurdPDF(path, ocr="never").extract(pages=[page])
        assert any("glyph IDs in the family order" in f.evidence for f in doc.fonts)
        text = doc.pages[0].resolved.replace("ـ", "")
        assert doc.pages[0].coverage >= 0.99 and all(w in text for w in words)


def test_unknown_ali_k_design_read_by_glyph_order():
    # corpus/055 sets an Ali-K naskh design named TraditionalArabic that no reference font holds:
    # its glyph IDs follow the Ali-K order, and the Ali-K reading is the Sorani one (not Ali-A)
    path = next((REAL_PDFS / "corpus").glob("055_*.pdf"), None)
    if path is None:
        pytest.skip("corpus/055 is not available")
    doc = KurdPDF(path, ocr="never").extract(pages=[5])
    assert any("legacy table ali-k v1 (by glyph order" in f.evidence for f in doc.fonts)
    text = doc.pages[0].resolved.replace("ـ", "")
    assert doc.pages[0].coverage >= 0.99 and all(w in text for w in ("نەخۆشییەکە", "جۆرەکانی"))


def test_table_of_contents_leaders_in_a_symbol_cmap_font_are_latin():
    # corpus/050: Word wrote Calibri with a symbol cmap for dot leaders (… and .) and figures
    path = next((REAL_PDFS / "corpus").glob("050_*.pdf"), None)
    if path is None:
        pytest.skip("corpus/050 is not available")
    doc = KurdPDF(path, ocr="never").extract(pages=[24])
    assert [f.font_class for f in doc.fonts if f.name == "Calibri"] == [FontClass.LATIN]
    assert doc.pages[0].coverage >= 0.99


def test_empty_space_glyph_in_a_broken_map_is_blank():
    # corpus/005: Traditional Arabic,Bold maps its empty space glyph (gid 3) to ي
    path = next((REAL_PDFS / "corpus").glob("005_*.pdf"), None)
    if path is None:
        pytest.skip("corpus/005 is not available")
    doc = KurdPDF(path, ocr="never").extract(keep_glyphs=True, pages=[11, 12])
    xrefs = {f.xref for f in doc.fonts if f.name == "Traditional Arabic,Bold"}
    spaces = [g for pg in doc.pages for g in pg.glyphs or [] if g.font_xref in xrefs and g.gid == 3]
    assert spaces and all(g.source == "blank" and not g.chars for g in spaces)


def test_names_and_web_footers_in_symbol_cmap_fonts_are_latin():
    # corpus/017: Calibri,Bold author names with capitals; corpus/033: www.… footers with page numbers
    for prefix, page, name in (("017", 3, "Calibri,Bold"), ("033", 2, "TimesNewRoman")):
        path = next((REAL_PDFS / "corpus").glob(f"{prefix}_*.pdf"), None)
        if path is None:
            pytest.skip(f"corpus/{prefix} is not available")
        doc = KurdPDF(path, ocr="never").extract(pages=[page])
        assert {f.font_class for f in doc.fonts if f.name == name} == {FontClass.LATIN}


def test_allah_discretionary_ligature_read_from_the_embedded_font():
    # corpus/038: Rabar_007 keeps الله and لله under dlig; its glyph-order map gives يه
    path = next((REAL_PDFS / "corpus").glob("038_*.pdf"), None)
    if path is None:
        pytest.skip("corpus/038 is not available")
    doc = KurdPDF(path, ocr="never").extract(keep_glyphs=True)
    rabar = {f.xref for f in doc.fonts if f.name == "Rabar_007"}
    allah = [g for pg in doc.pages for g in pg.glyphs or [] if g.font_xref in rabar and g.gid == 767]
    assert len(allah) > 100 and all(g.chars == "الله" for g in allah)


def test_quran_page_fonts_are_word_glyphs_and_their_brackets_are_read():
    # corpus/038: QCF2 page fonts draw a word per glyph and map them to ligatures in sequence (مم نج)
    path = next((REAL_PDFS / "corpus").glob("038_*.pdf"), None)
    if path is None:
        pytest.skip("corpus/038 is not available")
    doc = KurdPDF(path, ocr="never").extract(pages=[3, 4])
    qcf = {f.name: f.font_class for f in doc.fonts if f.name.startswith("QCF2") and f.glyphs_used}
    assert qcf.pop("QCF2BSML") == FontClass.C3  # the basmala font draws the verse brackets
    assert qcf and set(qcf.values()) == {FontClass.C5}
    text = "\n".join(p.text for p in doc.pages)
    assert "﴿" in text and "﴾" in text
    assert not any(w in text.split() for w in ("مم", "نج", "نح", "نخ"))


def test_vowel_marks_of_ali_a_and_shadda_ligatures_are_read():
    # corpus/005: Ali-A spacing harakat (0xE4...) and Traditional Arabic,Bold shadda+kasra (one glyph)
    path = next((REAL_PDFS / "corpus").glob("005_*.pdf"), None)
    if path is None:
        pytest.skip("corpus/005 is not available")
    doc = KurdPDF(path, ocr="never").extract(keep_glyphs=True, pages=[4, 11, 12])
    names = {f.xref: f.name for f in doc.fonts}
    glyphs = [g for pg in doc.pages for g in pg.glyphs or []]
    ali = [g for g in glyphs if names.get(g.font_xref) == "Ali-A-Traditional" and g.gid in (226, 227, 228, 232)]
    assert ali and all(g.source and g.chars in ("\u064e", "\u064f", "\u0652", "\u0650") for g in ali)
    bold = [g for g in glyphs if names.get(g.font_xref) == "Traditional Arabic,Bold" and g.gid == 271]
    assert bold and all(g.chars == "\u0651\u0650" for g in bold)
    assert "کَفَرُوا" in doc.pages[0].text


def test_lam_alef_ligatures_with_hamza_are_read_by_self_shaping():
    # corpus/005: Traditional Arabic,Bold (glyph-order map) draws لأ لإ as one glyph each (gids 523-525);
    # its subset keeps a cmap, but self-shaping skipped two-letter strings
    path = next((REAL_PDFS / "corpus").glob("005_*.pdf"), None)
    if path is None:
        pytest.skip("corpus/005 is not available")
    doc = KurdPDF(path, ocr="never").extract(keep_glyphs=True, pages=[18, 31])
    names = {f.xref: f.name for f in doc.fonts}
    ligs = [
        g
        for pg in doc.pages
        for g in pg.glyphs or []
        if names.get(g.font_xref, "").endswith("Traditional Arabic,Bold") and 523 <= g.gid <= 525
    ]
    assert ligs and all(g.source == "self" and g.form == "liga" for g in ligs)
    assert {g.chars for g in ligs} <= {"\u0644\u0623", "\u0644\u0625"}


def test_second_vowel_mark_run_of_ali_a_reads_the_keys():
    # corpus/005: Ali-A-Traditional and Ali-A-Sahifa harakat at slots 0xF4-0xFE (glyph IDs 242-252)
    # were unread; Traditional draws other shadda pairs at 0xFA/0xFB, but the words follow the key
    path = next((REAL_PDFS / "corpus").glob("005_*.pdf"), None)
    if path is None:
        pytest.skip("corpus/005 is not available")
    doc = KurdPDF(path, ocr="never").extract(keep_glyphs=True, pages=[4, 428])
    names = {f.xref: f.name for f in doc.fonts}
    marks = [
        g
        for pg in doc.pages
        for g in pg.glyphs or []
        if names.get(g.font_xref, "").startswith("Ali-A") and 242 <= g.gid <= 252 and g.fingerprint
    ]
    assert len(marks) >= 10 and all(g.source == "legacy" and g.form == "mark" for g in marks)
    # shadda before the vowel, as drawn
    assert "\u0648\u064e\u0627\u0644\u0651\u064e\u0630\u0650\u064a\u0646\u064e" in doc.pages[0].resolved
    assert "\u0625\u0650\u0644\u0651\u064e\u0640\u0627" in doc.pages[0].resolved
    assert "\u062a\u064e\u062e\u064f\u0637\u0651\u064f\u0640\u0640\u0647\u064f" in doc.pages[1].resolved


def test_shadda_pairs_are_read_from_the_fonts_own_marks():
    # corpus/004: UniSIRWAN subsets draw shadda+vowel as one zero-advance glyph mapped to U+FFFD
    path = next((REAL_PDFS / "corpus").glob("004_*.pdf"), None)
    if path is None:
        pytest.skip("corpus/004 is not available")
    doc = KurdPDF(path, ocr="never").extract(keep_glyphs=True, pages=[36, 197])
    pairs = [g for g in doc.pages[1].glyphs or [] if g.gid in (1157, 1158, 1159, 1160, 1161, 1162)]
    assert len(pairs) > 20 and all(g.source == "self" and g.chars.startswith("\u0651") for g in pairs)
    assert "\u0631\u0651\u064e" in doc.pages[1].resolved  # صَرَّحَ
    assert not any(g.gid == 1159 and g.chars != "\u0651\u064e" for g in pairs)


def test_arabic_keyboard_stand_ins_are_read_in_the_text_layer(word_list):
    # corpus/052: Kurdish typed on an Arabic keyboard (ة ض ذ for ە چ ژ, يَ for ێ) with Arabic references
    path = next((REAL_PDFS / "corpus").glob("052_*.pdf"), None)
    if path is None:
        pytest.skip("corpus/052 is not available")
    page = KurdPDF(path, lexicon=word_list, ocr="never").extract(pages=[49]).pages[0]
    assert "نويَذ لة دواى كيَ" in page.resolved  # the resolved layer stays as written
    assert page.text.startswith("نوێژ لە دوای کێ بکەم")
    assert "سەرچاوەکان" in page.text
    assert "القران الکریم" in page.text and "ئالقران" not in page.text  # Arabic article words keep ال


def test_imposed_book_pages_are_read_one_after_the_other():
    # binchinekanikurd: landscape sheets with two book pages; a running head with a leader and the
    # folios with a tab run between them are rows of blank glyphs across the gutter, which kept the
    # sheet whole, so each line joined a line of both pages
    path = REAL_PDFS / "binchinekanikurd.pdf"
    if not path.exists():
        pytest.skip("binchinekanikurd.pdf is not available")
    lines = KurdPDF(path, ocr="never").extract(pages=[4]).pages[0].resolved.split("\n")
    assert lines[1] == "پێشــەکی وەرگێڕ"  # book page 7, on the right, comes first
    assert any(line.endswith("لە ئەوروپا بڕەو پێدا بێ.") for line in lines)  # its lines end on its own page
    folio = lines.index("٧")
    assert any(line.startswith("یەکـەم: زانـایی") for line in lines[folio:])  # then page 8
    assert not any(line.startswith("یەکـەم: زانـایی") for line in lines[:folio])


def test_latin_font_left_out_beside_a_same_named_subset(local_atlas):
    # Times New Roman,Bold not embedded beside an embedded subset of the same name: its glyph IDs
    # are MuPDF's stand-in's, not the subset's, and once read as letters two places back (Ucjarê kgl)
    path = REAL_PDFS / "ZİMANE KURDI05.pdf"
    if not path.exists():
        pytest.skip("ZİMANE KURDI05.pdf not present")
    page = KurdPDF(path, atlas=local_atlas, ocr="never").extract(pages=[7]).pages[0]
    assert "1- Welatê min" in page.resolved
    assert "Ucjar" not in page.resolved
    # read through the wrong font this page scored 0.44 against the engine's Latin text
    assert page.latin_agreement == 1.0
    assert not any(w.code == "latin-mismatch" for w in page.warnings)


def test_dilan_driver_fonts_are_read_by_glyph_order():
    # ڕیشەی وشە: K-Dylan-Avesta fonts a printer driver downloaded with decimal glyph names (G4, G100);
    # the hand-labelled Dilan table reads them, the ib094 subset (two-digit names only) by the order
    # its siblings confirmed. Before, every page was low coverage and withheld
    name = "ڕیشەی وشە 1.pdf"
    if not (REAL_PDFS / name).exists():
        pytest.skip(f"{name} is missing")
    k = KurdPDF(REAL_PDFS / name, ocr="never")
    doc = k.extract(pages=[19, 99])
    dylan = [f for f in k.fonts() if "Dylan" in f.name]
    assert dylan and all(f.font_class == FontClass.C4 and "legacy table dilan" in f.evidence for f in dylan)
    assert all(p.method == PageMethod.RECOVERED and p.coverage > 0.94 for p in doc.pages)
    assert "دەگەڵ" in doc.pages[0].text and "ئەڵمانیدا" in doc.pages[0].text
    assert "دەمامک" in doc.pages[1].text and "بڵاو" in doc.pages[1].text


def test_kxt_mac_arabic_fonts_are_read_by_table():
    name = "ckb-pitokekani-zimanewani.pdf"
    if not (REAL_PDFS / name).exists():
        pytest.skip(f"{name} is missing")
    k = KurdPDF(REAL_PDFS / name, ocr="never")
    doc = k.extract(pages=[20, 60])
    kxt = [f for f in k.fonts() if "KXt" in f.name]
    assert kxt and all(f.font_class == FontClass.C4 and "legacy table kxt" in f.evidence for f in kxt)
    assert all(p.method == PageMethod.RECOVERED and p.coverage > 0.95 for p in doc.pages)
    text = doc.pages[0].text + doc.pages[1].text
    assert "ئەندێ" not in text  # the initial ه glyph is هـ, not a final ه
    for word in ("هەندێ", "هیچ", "زمانی", "فۆنیم", "بەڵام", "دەکرێ"):
        assert word in text, word
