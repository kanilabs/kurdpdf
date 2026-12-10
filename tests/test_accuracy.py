"""Phase 10 accuracy: letters of a broken ToUnicode map chosen with the word list."""

from __future__ import annotations

from collections import Counter
from types import SimpleNamespace

from kurdpdf import extract
from kurdpdf.extract import PUA_CANDIDATES, UNKNOWN_FOUND, _pua_variables, _unknown_variables
from kurdpdf.glyphs.atlas import Atlas
from kurdpdf.glyphs.dots import FEH, TOOTH, body_letters, compose_dots, compose_unread_marks, place_marks, unread_side
from kurdpdf.glyphs.faces import load_face
from kurdpdf.glyphs.gsub import Variable, check_map
from kurdpdf.glyphs.legacy import MAP_AGREE, LegacyTable, map_agreement
from kurdpdf.glyphs.resolve import FontContext, Resolver, document_labels, draws_nothing
from kurdpdf.layout.order import order_page
from kurdpdf.model import FontClass
from kurdpdf.pdf.census import text_stats
from kurdpdf.pdf.runs import match_span_font
from kurdpdf.text.ambiguity import choose_letters
from kurdpdf.text.lexicon import Lexicon, key

from .test_resolution import glyph

SYMBOL_BULLET = "3d78c316f0cc7ee36243"  # Symbol's U+F0B7, as 007, 016, 032 and 055 embed it


def test_failed_groups_become_variables():
    # glyph-order map: group 10 (BEH, dual-joining) and group 20 (DAL, right-joining) disagree
    groups = {10: {"init": 11, "medi": 13, "fina": 14}, 20: {"fina": 21}, 30: {"init": 31, "fina": 32}}
    groups |= {n: {"init": n + 1, "fina": n + 2} for n in range(40, 70, 10)}  # three groups that pass
    labels = {
        10: Counter({"ب": 5}),
        11: Counter({"ت": 4}),
        12: Counter({"ث": 2}),  # an alternate form between the group's ids
        13: Counter({"ج": 1}),
        14: Counter({"ب": 1}),
        20: Counter({"د": 3}),
        21: Counter({"ذ": 2}),
        31: Counter({"َ": 7}),  # a letter form mapped to a mark: too few letters to check
        90: Counter({"ک": 4}),  # outside every group: kept or dropped by the words
    }
    for n, letter in zip(range(40, 70, 10), "لمن", strict=True):
        labels |= {n: Counter({letter: 2}), n + 1: Counter({letter: 1})}
    check = check_map(groups, labels)
    variables = {min(v.forms): v for v in check.variables}
    beh, dal, heh, kaf = variables[10], variables[20], variables[30], variables[90]
    assert beh.group and beh.forms == {10: "isol", 11: "init", 12: "", 13: "medi", 14: "fina"}
    assert beh.candidates[0] == "ب" and "ح" in beh.candidates and "د" not in beh.candidates  # joins both sides
    assert "ل" not in beh.candidates  # held by a group that passed
    assert dal.candidates[0] == "د" and set(dal.candidates) - {"د", "ذ"} <= set("ئاآأؤإةدذرڕزژوۆە")
    assert heh.group and heh.forms[31] == "init" and "ه" in heh.candidates
    assert not kaf.group and kaf.candidates == ("ک",)
    assert {10, 11, 12, 13, 14, 20, 21, 30, 31, 32} <= check.bad  # their ToUnicode values are not kept
    assert check.good >= {40, 41, 50, 51, 60, 61}


def _line(words: list[str], y: float, gids: dict[str, int]):
    out, x = [], 500.0
    for word in words:
        for ch in word:  # right to left: the first letter is drawn rightmost
            x -= 6
            g = glyph(ch, x, y=y, source="tounicode")
            g.gid = gids.get(ch, 1000 + ord(ch))
            out.append(g)
        x -= 12
    return out


def test_choose_letters_takes_the_letter_the_words_know():
    lex = Lexicon({key(w): 10 for w in ("حاڵ", "حەوت", "و", "باش", "سەر", "مال")}, "test")
    gids = {"خ": 50, "ق": 60}  # 50 is drawn with its first candidate; the real letter is ح
    glyphs = []
    for i in range(4):
        glyphs += _line(["خاڵ", "و", "خەوت", "باش", "قار"], 100 + 20 * i, gids)
    variables = [Variable({50: "init"}, ("خ", "ح", "ج"), True), Variable({60: ""}, ("ق",), False)]
    chosen = choose_letters([order_page(glyphs)], {(1, 50): 0, (1, 60): 1}, variables, lex)
    assert chosen == {0: "ح"}  # ق makes no known word: left unresolved


def test_choose_letters_needs_enough_words():
    lex = Lexicon({key(w): 10 for w in ("حاڵ",)}, "test")
    glyphs = _line(["خاڵ", "خاڵ"], 100, {"خ": 50})
    variables = [Variable({50: "init"}, ("خ", "ح"), True)]
    assert choose_letters([order_page(glyphs)], {(1, 50): 0}, variables, lex) == {}


def test_lexicon_recognises_inflected_forms():
    lex = Lexicon({key(w): 10 for w in ("کتێب", "ماڵ")}, "test")
    assert lex.recognises("کتێب") and lex.recognises("کتێبەکانمان")
    assert not lex.recognises("زبرگلنم") and "کتێبەکانمان" not in lex  # membership stays exact


def test_alef_forms_are_one_letter():
    # Arabic text: أ and إ are forms GSUB may group with one alef; the group passes, nothing to choose
    groups = {n: {"fina": n + 1} for n in range(10, 50, 10)}
    labels = {10: Counter({"أ": 9}), 11: Counter({"إ": 4})}
    for n, letter in zip(range(20, 50, 10), "دره", strict=True):
        labels |= {n: Counter({letter: 2}), n + 1: Counter({letter: 1})}
    check = check_map(groups, labels)
    assert check.bad_groups == 0 and {10, 11} <= check.good
    assert all(10 not in v.forms and 11 not in v.forms for v in check.variables)


def test_font_cmap_wins_over_the_word_list_choice():
    ctx = FontContext(1, FontClass.C2, None, choices={1: ("ە", "")})
    ctx._self_map = {1: ("إ", "isol")}  # the font program's own cmap names the glyph
    g = glyph("", 10, source=None, fp="fp-x", unicode="إ")
    Resolver(Atlas(), {}, {1: ctx}).resolve_page([g])
    assert (g.chars, g.source) == ("إ", "self")
    ctx._self_map = {}
    g = glyph("", 10, source=None, fp="fp-x", unicode="إ")
    Resolver(Atlas(), {}, {1: ctx}).resolve_page([g])
    assert (g.chars, g.source) == ("ە", "wordlist")


def test_word_list_choice_wins_over_a_label_from_few_of_the_outlines_occurrences():
    # 004: an ە outline drawn about 2000 times under a private code point, 12 times mapped to ه
    counts = {(1, "fp-e"): Counter({"\ue000": 2000}), (2, "fp-e"): Counter({"ه": 12})}
    classes = {1: FontClass.C3, 2: FontClass.C1}
    labels = document_labels(counts, classes)
    assert labels["fp-e"].count == 12 and labels["fp-e"].drawn == 2012
    ctx = FontContext(1, FontClass.C3, None, choices={1: ("ە", "")})
    g = glyph("", 10, source=None, fp="fp-e", unicode="\ue000")
    Resolver(Atlas(), labels, {1: ctx}).resolve_page([g])
    assert (g.chars, g.source) == ("ە", "wordlist")
    # a label behind a fair share of the occurrences keeps its place before the word list
    counts[(2, "fp-e")] = Counter({"ه": 400})
    g = glyph("", 10, source=None, fp="fp-e", unicode="\ue000")
    Resolver(Atlas(), document_labels(counts, classes), {1: ctx}).resolve_page([g])
    assert (g.chars, g.source) == ("ه", "labels")
    # and so does one that agrees with the choice, or any label of a glyph the word list left open
    counts[(2, "fp-e")] = Counter({"ە": 12})
    g = glyph("", 10, source=None, fp="fp-e", unicode="\ue000")
    Resolver(Atlas(), document_labels(counts, classes), {1: ctx}).resolve_page([g])
    assert (g.chars, g.source) == ("ە", "labels")
    counts[(2, "fp-e")] = Counter({"ه": 12})
    g = glyph("", 10, source=None, fp="fp-e", unicode="\ue000")
    Resolver(Atlas(), document_labels(counts, classes), {1: FontContext(1, FontClass.C3, None)}).resolve_page([g])
    assert (g.chars, g.source) == ("ه", "labels")


def test_map_agreement_by_skeleton():
    table = LegacyTable("ali-k", 1, slots={1: ("ە", "isol"), 2: ("پ", "isol"), 3: ("ر", "isol"), 4: ("A", "")})
    table.fingerprints = {"e": 1, "p": 2, "r": 3, "a": 4}
    stand_ins = {"e": Counter({"ة": 60}), "p": Counter({"ث": 30}), "r": Counter({"ر": 20}), "a": Counter({"x": 9})}
    assert map_agreement(table, stand_ins) == (1.0, 110)  # Ali-K stand-ins agree; Latin slots are not compared
    shifted = {"e": Counter({"م": 60}), "p": Counter({"ا": 30}), "r": Counter({"ر": 20})}
    share, total = map_agreement(table, shifted)
    assert total == 110 and share < MAP_AGREE


def _dot(kind, x, y=94.0):
    return glyph(kind, x - 0.5, w=1.0, y=y, source="tounicode", fp=f"dot-{x}")


def test_body_letters_tell_feh_from_tooth_by_their_dots():
    evidence = {
        "tooth": Counter({"1b": 9, "2a": 4, "2b v": 2}),
        "feh": Counter({"1a": 20, "2a": 9, "h": 1}),  # one stray hamza of a neighbour
        "rare": Counter({"1a": 2}),  # too few to call it a feh
        "marks": Counter({"?a": 3}),  # only unmapped marks: unknown body
    }
    assert body_letters(evidence) == {"tooth": TOOTH, "feh": FEH, "rare": TOOTH}


def test_dots_fold_into_the_body_whose_ink_they_sit_on():
    glyphs = [
        glyph("", 10, source=None, fp="tooth"),
        _dot("\ufbb3", 13, y=104),  # one dot below: ب
        glyph("", 20, source=None, fp="feh"),
        _dot("\ufbb4", 23),  # two dots above: ق
        glyph("ح", 30, source="tounicode", form="init"),
        _dot("\ufbb2", 33),  # one dot above ح: خ
        glyph("ر", 40, source="tounicode"),
        _dot("\ufbb6", 60),  # nowhere near a base: stays
    ]
    fonts = {1: FontContext(1, FontClass.C3, None, dots={"tooth": TOOTH, "feh": FEH})}
    assert compose_dots(glyphs, fonts, {}) == 3
    assert [g.chars for g in glyphs] == ["ب", "", "ق", "", "خ", "", "ر", "\ufbb6"]
    assert glyphs[0].source == "dots" and glyphs[1].form == "part" and glyphs[5].source == "tounicode"


def _mark_face(ink):
    """A stand-in face: glyph ID -> (x bearing, width, advance[, y bearing, height]) in 2048 units
    to the em; other glyphs have no extents (their text-trace box stands for their ink)."""

    def ext(gid):
        if gid not in ink:
            return None
        y_bearing, height = ink[gid][3:5] if len(ink[gid]) > 3 else (1400, -1700)
        return SimpleNamespace(x_bearing=ink[gid][0], width=ink[gid][1], y_bearing=y_bearing, height=height)

    font = SimpleNamespace(get_glyph_extents=ext, get_glyph_h_advance=lambda gid: ink.get(gid, (0, 0, 0))[2])
    return SimpleNamespace(font=font, upem=2048)


def _with_gid(g, gid):
    g.gid = gid
    return g


def test_marks_go_to_the_letter_their_ink_is_drawn_on():
    # Ali-K: the v-mark has no advance and sits at the pen between ذ and ی (visual order ذ َ ی),
    # its ink pulled to the right over ی: the word is یَذ (ێژ), not یذَ
    def word():
        return [glyph("ذ", 533.4, w=4.2), _with_gid(glyph("َ", 537.6, w=0.0), 2), glyph("ي", 537.6, w=3.8)]

    assert order_page(word())[0].text == "يذَ"  # the pen box alone touches both letters
    glyphs = word()
    assert place_marks(glyphs, {1: _mark_face({2: (28, 339, 0)})}, {}) == 1
    assert glyphs[1].bbox[0] > 537.6 and glyphs[0].bbox == word()[0].bbox
    assert order_page(glyphs)[0].text == "يَذ"


def test_marks_with_an_advance_go_by_their_ink_too():
    # a mark with a full advance spans ل and ا (visual order ل ا); its ink is over ل: لَا
    glyphs = [glyph("ل", 389.6, w=2.4), _with_gid(glyph("َ", 389.6, w=7.2), 2), glyph("ا", 392.0, w=3.6)]
    assert order_page(glyphs)[0].text == "اَل"
    place_marks(glyphs, {1: _mark_face({2: (-158, 339, 1038)})}, {})
    assert order_page(glyphs)[0].text == "الَ"


def test_marks_under_a_tail_go_to_the_letter_the_tail_belongs_to():
    # Zanest draws the v of ڕ under the tail of ر, which reaches left under the و beside it
    # (visual order و ر): the mark's ink lies mostly in و's advance box but on ر's ink
    glyphs = [glyph("و", 527.5, w=11.6), _with_gid(glyph("ِ", 539.1, w=0.0), 2), _with_gid(glyph("ر", 539.1, w=14.0), 3)]
    face = _mark_face({2: (-710, 1160, 0), 3: (-680, 3070, 2390)})
    place_marks(glyphs, {1: face}, {})
    assert order_page(glyphs)[0].text == "رِو"


def test_marks_between_two_letters_go_to_the_one_whose_ink_reaches_them():
    # Ali-K draws the v of ڵ on the edge between ل and the letter before it (visual order ج َ ل),
    # overlapping both about equally: the stem of ل reaches up to it, the body of ج stays below
    glyphs = [
        _with_gid(glyph("ج", 10, w=6.5), 3),
        _with_gid(glyph("َ", 16.5, w=0.0), 2),
        _with_gid(glyph("ل", 16.4, w=2.4), 4),
    ]
    face = _mark_face({2: (-340, 392, 0, 1600, -180), 3: (0, 990, 1110, 600, -900), 4: (-145, 555, 410, 1450, -1450)})
    place_marks(glyphs, {1: face}, {})
    assert order_page(glyphs)[0].text == "لَج"


def test_marks_over_two_whole_letters_go_by_the_nearer_middle():
    # a sukun wholly over ب and over the wide top of a tall ع beside it: the gap does not count
    glyphs = [
        _with_gid(glyph("ع", 10, w=4.0), 3),
        _with_gid(glyph("ب", 14, w=4.0), 4),
        _with_gid(glyph("ْ", 18, w=0.0), 2),
    ]
    face = _mark_face({2: (-597, 512, 0, 1300, -200), 3: (0, 1297, 683, 1500, -1500), 4: (0, 683, 683, 500, -500)})
    place_marks(glyphs, {1: face}, {})
    assert order_page(glyphs)[0].text == "بْع"


def test_raised_marks_join_the_line_of_their_letter():
    # KFGQPC KSA raises a mark's origin to where it is drawn, nearly a line above its letter
    def word():
        return [glyph("ل", 10, w=4.0), _with_gid(glyph("ُ", 11, w=0.0, y=91.0), 2), glyph("ا", 14, w=3.0)]

    assert len(order_page(word())) == 2  # the mark alone makes a line
    glyphs = word()
    assert place_marks(glyphs, {1: _mark_face({2: (-300, 400, 0, 512, -341)})}, {}) == 1
    assert glyphs[1].origin[1] == 100.0
    assert [line.text for line in order_page(glyphs)] == ["الُ"]


def test_zero_advance_glyphs_mapped_to_letters_read_as_the_marks_the_font_draws():
    # KFGQPC KSA writes its fatha glyph with the ToUnicode value ا; its own cmap reaches it from
    # U+064E and it has no advance
    def resolve(advance, self_map, cls=FontClass.C1):
        ctx = FontContext(1, cls, _mark_face({1: (-6, 449, advance)}))
        ctx._self_map = self_map
        g = glyph("", 10, source=None, fp="fp-kfgqpc-101", unicode="ا")
        Resolver(Atlas(), {}, {1: ctx}).resolve_page([g])
        return g.chars, g.source

    assert resolve(0, {1: ("َ", "mark")}) == ("َ", "self")
    assert resolve(0, {1: ("َّ", "mark")}) == ("َّ", "self")  # shadda+fatha, mapped to ه
    assert resolve(464, {1: ("َ", "mark")}) == ("ا", "tounicode")  # a glyph with an advance keeps its map
    assert resolve(0, {1: ("ا", "fina")}) == ("ا", "tounicode")
    assert resolve(0, {}) == ("ا", "tounicode")


def test_marks_on_no_letter_keep_their_box():
    # a letter mapped to a mark (a final م written as fatha) beside a comma: no letter's ink is under it
    glyphs = [glyph("،", 10, w=3.0), _with_gid(glyph("َ", 13, w=4.0), 2), glyph("ە", 17, w=4.0)]
    assert place_marks(glyphs, {1: _mark_face({2: (-500, 300, 680)})}, {}) == 0
    assert glyphs[1].bbox[0] == 13


def test_marks_keep_their_box_without_a_face():
    glyphs = [glyph("ذ", 10), glyph("َ", 16, w=0.0), glyph("ي", 16)]
    assert place_marks(glyphs, {1: None}, {}) == 0
    assert glyphs[1].bbox[0] == glyphs[1].bbox[2] == 16


def test_dots_need_a_document_with_dot_fonts():
    glyphs = [glyph("", 10, source=None, fp="tooth"), _dot("\ufbb3", 13, y=104)]
    assert compose_dots(glyphs, {1: FontContext(1, FontClass.C3, None)}, {}) == 0
    assert glyphs[0].chars == ""


def test_replacement_bodies_of_a_dot_font_are_not_a_broken_map():
    assert text_stats("\ufffd\ufffd\ufbb2\ufe91")["bad"] == 0
    assert text_stats("\ufffd\ufffd\ufe91")["bad"] == 2


def _subset(xref, inked):
    def extents(gid):
        return SimpleNamespace(width=100 if gid in inked else 0)

    font = SimpleNamespace(get_glyph_h_advance=lambda gid: 500, get_glyph_extents=extents)
    return SimpleNamespace(
        xref=xref,
        basefont="ABCDEF+Mirza-Bold",
        names={"mirzabold"},
        face=SimpleNamespace(glyph_count=900, font=font, upem=1000),
        cid_text={},
    )


def test_span_goes_to_the_subset_that_has_its_outlines():
    # two subsets of one font on one page: same glyph count and advances, different outlines
    span = {"font": "Mirza-Bold", "size": 12.0, "chars": [(0xFEA3, 703, (0, 0), (0, 0, 6, 6))]}
    empty, full = _subset(1, set()), _subset(2, {703})
    assert match_span_font(span, [empty, full]) is full


# -- phase 15: private-use glyphs ---------------------------------------------------------------


def test_choose_letters_reads_legacy_words_with_ae_for_heh():
    # legacy text writes ە as ه, so خهڵک only counts as known through its ە spelling
    lex = Lexicon({key(w): 10 for w in ("خەڵک", "بەڵکو", "ئەڵێن", "و")}, "test")
    glyphs = []
    for i in range(3):
        glyphs += _line(["خهXک", "و", "بهXکو", "ئهXێن"], 100 + 20 * i, {"X": 70})
    variables = [Variable({70: ""}, PUA_CANDIDATES, True)]
    assert choose_letters([order_page(glyphs)], {(1, 70): 0}, variables, lex) == {0: "ڵ"}


def _pdf_font(xref, basefont):
    return SimpleNamespace(xref=xref, basefont=basefont, face=SimpleNamespace(font=None, upem=1000))


class _Prints:
    """Fingerprint cache stub: fingerprints by (xref, gid), "fp" for the rest."""

    def __init__(self, prints=None):
        self.prints = prints or {}

    def get(self, key, font, gid, upem):
        return self.prints.get((key, gid), "fp")


def test_private_use_glyphs_become_variables_pooled_by_family():
    fonts = {
        1: _pdf_font(1, "AAAAAA+UniSirwan-Light"),
        2: _pdf_font(2, "BBBBBB+UniSirwan-Bold"),
        3: _pdf_font(3, "CCCCCC+Other"),
        4: SimpleNamespace(xref=4, basefont="DDDDDD+UniSirwan", face=None),  # no program: OCR's case
    }
    infos = [SimpleNamespace(xref=x, font_class=FontClass.C3) for x in fonts]
    gid_labels = {
        1: {10: Counter({"": 5}), 11: Counter({"ب": 9})},
        2: {30: Counter({"": 2}), 31: Counter({"": 1})},
        3: {10: Counter({"": 4})},
        4: {10: Counter({"": 4})},
    }
    found = sorted(sorted(pairs) for _, pairs in _pua_variables(fonts, infos, gid_labels, _Prints()))
    assert found == [[(1, 10, ""), (2, 30, "")], [(2, 31, "")], [(3, 10, "")]]
    variables = _pua_variables(fonts, infos, gid_labels, _Prints())
    assert all(v.candidates == PUA_CANDIDATES and v.group for v, _ in variables)
    assert PUA_CANDIDATES[:5] == ("ه", "ە", "ێ", "ڵ", "ڕ")  # ه first: ties keep the letter as written


def test_symbol_font_glyphs_are_no_private_use_variables():
    # Symbol's bullet at U+F0B7 was pooled with the letters and the word list read it as ە (016)
    fonts = {1: _pdf_font(1, "AAAAAA+Symbol"), 2: _pdf_font(2, "BBBBBB+UniSirwan")}
    infos = [SimpleNamespace(xref=x, font_class=FontClass.C2) for x in fonts]
    gid_labels = {1: {120: Counter({"\uf0b7": 69})}, 2: {120: Counter({"\uf0b7": 3})}}
    prints = _Prints({(1, 120): SYMBOL_BULLET})
    assert [pairs for _, pairs in _pua_variables(fonts, infos, gid_labels, prints)] == [[(2, 120, "")]]


def _unknown_setup(found: int, font_class=FontClass.C2):
    """A U+FFFD font: ``found`` glyphs the atlas reads (ids 100+), then id 10 that nothing reads,
    11 the font's cmap draws, 12 without an advance (a mark), 13 mapped to a letter, 14 empty."""
    known = {f"fp{100 + i}" for i in range(found)}
    atlas = SimpleNamespace(lookup=lambda fp: object() if fp in known else None)
    ctx = SimpleNamespace(
        font_class=font_class,
        legacy=None,
        dots=None,
        self_map=lambda: {11: ("ب", "isol")},
        glyph_name=lambda gid: f"glyph{gid}",
    )
    font = SimpleNamespace(get_glyph_h_advance=lambda gid: 0 if gid == 12 else 500, get_glyph_extents=lambda gid: None)
    fonts = {1: SimpleNamespace(face=SimpleNamespace(font=font, upem=1000))}
    resolver = SimpleNamespace(fonts={1: ctx}, atlas=atlas, labels={})
    labels = {gid: Counter({"\ufffd": 3}) for gid in [10, 11, 12, 14, *range(100, 100 + found)]}
    labels[13] = Counter({"ب": 3})
    cache = SimpleNamespace(get=lambda key, font, gid, upem: None if gid == 14 else f"fp{gid}")
    return resolver, fonts, {1: labels}, cache


def test_unread_glyphs_of_a_replacement_char_font_become_variables(monkeypatch):
    # corpus/002: the atlas reads the Arabic letters of a U+FFFD subset, not its Kurdish ۆ پ چ گ ک
    monkeypatch.setattr(extract, "draws_nothing", lambda face, gid: False)
    found = _unknown_variables(*_unknown_setup(UNKNOWN_FOUND))
    assert [pairs for _, pairs in found] == [[(1, 10, "")]]
    assert found[0][0].candidates == PUA_CANDIDATES and found[0][0].group
    # a symbol font (Wingdings bullets) has no atlas letters, and other classes keep their own rules
    assert _unknown_variables(*_unknown_setup(UNKNOWN_FOUND - 1)) == []
    assert _unknown_variables(*_unknown_setup(UNKNOWN_FOUND, FontClass.C1)) == []


def _unread_v(base_chars, x, gid=3):
    """A letter (glyph ``gid``) and, drawn over it, a spacing v (glyph 2) that nothing read."""
    v = _with_gid(glyph("", x, w=3.4, source=None), 2)
    return [_with_gid(glyph(base_chars, x, w=7.0), gid), v]


# 002: v of ێ (above, advance 583), ی body, ب body, v of ڕ (below)
_UNREAD_INK = {2: (70, 341, 583, 1152, -336), 3: (0, 1200, 1200, 600, -900), 4: (0, 1200, 1200, 500, -500)}
_UNREAD_INK[5] = (70, 325, 583, -430, -321)


def test_unread_spacing_v_marks_fold_into_their_letter():
    # corpus/002: a U+FFFD font draws the v of ێ ڵ ۆ ڕ as a spacing glyph pulled back over the letter
    face = _mark_face(_UNREAD_INK)
    assert unread_side(face, 2) == "above" and unread_side(face, 5) == "below" and unread_side(face, 3) is None
    ctx = SimpleNamespace(face=face, unread_marks=True)
    glyphs = _unread_v("ی", 100.0) + [glyph("ک", 90.0)]
    below = [_with_gid(glyph("ر", 200.0, w=7.0), 3), _with_gid(glyph("", 200.0, w=3.4, source=None), 5)]
    assert compose_unread_marks(glyphs + below, {1: ctx}, {}) == 2
    assert glyphs[0].chars == "ێ" and glyphs[1].chars == "" and glyphs[1].source == "atlas"
    assert below[0].chars == "ڕ"
    # the same glyph on a letter that takes no v is a vowel sign: nothing on the page changes
    glyphs = _unread_v("ی", 100.0) + _unread_v("ب", 150.0, gid=4)
    assert compose_unread_marks(glyphs, {1: ctx}, {}) == 0 and glyphs[0].chars == "ی"
    # only fonts whose U+FFFD map the atlas reads (FontContext.unread_marks)
    glyphs = _unread_v("ی", 100.0)
    assert compose_unread_marks(glyphs, {1: SimpleNamespace(face=face, unread_marks=False)}, {}) == 0


def test_a_single_value_needs_its_own_words_not_an_ae_spelling():
    # Rabar fonts map the الله ligature to يه; يە is a word, but only letter choices use ە spellings
    lex = Lexicon({key(w): 10 for w in ("یە", "و", "باش")}, "test")
    glyphs = []
    for i in range(4):
        glyphs += _line(["X", "و", "باش"], 100 + 20 * i, {"X": 80})
    variables = [Variable({80: ""}, ("يه",), False)]
    assert choose_letters([order_page(glyphs)], {(1, 80): 0}, variables, lex) == {}


# -- phase 17: one family in regular and bold, presentation forms in a good map ----------------


def test_span_goes_to_the_font_whose_basefont_it_names():
    # the bold program's face names include the family name; the regular span must not go to it
    span = {"font": "Shasanam Goran", "size": 12.0, "chars": [(0xFEA3, 703, (0, 0), (0, 0, 6, 6))]}
    bold, regular = _subset(1, {703}), _subset(2, {703})
    bold.names, bold.basefont = {"shasanamgoran", "shasanamgoranbold"}, "ABCDEE+Shasanam Goran,Bold"
    regular.names, regular.basefont = {"shasanamgoran", "shasanamgoranregular"}, "ABCEEE+Shasanam Goran"
    assert match_span_font(span, [bold, regular]) is regular
    span["font"] = "Shasanam Goran,Bold"
    assert match_span_font(span, [bold, regular]) is bold


def test_presentation_forms_agree_with_their_base_letter():
    # one form of a letter mapped to its presentation code point, the others to the letter
    groups = {n: {"init": n + 1, "medi": n + 2, "fina": n + 3} for n in range(10, 50, 10)}
    labels = {}
    for n, letter, form in zip(range(10, 50, 10), "ثحقل", "ﺜﺤﻘﻠ", strict=True):
        labels |= {n: Counter({letter: 3}), n + 1: Counter({letter: 2}), n + 2: Counter({form: 1})}
    check = check_map(groups, labels)
    assert check.checked == 4 and not check.bad_groups and not check.wrong


def test_empty_glyph_is_blank_whatever_a_broken_map_says(sorani_font):
    # corpus/005: Traditional Arabic Bold maps its space glyph (gid 3) to ي
    face = load_face(sorani_font.read_bytes())
    space = face.font.get_nominal_glyph(0x20)
    letter = face.font.get_nominal_glyph(0x0628)
    assert draws_nothing(face, space) and not draws_nothing(face, letter)
    assert not draws_nothing(face, 10**6) and not draws_nothing(None, space)  # no glyph or no program
    for cls, expected in ((FontClass.C2, ("", "blank")), (FontClass.C6, ("", None))):
        g = glyph("", 10, source=None, unicode="ي")
        g.gid, g.fingerprint = space, None  # no outline to fingerprint
        Resolver(Atlas(), {}, {1: FontContext(1, cls, face if cls == FontClass.C2 else None)}).resolve_page([g])
        assert (g.chars, g.source) == expected


def test_notdef_written_for_a_space_is_a_blank():
    # corpus/032: a legacy font without a space glyph; the producer drew .notdef for the spaces
    g = glyph("", 10, source=None, fp="fp-notdef-box", unicode=" ")
    g.gid = 0
    Resolver(Atlas(), {}, {1: FontContext(1, FontClass.C4, None)}).resolve_page([g])
    assert (g.chars, g.source) == (" ", "blank")


# -- phase 30: single values confirmed by the document's own words -------------------------------


def _guessed(glyphs, gid):
    for g in glyphs:
        if g.gid == gid:
            g.source = "wordlist"  # drawn with its candidate while the sample is read
    return glyphs


def test_a_single_value_is_kept_when_the_document_writes_the_word_with_trusted_glyphs():
    # SakkalMajalla draws م before ی as its own glyph; the word list lacks the term مۆرفیمی, but the
    # page writes مۆرفیمە with the plain م
    lex = Lexicon({key(w): 10 for w in ("و", "باش")}, "test")
    glyphs = []
    for i in range(4):
        glyphs += _line(["مۆرفیXی", "و", "مۆرفیمە", "باش"], 100 + 20 * i, {"X": 90})
    variables = [Variable({90: ""}, ("م",), False)]
    assert choose_letters([order_page(_guessed(glyphs, 90))], {(1, 90): 0}, variables, lex) == {0: "م"}


def test_a_single_value_is_not_confirmed_by_its_own_words_or_a_short_beginning():
    lex = Lexicon({key(w): 10 for w in ("و", "باش")}, "test")
    glyphs = []
    for i in range(4):  # the only مۆرفیم words hold the guessed glyph itself; نان begins with 3 letters
        glyphs += _line(["مۆرفیXی", "مۆرفیXە", "و", "ناXی", "نانی", "باش"], 100 + 20 * i, {"X": 90})
    variables = [Variable({90: ""}, ("م",), False)]
    assert choose_letters([order_page(_guessed(glyphs, 90))], {(1, 90): 0}, variables, lex) == {}
    glyphs = []
    for i in range(4):  # a wrong value makes a beginning the document does not write
        glyphs += _line(["مۆرفیXی", "و", "مۆرفیمە", "باش"], 100 + 20 * i, {"X": 90})
    variables = [Variable({90: ""}, ("ن",), False)]
    assert choose_letters([order_page(_guessed(glyphs, 90))], {(1, 90): 0}, variables, lex) == {}


def test_pages_for_spreads_over_the_pages_using_the_fonts():
    from types import SimpleNamespace

    from kurdpdf.extract import PROBE_PAGES, KurdPDF

    class Page:
        def __init__(self, n):
            self.n = n

        def get_fonts(self):
            return [(7 if self.n % 2 else 8,)]

    doc = type("Doc", (), {"page_count": 200, "__getitem__": lambda self, i: Page(i + 1)})()
    scans = [SimpleNamespace(number=n, fonts={9}) for n in range(1, 11)]  # scanned: their fonts are known
    pages = KurdPDF._pages_for(doc, scans, {7}, {11, 13})
    assert len(pages) == PROBE_PAGES and all(n % 2 and n > 13 for n in pages)
    assert pages[-1] > 150  # spread over the document, not its first pages
    assert KurdPDF._pages_for(doc, scans, set(), set()) == []


def test_groups_the_sample_barely_drew_get_a_second_sample(monkeypatch):
    # 004 draws its ڵ under U+E007 in one subset per page: the first 40 pages show it too rarely
    from types import SimpleNamespace

    import kurdpdf.extract as ex

    rare, common = Variable({5: ""}, PUA_CANDIDATES, True), Variable({6: ""}, PUA_CANDIDATES, True)
    drawn = {1: [6] * 20, 2: [5], 50: [5, 5, 5], 60: [5, 5]}  # page -> gids of font 1 drawn there
    monkeypatch.setattr(
        ex,
        "page_glyphs",
        lambda page, *a, **k: ([SimpleNamespace(font_xref=1, gid=g) for g in drawn.get(page, [])], None),
    )
    monkeypatch.setattr(ex, "order_page", lambda glyphs: glyphs)
    calls = []

    def choose(ordered, var_of, variables, lexicon):
        calls.append(len(ordered))
        n = sum(1 for page in ordered for g in page if g.gid == 5)
        return {1: "ە"} | ({0: "ڵ"} if n >= 5 else {})

    monkeypatch.setattr(ex, "choose_letters", choose)
    monkeypatch.setattr(
        ex.KurdPDF, "_pages_for", staticmethod(lambda doc, scans, xrefs, skip: [50, 60] if 1 in xrefs else [])
    )
    ctx = SimpleNamespace(map_check=None, choices=None, _dotted={})
    resolver = SimpleNamespace(fonts={1: ctx}, resolve_page=lambda glyphs: None)
    kp = ex.KurdPDF.__new__(ex.KurdPDF)
    kp._lexicon = SimpleNamespace(source="user")
    doc = type("Doc", (), {"page_count": 60, "__getitem__": lambda self, i: i + 1})()
    scans = [SimpleNamespace(number=n, fonts={1}) for n in (1, 2)]
    pua = [(rare, [(1, 5, "")]), (common, [(1, 6, "")])]
    kp._choose_letters(doc, scans, {}, None, resolver, [], [], pua)
    assert calls == [2, 4] and ctx.choices == {5: ("ڵ", ""), 6: ("ە", "")}
    # a group the first sample drew often enough keeps no letter without a second look
    drawn[2] = [5] * 8
    calls.clear()
    kp._choose_letters(doc, scans, {}, None, resolver, [], [], pua)
    assert calls == [2]
