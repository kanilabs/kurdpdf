"""Phase 2 resolution core: atlas, resolver, position ordering, verification, map check, CER."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from types import SimpleNamespace

import pymupdf
import pytest

from kurdpdf import FontClass, KurdPDF, PageMethod
from kurdpdf.glyphs.atlas import Atlas, Entry, build, self_shape_map, shape, word_glyph
from kurdpdf.glyphs.fingerprint import outline_fingerprint
from kurdpdf.glyphs.gsub import check_map
from kurdpdf.glyphs.resolve import FontContext, Resolver
from kurdpdf.glyphs.verify import Verifier
from kurdpdf.layout.order import Item, Line, group_lines, order_line
from kurdpdf.metrics import cer, edit_distance, wer
from kurdpdf.model import Glyph

from .conftest import SORANI_SAMPLE

ZWNJ = "‌"


def glyph(chars, x, *, w=6.0, source="atlas", form="", y=100.0, size=12.0, fp=None, unicode=""):
    return Glyph(
        gid=1,
        unicode=unicode,
        font_xref=1,
        origin=(x, y),
        bbox=(x, y - 10, x + w, y + 2),
        size=size,
        color=0,
        invisible=False,
        fingerprint=fp or f"fp-{chars}-{x}",
        chars=chars,
        source=source,
        form=form,
    )


def visual(text, *, source="atlas", x=10.0):
    """Glyphs for ``text`` laid out left to right as drawn; a space leaves a gap."""
    out = []
    for ch in text:
        if ch == " ":
            x += 5
            continue
        out.append(glyph(ch, x, source=source))
        x += 6
    return out


# -- metrics -------------------------------------------------------------------------------


def test_metrics():
    assert edit_distance("kitten", "sitting") == 3
    assert cer("کورد", "کورد") == 0.0
    assert cer("کوردی  زمان", "کوردی زمان") == 0.0  # whitespace runs collapse
    assert cer("کرد", "کورد") == 0.25
    assert wer("a b c", "a x c") == pytest.approx(1 / 3)


# -- atlas ---------------------------------------------------------------------------------


def test_entry_choose():
    assert Entry({"ر": {"isol", "init"}}).choose() == ("ر", "isol")
    assert Entry({"ر": {"medi", "fina"}}).choose() == ("ر", "fina")
    assert Entry({"ب": {"isol", "init"}}).choose() == ("ب", "")
    both = Entry({"ی": {"isol"}, "ي": {"isol"}})
    assert both.ambiguous
    assert both.choose()[0] == "ی"  # Sorani letter preferred
    assert both.choose("ي")[0] == "ي"  # an agreeing hint decides


@pytest.fixture(scope="session")
def ref_atlas(sorani_font, tmp_path_factory):
    atlas, problems = build([sorani_font])
    assert not problems and len(atlas.fonts) == 1
    path = tmp_path_factory.mktemp("atlas") / "atlas.json.gz"
    atlas.save(path)
    return path


def test_atlas_lookup_and_roundtrip(ref_atlas, sorani_font):
    atlas = Atlas.load(ref_atlas)
    assert len(atlas.glyphs) > 100 and atlas.font_path(0)
    from kurdpdf.glyphs.faces import load_face

    face = load_face(sorani_font.read_bytes())
    for text, want in (("ڕ", "ڕ"), ("ێ", "ێ"), ("ڵ", "ڵ")):
        gid = shape(face.font, text)[0][0]
        entry = atlas.lookup(outline_fingerprint(face.font, gid, face.upem))
        assert entry is not None and want in entry.chars


def test_allah_ligature_is_in_the_atlas_and_the_self_shape_map(ref_atlas, sorani_font):
    from kurdpdf.glyphs.faces import load_face

    face = load_face(sorani_font.read_bytes())
    gid = word_glyph(face.font, "الله")
    if gid is None:
        pytest.skip("the test font draws no الله ligature")
    entry = Atlas.load(ref_atlas).lookup(outline_fingerprint(face.font, gid, face.upem))
    assert entry is not None and entry.chars.get("الله") == {"liga"}
    assert self_shape_map(face)[gid] == ("الله", "liga")
    assert word_glyph(face.font, "ب") is not None and word_glyph(face.font, "بب") is None


def test_shadda_with_a_vowel_is_one_mark_in_the_atlas_and_the_self_shape_map(ref_atlas, sorani_font):
    from kurdpdf.glyphs.faces import load_face

    face = load_face(sorani_font.read_bytes())
    drawn = [gid for gid, cluster in shape(face.font, "\u0640\u0651\u064e") if cluster > 0]
    if len(drawn) != 1:
        pytest.skip("the test font draws shadda and fatha apart")
    entry = Atlas.load(ref_atlas).lookup(outline_fingerprint(face.font, drawn[0], face.upem))
    assert entry is not None and entry.chars.get("\u0651\u064e") == {"mark"}
    assert self_shape_map(face)[drawn[0]] == ("\u0651\u064e", "mark")


def test_self_shape_map_reads_two_letter_ligatures(sorani_font):
    # 005's Traditional Arabic,Bold subset draws lam-alef with hamza as one glyph; it stayed unread
    from kurdpdf.glyphs.faces import load_face

    face = load_face(sorani_font.read_bytes())
    table = self_shape_map(face)
    found = 0
    for pair in ("\u0644\u0627", "\u0644\u0623", "\u0644\u0625", "\u0644\u0622"):
        if any(not face.font.get_nominal_glyph(ord(c)) for c in pair):
            continue
        drawn = [gid for gid, _ in shape(face.font, pair) if gid]
        if len(drawn) == 1:
            assert table[drawn[0]] == (pair, "liga"), pair
            found += 1
    if not found:
        pytest.skip("the test font draws no lam-alef ligature")
    one = face.font.get_nominal_glyph(ord("\u0628"))
    assert table[one][0] == "\u0628"  # single letters keep their reading


def test_keyboard_display_labels_stand_ins_as_kurdish_and_drops_sorani_code_points():
    from kurdpdf.glyphs.atlas import _label

    assert _label("ط", False) == "ط"  # an honest font keeps ط
    assert _label("ط", True) == "گ"  # ط draws گ
    assert _label("ذا", True) == "ژا"  # ذا draws ژا
    assert _label("گ", True) is None  # گ draws another letter (ط in Ali Web Traditional)
    assert _label("ە", True) is None  # ە draws nothing in Rabar_068
    assert _label("ب", True) == "ب"


def test_keyboard_display_fonts_are_found_by_contours(sorani_font):
    # Ali Web and Rabar_068 draw گ at ط's code point and ط at گ's: 005's Traditional Arabic,Bold ط read گ
    from pathlib import Path

    from kurdpdf.glyphs.atlas import keyboard_display
    from kurdpdf.glyphs.faces import load_face

    assert not keyboard_display(load_face(sorani_font.read_bytes()))
    display = Path("temp/fonts/unicode-arabic/Ali_Web_Traditional/al-web2.ttf")
    if not display.is_file():
        pytest.skip("Ali Web Traditional is not available")
    face = load_face(display.read_bytes())
    assert keyboard_display(face)
    table = self_shape_map(face)
    (drawn, _), *_ = shape(face.font, "ط")
    assert table[drawn][0] == "گ"
    (other, _), *_ = shape(face.font, "گ")
    assert other not in table


def test_shadda_pair_glyph_is_read_from_the_shadda_and_vowel_contours():
    from kurdpdf.glyphs.markpairs import Mark, _group, read_pair

    sa, sb, v = (("L", (5, 0)),), (("L", (0, 5)),), (("L", (9, 9)),)
    shadda = _group([((0, 100), sa), ((50, 100), sb)])
    fatha = Mark("\u064e", _group([((0, 150), v)]), True)
    kasra = Mark("\u0650", _group([((0, -150), v)]), False)  # same outline as fatha
    pool = [fatha, kasra]
    base = [((10, 500), sa), ((60, 500), sb)]
    assert read_pair([*base, ((10, 600), v)], [shadda], pool) == "\u0651\u064e"
    assert read_pair([*base, ((10, 400), v)], [shadda], pool) == "\u0651\u0650"
    assert read_pair(base, [shadda], pool) == ""  # no vowel
    assert read_pair([*base, ((10, 600), v), ((90, 90), sa)], [shadda], pool) == ""  # a contour left over
    assert read_pair([((10, 500), sa), ((70, 500), sb), ((10, 600), v)], [shadda], pool) == ""  # shadda torn apart


def test_unread_glyph_drawn_as_a_read_letter_plus_dots_reads_the_dotted_letter(monkeypatch):
    from types import SimpleNamespace

    from kurdpdf.glyphs import dotted

    body = ((0, 0), (("L", (400, 0)), ("L", (400, 600)), ("L", (0, 600))))  # ط's loop and stem
    dot = (("L", (80, 0)), ("L", (80, 80)), ("L", (0, 80)))
    big = (("L", (300, 0)), ("L", (300, 300)), ("L", (0, 300)))
    glyphs = {
        1: [body],  # ط, read
        2: [body, ((150, 700), dot)],  # ظ: ط's contours unmoved plus one dot above
        3: [body, ((150, -200), dot)],  # one dot below: no ط-family letter
        4: [((5, 0), body[1]), ((150, 700), dot)],  # the body moved: not drawn from ط
        5: [body, ((150, 700), big)],  # a large extra contour is no dot
        6: [body, ((150, 700), dot)],  # ظ again, but its advance differs from ط's
    }
    advances = {6: 900}
    font = SimpleNamespace(get_glyph_h_advance=lambda gid: advances.get(gid, 700))
    loaded = SimpleNamespace(font=font, face=SimpleNamespace(glyph_count=7))
    monkeypatch.setattr(dotted, "contours", lambda _, gid: glyphs.get(gid, []))
    reading = {1: ("ط", "medi")}.get
    assert dotted.dotted_letter(loaded, 2, reading) == ("ظ", "medi")
    assert [dotted.dotted_letter(loaded, g, reading) for g in (3, 4, 5, 6)] == [None] * 4
    assert dotted.dotted_letter(loaded, 2, {}.get) is None  # the base is unread


def test_dotted_siblings_take_sorani_marks_merged_dots_and_identical_outlines(monkeypatch):
    from types import SimpleNamespace

    from kurdpdf.glyphs import dotted

    reh = ((0, 0), (("L", (300, 0)), ("L", (300, 400)), ("L", (0, 400))))
    seen = ((0, 0), (("L", (600, 0)), ("L", (600, 300)), ("L", (0, 300))))
    dot = (("L", (80, 0)), ("L", (80, 80)), ("L", (0, 80)))
    pair = (("L", (200, 0)), ("L", (200, 80)), ("L", (0, 80)))  # two dots drawn as one contour
    yeh = ((0, 0), (("L", (500, 0)), ("L", (500, 200)), ("L", (0, 200))))
    glyphs = {
        1: [reh],  # ر (SakkalMajalla's, read by the word list)
        2: [reh, ((100, -200), dot)],  # ڕ: the v below
        3: [seen],  # س
        4: [seen, ((200, 450), dot), ((150, 550), pair)],  # ش with its three dots in two contours
        5: [yeh],  # ى, read
        6: [yeh],  # the same outline under another glyph id
        7: [yeh],  # read as another letter: 6 no longer has one reading
    }
    font = SimpleNamespace(get_glyph_h_advance=lambda gid: 700)
    loaded = SimpleNamespace(font=font, face=SimpleNamespace(glyph_count=8))
    monkeypatch.setattr(dotted, "contours", lambda _, gid: glyphs.get(gid, []))
    reading = {1: ("ر", "fina"), 3: ("س", "init"), 5: ("ى", "fina")}.get
    assert dotted.dotted_letter(loaded, 2, reading) == ("ڕ", "fina")
    assert dotted.dotted_letter(loaded, 4, reading) == ("ش", "init")
    assert dotted.dotted_letter(loaded, 6, reading) == ("ى", "fina")
    both = {1: ("ر", "fina"), 5: ("ى", "fina"), 7: ("ي", "fina")}.get
    assert dotted.dotted_letter(loaded, 6, both) is None


def test_map_letters_keep_the_checked_arabic_letters():
    from collections import Counter

    from kurdpdf.extract import _map_letters

    labels = {1: Counter({"د": 3}), 2: Counter({"ﻃ": 2}), 3: Counter({"1": 4}), 4: Counter({"ر": 1})}
    assert _map_letters({1, 2, 3}, labels) == {1: ("د", ""), 2: ("ط", "init")}  # 4 failed the check


# -- resolver ------------------------------------------------------------------------------


def _resolver(cls):
    atlas = Atlas()
    atlas.glyphs["fp-beh"] = Entry({"ب": {"isol"}}, {0})
    atlas.glyphs["fp-close"] = Entry({")": {"isol"}}, {0})
    return Resolver(atlas, {}, {1: FontContext(1, cls, None)})


@pytest.mark.parametrize(
    ("cls", "value", "fp", "chars", "source"),
    [
        (FontClass.C1, "ب", "fp-beh", "ب", "tounicode"),  # agrees with the atlas
        (FontClass.C1, "ت", "fp-beh", "ب", "atlas"),  # a different letter is corrected
        (FontClass.C2, "ت", "fp-beh", "ب", "atlas"),  # untrusted map: atlas decides
        (FontClass.C1, "(", "fp-close", "(", "tounicode"),  # logical value of a mirrored glyph
        (FontClass.C1, ")", "fp-close", ")", "atlas"),  # value names the drawing: mirrored later
        (FontClass.C2, "ت", "fp-unknown", "", None),  # nothing knows it: unresolved, not guessed
    ],
)
def test_resolver_sources(cls, value, fp, chars, source):
    g = glyph("", 10, source=None, fp=fp, unicode=value)
    stats = _resolver(cls).resolve_page([g])
    assert (g.chars, g.source) == (chars, source)
    assert stats.replaced == (1 if cls == FontClass.C1 and value == "ت" else 0)
    assert stats.unresolved == (source is None)


def test_untrusted_map_settles_an_outline_shared_by_punctuation():
    # 002: a Word subset (U+FFFD map) whose period has the outline a reference font draws for . and '
    atlas = Atlas()
    atlas.glyphs["fp-dot"] = Entry({".": {"isol"}, "'": {"isol"}}, {0})
    atlas.glyphs["fp-teeth"] = Entry({"ب": {"isol"}, "ت": {"isol"}}, {0})
    resolver = Resolver(atlas, {}, {1: FontContext(1, FontClass.C2, None)})
    dot = glyph("", 10, source=None, fp="fp-dot", unicode=".")
    tooth = glyph("", 20, source=None, fp="fp-teeth", unicode="ت")
    resolver.resolve_page([dot, tooth])
    assert (dot.chars, dot.source, dot.alternatives) == (".", "atlas", ())  # was '
    assert tooth.alternatives  # an untrusted map does not pick between letters


def test_readable_map_names_outlines_nothing_else_knows():
    # 033's UnikurdWeb: C2 for its U+FFFD values, the rest of its map right where the atlas misses
    atlas = Atlas()
    atlas.glyphs["fp-beh"] = Entry({"ب": {"isol"}}, {0})
    readable = Resolver(atlas, {}, {1: FontContext(1, FontClass.C2, None, map_readable=True)})
    reh = glyph("", 10, source=None, fp="fp-reh", unicode="ڕ")
    yeh = glyph("", 20, source=None, fp="fp-yeh", unicode="ﯿ")  # presentation form
    lost = glyph("", 30, source=None, fp="fp-lost", unicode="�")
    blank = glyph("", 40, source=None, fp="fp-ink", unicode=" ")
    beh = glyph("", 50, source=None, fp="fp-beh", unicode="ت")
    readable.resolve_page([reh, yeh, lost, blank, beh])
    assert [(g.chars, g.source) for g in (reh, yeh, lost, blank, beh)] == [
        ("ڕ", "tounicode"),
        ("ی", "tounicode"),
        ("", None),  # U+FFFD stays unread
        ("", None),  # a space value on an inked glyph is no reading
        ("ب", "atlas"),  # the atlas still comes first
    ]
    assert yeh.form == "medi"
    plain = glyph("", 10, source=None, fp="fp-reh", unicode="ڕ")
    _resolver(FontClass.C2).resolve_page([plain])
    assert plain.source is None  # without the flag a C2 map is not read


def test_symbol_font_glyphs_read_by_outline():
    # Symbol's bullet (U+F0B7) and Wingdings' box (U+FFFD map): signs, never a word-list letter
    ctx = FontContext(1, FontClass.C2, None)
    ctx.choices = {1: ("ە", "")}
    resolver = Resolver(Atlas(), {}, {1: ctx})
    bullet = glyph("", 10, source=None, fp="3d78c316f0cc7ee36243", unicode="")
    box = glyph("", 20, source=None, fp="b0514b0a9bc8aa808c33", unicode="�")
    resolver.resolve_page([bullet, box])
    assert [(g.chars, g.source) for g in (bullet, box)] == [("•", "symbol"), ("❑", "symbol")]
    # Ali- Arabesque's ﷺ (005, after پێغەمبەر) and writing hand (037, before an author's name)
    sign = glyph("", 30, source=None, fp="6ff4e879e1e50d32b71e", unicode="")
    hand = glyph("", 40, source=None, fp="9ed140b5e42637561966", unicode="")
    resolver.resolve_page([sign, hand])
    assert [(g.chars, g.source) for g in (sign, hand)] == [("ﷺ", "symbol"), ("✍", "symbol")]


def test_quran_verse_brackets_read_by_outline_under_a_trusted_map():
    # corpus/038: QCF2BSML (C3) maps its ornate verse brackets to shadda+vowel ligatures
    resolver = Resolver(Atlas(), {}, {1: FontContext(1, FontClass.C3, None)})
    opening = glyph("", 10, source=None, fp="ad9e12d71af5f2a79a6f", unicode="ﱡ")
    closing = glyph("", 20, source=None, fp="ea693fd763605d8879d3", unicode="ﱠ")
    resolver.resolve_page([opening, closing])
    assert [(g.chars, g.source) for g in (opening, closing)] == [("\ufd3f", "symbol"), ("\ufd3e", "symbol")]


# -- ordering ------------------------------------------------------------------------------


def text_of(glyphs):
    return order_line(glyphs).text


def test_rtl_words_and_spaces():
    assert text_of(visual("دروک نامز")) == "زمان کورد"


def test_digits_stay_left_to_right_in_rtl():
    assert text_of(visual("2024 یڵاس")) == "ساڵی 2024"
    assert text_of(visual("2.5 یڵاس")) == "ساڵی 2.5"


def test_mirrored_brackets_from_drawings():
    # the drawing of ")" on the left is the logical closing bracket of a right-to-left run
    assert text_of(visual("(دروک)")) == "(کورد)"


def test_latin_line_keeps_numbers_with_text():
    line = "Journal 6 (1), 2019"
    assert text_of(visual(line, source="tounicode")) == line


def test_blank_glyph_joiner_or_space():
    blank = dict(fp=None, source="blank")
    joiner = [glyph("ک", 18), glyph("ە", 24), glyph(ZWNJ, 24, **blank)]  # drawn over the letter
    assert text_of(joiner) == "ە" + ZWNJ + "ک"
    space = [glyph("ک", 12), glyph(ZWNJ, 18, **blank), glyph("ە", 24)]  # fills a gap
    assert text_of(space) == "ە ک"
    # a narrow filler without a value after ە (Halabja-family fonts) is neither a space nor a joiner
    filler = [glyph("ک", 12), glyph("", 18, w=0.3, **blank), glyph("ە", 18.3)]
    assert text_of(filler) == "ەک"
    wide = [glyph("ک", 12), glyph("", 18, w=4, **blank), glyph("ە", 22)]
    assert text_of(wide) == "ە ک"


def test_joining_forms_veto_space_and_add_zwnj():
    # initial form on the right joins across a gap; an isolated BEH before a letter needs ZWNJ
    assert text_of([glyph("ر", 10, form="fina"), glyph("ب", 19, form="init")]) == "بر"
    assert text_of([glyph("ک", 12), glyph("ب", 18, form="isol")]) == "ب" + ZWNJ + "ک"


def test_overdrawn_glyphs_are_dropped():
    fake_bold = [glyph("ب", 10, fp="fp-b"), glyph("ب", 10.3, fp="fp-b"), glyph("ا", 16, fp="fp-a")]
    lines = group_lines(fake_bold)
    assert len(lines) == 1 and len(lines[0]) == 2
    tatweels = [glyph("ـ", 10 + 4 * i, w=4, fp="fp-t") for i in range(4)]
    assert len(group_lines(tatweels)[0]) == 4
    # a mark with no advance, drawn four times 0.4 pt apart (KURDISH.pdf's title کــرُدی): one damma
    dammas = [glyph("ُ", 20 + d, w=0, fp="fp-u") for d in (0, 0.4, 0.0, 0.4)]
    assert len(group_lines([glyph("ر", 16, fp="fp-r"), *dammas])[0]) == 2
    # an unread zero-advance mark drawn four times counts once (its copies sent the line to OCR)
    unread = [glyph("", 20 + d, w=0, source=None, fp="fp-pua") for d in (0, 0.4, 0.2, 0.4)]
    assert len(group_lines([glyph("ر", 16, fp="fp-r"), *unread])[0]) == 2


def test_text_drawn_twice_in_two_fonts_is_read_once():
    # 030 draws a line twice in place: once in a subset whose glyphs have no outlines (resolved by
    # its map), once in a font with outlines; the copies share text, size and advance
    plain = [
        replace(glyph(ch, x), fingerprint=None, font_xref=2, source="tounicode") for ch, x in (("م", 10), ("ا", 16))
    ]
    outlined = [glyph("م", 10.2), glyph("ا", 16.2)]
    lines = group_lines(plain + outlined)
    assert len(lines) == 1 and len(lines[0]) == 2
    # a narrow ا and a wider ا piece drawn just after it (Traditional Arabic) are two glyphs
    alefs = [glyph("ا", 10, w=2.3, fp="fp-a1"), glyph("ا", 10.8, w=5.3, fp="fp-a2")]
    assert len(group_lines(alefs)[0]) == 2


def test_lines_by_baseline():
    lines = group_lines(visual("دروک", x=10) + [glyph("ب", 10, y=130)])
    assert [len(line) for line in lines] == [4, 1]


# -- joining-form map check ----------------------------------------------------------------


def test_check_map():
    groups = {n: {"init": n + 1, "fina": n + 2} for n in range(10, 80, 10)}
    labels = {}
    for i, n in enumerate(groups):
        bad = i < 3
        labels[n] = Counter({"ب": 3})
        labels[n + 1] = Counter({"ت" if bad else "ب": 2})
        labels[n + 2] = Counter({"ب": 1})
    result = check_map(groups, labels)
    assert result.checked == 7 and result.bad_groups == 3 and result.wrong
    assert 40 in result.good and 10 in result.bad
    # HEH and AE share glyphs in Kurdish fonts: not a disagreement
    assert not check_map({1: {"fina": 2}}, {1: Counter({"ه": 1}), 2: Counter({"ە": 1})}).bad_groups


# -- end to end: S-5, position ordering against the text layer ------------------------------


def _shaped(path, font, text):
    doc = pymupdf.open()
    page = doc.new_page()
    css = f"@font-face{{font-family:k;src:url({font.name});}}*{{font-family:k;font-size:16px;}}"
    page.insert_htmlbox(
        pymupdf.Rect(40, 40, 550, 300), f'<p dir="rtl">{text}</p>', css=css, archive=pymupdf.Archive(str(font.parent))
    )
    doc.save(path)
    return path


def test_shaped_pdf_is_recovered(tmp_path, sorani_font, ref_atlas):
    doc = KurdPDF(_shaped(tmp_path / "s.pdf", sorani_font, SORANI_SAMPLE), atlas=ref_atlas).extract()
    page = doc.pages[0]
    assert page.method == PageMethod.RECOVERED and page.coverage == 1.0
    assert page.verification is not None and page.verification >= 0.95
    assert cer(page.resolved, SORANI_SAMPLE) <= 0.03
    assert cer(page.resolved, SORANI_SAMPLE) < cer(page.raw, SORANI_SAMPLE)


def _verifier(readings, unicodes=None):
    atlas = Atlas()
    atlas.fonts = [{}]
    for fp, (chars, forms, fonts) in readings.items():
        atlas.glyphs[fp] = Entry({chars: set(forms)}, set(fonts))
    verifier = Verifier(atlas, {})
    if unicodes is not None:
        verifier._faces[0] = SimpleNamespace(face=SimpleNamespace(unicodes=[ord(c) for c in unicodes]))
    return verifier


def _items(*glyphs):
    return [Item([g], g.chars, kind="R", level=1) for g in glyphs]


def test_verification_needs_a_reference_font_holding_most_drawn_outlines_and_their_letters():
    items = _items(glyph("ب", 10, fp="b"), glyph("ن", 20, fp="n"), glyph("ڕ", 30, fp="r"))
    held = {"b": ("ب", ["medi"], [0]), "n": ("ن", ["fina"], [0]), "r": ("ڕ", ["init"], [0])}
    assert _verifier(held, "بنڕ")._face_for(items, "ڕنب")[0] == 0
    # a legacy font whose glyphs only partly match an atlas font is not shaped in that font
    few = {"b": ("ب", ["medi"], [0]), "n": ("ن", ["fina"], [1]), "r": ("ڕ", ["init"], [1])}
    assert _verifier(few, "بنڕ")._face_for(items, "ڕنب") is None
    # nor in a font that cannot draw every letter of the text (an Arabic font without ڕ)
    assert _verifier(held, "بن")._face_for(items, "ڕنب") is None


def test_verification_reads_alternates_as_the_drawn_glyph_but_not_other_letters():
    verifier = _verifier(
        {
            "t": ("ت", ["medi"], [0]),
            "t2": ("ت", ["init", "medi"], [0]),
            "b": ("ب", ["medi"], [0]),
            "n": ("ن", ["fina"], [0]),
        }
    )
    assert verifier._aliases(["t", "n"], ["t2", "b", "n", "x"]) == ["t", "b", "n", "x"]


def test_verification_skips_segments_with_glyphs_it_cannot_compare():
    blank = glyph("ن", 20)
    blank.fingerprint = None
    verifier = _verifier({"b": ("ب", ["medi"], [0])}, "بن")
    assert verifier.line(Line(100, _items(glyph("ب", 10, fp="b"), blank))) == (0, 0)


def test_mixed_line_with_numbers_and_brackets(tmp_path, sorani_font, ref_atlas):
    text = "ساڵی (2024) لە 15 شار"
    page = KurdPDF(_shaped(tmp_path / "m.pdf", sorani_font, text), atlas=ref_atlas).extract().pages[0]
    assert "2024" in page.resolved and " 15 " in page.resolved
    assert page.resolved.startswith("ساڵی")


def test_without_atlas_text_layer_is_kept(tmp_path, sorani_font):
    page = KurdPDF(_shaped(tmp_path / "s.pdf", sorani_font, SORANI_SAMPLE), atlas=Atlas()).extract().pages[0]
    assert page.raw  # nothing is lost when no reference font is available


def test_legacy_bracket_keeps_the_logical_value_its_arabic_map_gives():
    # corpus/005: Ali_K_Traditional's Arabic map gives "(" where the Ali-K table names the ")" drawn
    from kurdpdf.glyphs.legacy import LegacyTable

    table = LegacyTable("toy", 1, {0x29: (")", ""), 0x28: ("(", "")}, fingerprints={"fp-a": 0x29, "fp-b": 0x28})
    ctx = FontContext(1, FontClass.C4, None, legacy=table)
    resolver = Resolver(Atlas(), {}, {1: ctx})
    mapped = glyph("", 10, source=None, fp="fp-a", unicode="(")
    latin = glyph("", 20, source=None, fp="fp-b", unicode="(")  # a Latin byte map: the drawn shape
    resolver.resolve_page([mapped, latin])
    assert [(g.chars, g.source) for g in (mapped, latin)] == [("(", "tounicode"), ("(", "legacy")]


def test_sibling_gsub_needs_outlines_drawn_at_the_same_ids(monkeypatch):
    # two subsets of one name with equal glyph counts: equal ids say nothing until both fonts draw
    # outlines at them, and those outlines agree
    from types import SimpleNamespace

    from kurdpdf.glyphs import gsub

    def face(name, drawn, tables=("cmap",)):
        return SimpleNamespace(font=(name, drawn), kind="sfnt", tables=list(tables), glyph_count=50, upem=1000)

    def fingerprint(font, gid, upem):
        name, drawn = font
        return drawn.get(gid)

    monkeypatch.setattr(gsub, "outline_fingerprint", fingerprint)
    subset = face("a", {7: "x", 9: "y", 11: "z"})
    apart = face("b", {20: "p", 21: "q", 22: "r"}, ("cmap", "GSUB"))  # other glyphs, never the same ids
    assert gsub.gsub_provider(subset, [apart]) is None
    clash = face("c", {7: "p", 9: "q", 11: "r"}, ("cmap", "GSUB"))  # other glyphs at the same ids
    assert gsub.gsub_provider(subset, [clash]) is None
    aligned = face("d", {7: "x", 9: "y", 11: "z", 30: "w"}, ("cmap", "GSUB"))
    assert gsub.gsub_provider(subset, [apart, clash, aligned]) is aligned
