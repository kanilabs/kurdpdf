import pytest

from kurdpdf.model import FontClass
from kurdpdf.pdf.census import classify_font, draws_words, has_symbol_cmap, reads_as_latin


def cls(chars, name="X", embedded=True, loadable=True, **kw):
    return classify_font(chars, name=name, embedded=embedded, loadable=loadable, **kw)[0]


@pytest.mark.parametrize(
    ("chars", "expected"),
    [
        ("کوردستان وڵات", FontClass.C1),
        ("ﮐﻮﺭﺩﺳﺘﺎﻥ ﻭﻻﺕ", FontClass.C3),
        ("��� ab", FontClass.C2),
        ("", FontClass.C2),
        ("Hello world", FontClass.LATIN),
        ("ÆÉÊ ÌÍÎ ÏÐÑ", FontClass.C4),
        ("   ", FontClass.UNUSED),
        ("", FontClass.UNUSED),
        ("“”–—", FontClass.LATIN),
        ("«»! «.» «»:", FontClass.LATIN),  # quotation marks of a Kurdish text set in their own font
    ],
)
def test_classes_from_text_evidence(chars, expected):
    assert cls(chars) == expected


def test_legacy_name_breaks_ties_only_with_matching_evidence():
    assert cls("abc", name="Ali_K_Sahifa") == FontClass.C4
    assert cls("کورد", name="Ali_K_Sahifa") == FontClass.C1  # Arabic evidence wins over the name


def test_opaque_mstt_with_subset_tag():
    assert cls("��", name="MBPLVE+MSTT31c44700") == FontClass.C5


def test_unloadable_arabic_font_is_c6():
    assert cls("کورد", loadable=False, embedded=False) == FontClass.C6


def test_symbol_cmap_means_legacy():
    assert cls("abc", symbol_cmap=True) == FontClass.C4
    assert has_symbol_cmap({0xF041, 0xF042, 0x20})
    assert not has_symbol_cmap({0x41, 0x42})
    assert not has_symbol_cmap(set())


def test_symbol_cmap_latin_words_are_latin():
    # Word writes Calibri or Cambria with a symbol cmap; their text reads as words
    assert cls("compounding and derivationInflectionNounderivational", symbol_cmap=True) == FontClass.LATIN
    assert cls("Morphological Proses", symbol_cmap=True) == FontClass.LATIN  # a bold heading in its own subset
    assert cls("1ISBN-10:23 Martin AuerMartin AuerMartin Auer", symbol_cmap=True) == FontClass.LATIN  # names
    assert cls(" ".join(f"Page {n}" for n in range(324, 331)), symbol_cmap=True) == FontClass.LATIN
    assert cls("Page 324 Page 325", symbol_cmap=True) == FontClass.C4  # too few letters to tell
    assert cls("324 325 326", symbol_cmap=True) == FontClass.LATIN
    assert cls("1 www.pertwk.com  ……3 www.pertwk.com  …ًَ5 www.pertwk.com", symbol_cmap=True) == FontClass.LATIN
    # a table of contents: dot leaders (… and .) and page numbers in a symbol-cmap Calibri
    assert cls("…………………… 12 ………..……… 37 ……………. 105", symbol_cmap=True) == FontClass.LATIN
    # legacy encodings: '@' for spaces, Latin-1 letters, symbols, random case
    assert cls("52000@52004@@@@@@6@48@58@66@71", symbol_cmap=True) == FontClass.C4
    assert cls("ôåŽîívåŽïq@pìóØŠó@õóàbäŠói@@@@õóàbäŠói", symbol_cmap=True) == FontClass.C4
    assert cls("!Ä#Ä!≠#∫&!Ä∫&∫&'∂≥≥∫!≠&∫*!!∫", symbol_cmap=True) == FontClass.C4
    assert cls("xQzTkWbRmNvLpHgFdSjKcVbXzQwRtY", symbol_cmap=True) == FontClass.C4
    assert cls("compounding and derivation inflection", name="Ali_K_Sahifa", symbol_cmap=True) == FontClass.C4


def test_dot_leaders_do_not_make_a_presentation_font_latin():
    # a table of contents page: few letters, long leader runs (KURDISH.pdf page 5)
    toc = "ﺗﻄﺎﺑﻖ اﻓﻌﺎل ﻣﺘﻌﺪدي " + "." * 400 + " 18 ﺯﻣﺎﻥ ﮔﺬﺷﺘﻪ " + "." * 400 + " 19"
    assert cls(toc, symbol_cmap=True) == FontClass.C3
    assert cls("The grammar of the language " + "." * 40 + " 7", symbol_cmap=True) == FontClass.LATIN
    assert cls("….. …… " + "." * 30) == FontClass.LATIN  # a font drawing only leaders


def test_quran_page_fonts_draw_a_word_per_glyph():
    # corpus/037, 038: QCF2 page fonts give each word glyph a presentation code in sequence
    words = "ﱇ ﱈ ﱉ ﱊ ﱋ ﱌ ﭑ ﭒ"
    no_letters = {0xFB51, 0xFB52, 0xFC47, 0xFC48}
    widths = [1.6, 2.1, 0.7, 1.3, 0.9, 1.8, 2.4]
    assert draws_words(widths, words, no_letters) == 1.6
    assert draws_words([0.92, 0.85, 1.1, 1.3, 0.6, 1.05], words, no_letters)  # QCF2526: shortest words
    # fonts that draw letters: narrow glyphs, or basic letters in the cmap, or too few glyphs
    assert draws_words([0.5, 0.6, 0.45, 1.2, 0.3, 0.55], words, no_letters) is None
    assert draws_words(widths, words, no_letters | {0x0628}) is None
    assert draws_words(widths[:4], words, no_letters) is None
    assert draws_words(widths, "abc def", no_letters) is None


def test_kurmanji_with_letters_beyond_one_byte_is_latin():
    # a Kurmanji subset holding few letters, mostly ê î û: ş and ğ are in no legacy font's code page
    assert cls("beşê ziman û wêjeyê") == FontClass.LATIN
    assert cls("êêîûşê") == FontClass.LATIN
    assert cls("êêîûçê") == FontClass.C4  # Latin-1 only: still a legacy encoding
    assert cls("êêîûşê", name="Ali_K_Sahifa") == FontClass.C4  # the name says legacy


def test_kurmanji_words_with_only_latin1_letters_are_latin():
    # ZİMANE KURDI02 p12: a heading font drawing only "Tîpên dengdar:" twice on the page converted
    assert cls("Tîpên dengdar:Tîpên dengdêr:") == FontClass.LATIN
    assert cls("êêîûçê") == FontClass.C4  # no words to read
    assert cls("ÆÉÊ ÌÒ ÇêîÛ") == FontClass.C4  # Latin-1 letters Kurmanji does not write
    assert cls("Tîpên dengdar:Tîpên dengdêr:", name="Ali_K_Sahifa") == FontClass.C4


def test_labelled_phone_number_reads_as_latin():
    # 021's Thalia draws only "M: 0750 4826139" with a symbol cmap
    assert reads_as_latin("M: 0750 4826139") and reads_as_latin("Tel: 0770 123 4567")
    assert not reads_as_latin("M: 12")  # too few digits for a phone number
    assert not reads_as_latin("ÆÉ: 0750 4826139") and not reads_as_latin("abc: 1234567 x")


def test_legacy_name_hint_needs_ali_at_a_word_start():
    from kurdpdf.pdf.census import LEGACY_NAME

    assert not LEGACY_NAME.search("WSLDSE+Thalia") and not LEGACY_NAME.search("Natalia")
    assert LEGACY_NAME.search("ABCDEF+Ali-A-Samik") and LEGACY_NAME.search("Ali_K_Alwand")
