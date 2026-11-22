"""Phase 10 accuracy: letters of a broken ToUnicode map chosen with the word list."""

from __future__ import annotations

from collections import Counter

from kurdpdf.glyphs.atlas import Atlas
from kurdpdf.glyphs.gsub import Variable, check_map
from kurdpdf.glyphs.legacy import MAP_AGREE, LegacyTable, map_agreement
from kurdpdf.glyphs.resolve import FontContext, Resolver
from kurdpdf.layout.order import order_page
from kurdpdf.model import FontClass
from kurdpdf.text.ambiguity import choose_letters
from kurdpdf.text.lexicon import Lexicon, key

from .test_resolution import glyph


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


def test_map_agreement_by_skeleton():
    table = LegacyTable("ali-k", 1, slots={1: ("ە", "isol"), 2: ("پ", "isol"), 3: ("ر", "isol"), 4: ("A", "")})
    table.fingerprints = {"e": 1, "p": 2, "r": 3, "a": 4}
    stand_ins = {"e": Counter({"ة": 60}), "p": Counter({"ث": 30}), "r": Counter({"ر": 20}), "a": Counter({"x": 9})}
    assert map_agreement(table, stand_ins) == (1.0, 110)  # Ali-K stand-ins agree; Latin slots are not compared
    shifted = {"e": Counter({"م": 60}), "p": Counter({"ا": 30}), "r": Counter({"ر": 20})}
    share, total = map_agreement(table, shifted)
    assert total == 110 and share < MAP_AGREE
