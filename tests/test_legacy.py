"""Phase 4 legacy fonts: family tables, slots, identification, marks (FR-37, FR-40)."""

from __future__ import annotations

from collections import Counter
from dataclasses import replace
from types import SimpleNamespace

import pymupdf
import pytest

from kurdpdf import FontClass, KurdPDF
from kurdpdf.glyphs.legacy import (
    MAC_LATIN,
    ORDER_MIN,
    LegacyTable,
    by_driver_order,
    by_glyph_order,
    byte_slot,
    compose_marks,
    driver_gids,
    driver_readings,
    family_from_name,
    gid_order,
    identify,
    load_tables,
    mac_latin,
    on_driver,
    slot_of,
)
from kurdpdf.metrics import cer

from .conftest import ROOT, SORANI_SAMPLE
from .test_resolution import _shaped, glyph, ref_atlas  # noqa: F401  (ref_atlas is a fixture)

ALI_K = ROOT / "temp" / "fonts" / "legacy" / "Ali_K_Sahifa"


# -- tables and slots ---------------------------------------------------------------------------


def test_slot_of_pdf_values():
    assert slot_of("@") == 0x20 and slot_of("!") == 0x01  # printable bytes from 0x20
    assert slot_of("Š") == 0x8A - 0x21  # cp1252 byte 0x8A; 0x7F is skipped
    assert slot_of("") == 0xF8 and slot_of("") == 0x20
    assert slot_of("ا") is None and slot_of("ab") is None and slot_of("") is None


def test_shipped_tables():
    tables = load_tables()
    assert {"ali-k", "ali-a", "zanest"} <= set(tables)
    k = tables["ali-k"]
    letters = {chars for chars, _ in k.slots.values()}
    assert set("پچژگڤێۆەکیڵ") <= letters  # the Kurdish letters Ali-K draws on their own
    assert k.marks[0xF8] == "below" and k.fingerprints
    assert k.slots[0x30] == ("٠", "isol")
    a = tables["ali-a"]
    assert a.slots[0x75][0] == "ص"  # the Arabic layout: no Kurdish letters at split votes


def test_dilan_family_table():
    d = load_tables()["dilan"]
    assert d.orders and len(d.fingerprints) > 1000
    assert d.slots[0x67] == ("ڕ", "isol") and d.slots[0xD2] == ("ە", "fina") and d.slots[0x01] == ("الله", "liga")
    assert d.marks[0xE5] == "above" and d.marks[0xF6] == "bar"
    assert d.slots[0x28][0] == ")" and d.slots[0x5B][0] == "]"  # the shape drawn mirrors in RTL
    for name in ("IQMFKC+K-Dylan-Avesta094", "K-Dylan-Avestaib094", "KDAVESTA", "ABCDEF+KDNali"):
        assert family_from_name(name) == "dilan", name
    assert family_from_name("WSLDSE+Thalia") is None and family_from_name("ABCDEF+Ali-A-Samik") == "ali-a"
    for name in ("KDZIN", "kdkurdiweb", "Unikurd Nali", "KDMEM"):
        assert family_from_name(name) != "dilan", name


def test_kxt_family_table():
    k = load_tables()["kxt"]
    assert len(k.fingerprints) > 300 and len(k.slots) > 150
    assert k.marks == {0x1A: "above", 0x1B: "below"}  # the Kurdish layout's v keys
    forms = {(c, f) for c, f in k.slots.values()}
    assert {("ه", "init"), ("ڵ", "isol"), ("ڵ", "init"), ("لا", "liga"), ("ڵا", "liga"), ("ئ", "init")} <= forms
    for name in ("FCFPBD+KXtGIHaneLight", "ABCDEF+KXtSAlwaBoldArabic", "KXtSHAreQXL"):
        assert family_from_name(name) == "kxt", name
    for name in ("Kurdistan", "KDZIN", "TextXtra"):
        assert family_from_name(name) != "kxt", name


def test_halabja_family_table():
    from kurdpdf.glyphs.legacy import family_from_name

    h = load_tables()["halabja"]
    assert h.slots[byte_slot(0x3F)] == ("ـ", "")  # the narrow kashida stub
    assert h.slots[byte_slot(0x41)] == ("ش", "medi") and h.slots[byte_slot(0xAB)] == ("ا", "isol")
    assert len(h.fingerprints) > 600  # six designs, their +1/+2 subsets labelled by glyph
    for name in ("ABCDEF+HalabjaRegular", "MewlewiRegular+1", "NaliRegular", "KerkukRegular", "MettinRegular+2"):
        assert family_from_name(name) == "halabja"
    # Mettin: the +1/+2 subsets labelled from renders by glyph
    mettin = {"e9531595752f7987b6c8": "ک", "d11e616cd7ba1587b1cf": "م", "f89c8d414f3e340942ce": ":"}
    mettin["be1061b453d6a7659382"] = "ڕ"
    assert {fp: h.slots[h.fingerprints[fp]][0] for fp in mettin} == mettin
    assert family_from_name("UnikurdNali") is None and family_from_name("Unikurd Nali Regular") is None


def test_tiny_named_legacy_subset_reads_through_its_family_table():
    from kurdpdf.extract import _named_subset

    tables = load_tables()
    info = SimpleNamespace(internal_name="")
    rr = SimpleNamespace(basefont="ABCDEF+MettinRegular+2", fingerprints={"be1061b453d6a7659382"})  # only ڕ
    assert _named_subset(rr, info, tables) is tables["halabja"]
    stray = SimpleNamespace(basefont="ABCDEF+MettinRegular+2", fingerprints={"be1061b453d6a7659382", "00" * 10})
    assert _named_subset(stray, info, tables) is None  # an outline the table does not hold
    times = SimpleNamespace(basefont="Times-Roman", fingerprints={"be1061b453d6a7659382"})
    assert _named_subset(times, info, tables) is None  # no family name


def test_small_unicode_legacy_font_takes_its_table_when_the_word_list_reads_it(monkeypatch):
    # corpus/005: Ali_K_Samik headings (about 70 glyphs, too few for map_agreement) map ن to marks
    # and خ ک to د ن; the Ali-K table reads them and the word list knows its words
    import kurdpdf.extract as extract
    from kurdpdf.text.lexicon import Lexicon

    letters = "خاوەنکردستیس"
    table = LegacyTable(
        "toy", 1, {i: (ch, "") for i, ch in enumerate(letters)}, fingerprints={f"f{i}": i for i in range(len(letters))}
    )
    monkeypatch.setattr(extract, "_fingerprinter", lambda face: lambda gid: None if gid == 99 else f"f{gid}")
    text = "خاوەن کوردستان نووسین " * 2
    sample = [99 if ch == " " else letters.index(ch) for ch in text]
    wrong = str.maketrans({"خ": "د", "ن": "\u0655", "ک": "ن"})
    font = SimpleNamespace(face=object(), sample=sample, chars=list(text.translate(wrong)))
    words = Lexicon({w: 5 for w in ("خاوەن", "کوردستان", "نووسین")})
    mapped, read = extract._map_and_table_words(font, table, words)
    assert (mapped, read) == (0, 6) and read >= mapped + extract.MAP_WORDS
    font.chars = list(text)  # an honest map reads as many words: the font stays Unicode
    mapped, read = extract._map_and_table_words(font, table, words)
    assert read < mapped + extract.MAP_WORDS


def test_table_roundtrip(tmp_path):
    table = LegacyTable(
        "demo", 2, {0x41: ("ا", "isol")}, {0xF8: "below"}, {"ab" * 10: 0x41}, "demo", orders=[{3: 0x20, 4: 0x21}]
    )
    table.save(tmp_path / "demo.json.gz")
    loaded = load_tables(str(tmp_path))["demo"]
    assert loaded == table and loaded.orders == [{3: 0x20, 4: 0x21}]


# -- glyph orders -------------------------------------------------------------------------------

# a toy family: slot s draws letter s; its fonts keep glyph ID s + 3
_ORDER_LETTERS = "ابپتجچحخدرڕزژسشعغفڤقکگلڵمنوۆەهیێ"
_ORDER_TABLE = LegacyTable(
    "toy",
    1,
    {0x20 + i: (ch, "isol") for i, ch in enumerate(_ORDER_LETTERS)},
    orders=[{0x20 + i + 3: 0x20 + i for i in range(len(_ORDER_LETTERS))}],
)


def _labels(pairs):
    """gid -> Counter of the ToUnicode value a PDF gives it (the slot written as a byte)."""
    return {gid: Counter({chr(slot + 0x20): 3}) for gid, slot in pairs}


def test_gid_order_accepts_a_font_in_the_family_order():
    pairs = [(0x20 + i + 3, 0x20 + i) for i in range(20)]
    order, agree, total = gid_order(_ORDER_TABLE, _labels(pairs), lambda g: None)
    assert order == _ORDER_TABLE.orders[0] and agree == total == 20


def test_gid_order_rejects_renumbered_subsets_and_thin_evidence():
    # Word-style renumbering: codes in order of first use, glyph IDs unrelated to the slots
    renumbered = [(0x20 + i + 3, 0x20 + (i * 7) % 30) for i in range(20)]
    assert gid_order(_ORDER_TABLE, _labels(renumbered), lambda g: None)[0] is None
    few = [(0x20 + i + 3, 0x20 + i) for i in range(ORDER_MIN - 1)]
    assert gid_order(_ORDER_TABLE, _labels(few), lambda g: None)[0] is None


def test_gid_order_counts_outlines_before_tounicode():
    # the ToUnicode values are wrong ("!" for everything), the outlines name the slots
    table = replace(_ORDER_TABLE, fingerprints={f"fp{i}": 0x20 + i for i in range(15)})
    labels = {0x20 + i + 3: Counter({"!": 1}) for i in range(15)}
    order, agree, _ = gid_order(table, labels, lambda g: f"fp{g - 0x23}")
    assert order is not None and agree == 15


def test_slot_for_uses_the_order_when_the_outline_is_unknown():
    g = glyph("", 0, unicode="!", fp="unknown")
    g.gid = 0x20 + 5 + 3
    assert _ORDER_TABLE.slot_for(g) == slot_of("!")
    assert replace(_ORDER_TABLE, order=_ORDER_TABLE.orders[0]).slot_for(g) == 0x20 + 5


def test_shipped_ali_k_order_and_hand_labelled_slots():
    k = load_tables()["ali-k"]
    assert k.orders and k.orders[0][93] == 0x5F and k.slots[0x5F][0] == "ـ"  # Word's justification kashida
    assert k.slots[0x01][0] == "الله" and k.slots[0x5E][0] == ","
    # Halabja and KXt are keyed by fingerprint only
    assert all(t.orders for name, t in load_tables().items() if name not in {"halabja", "kxt"})


class _DriverFace:
    """A face whose glyph names a printer driver gave: G and the original glyph ID in hex."""

    def __init__(self, names):
        self.glyph_count = len(names) + 1
        self.font = SimpleNamespace(get_glyph_name=lambda gid: names[gid - 1] if gid else ".notdef")


def test_driver_gids_reads_the_original_glyph_ids_from_the_names():
    names = [f"G{0x20 + i:02X}" for i in range(ORDER_MIN)]
    assert driver_gids(_DriverFace(names)) == {i + 1: 0x20 + i for i in range(ORDER_MIN)}
    assert driver_gids(_DriverFace(names[:-1])) is None  # too few glyphs to tell
    assert driver_gids(_DriverFace([*names, "alef"])) is None  # any other name: not a driver font


def test_driver_names_in_decimal_and_names_that_fit_both_bases():
    # ڕیشەی وشە's K-Dylan-Avesta fonts write the original glyph ID in decimal: G4, G100
    decimal = ["G4", "G100", *(f"G{n}" for n in range(60, 60 + ORDER_MIN))]
    assert driver_readings(_DriverFace(decimal)) == [(10, {i + 1: int(n[1:]) for i, n in enumerate(decimal)})]
    assert driver_readings(_DriverFace(["G1A", *decimal])) == []  # a hex letter among names of other lengths
    # two decimal digits each: hex first (the MSTT31 fonts), then decimal
    two = [f"G{n}" for n in range(35, 35 + ORDER_MIN)]
    assert [base for base, _ in driver_readings(_DriverFace(two))] == [16, 10]
    assert driver_gids(_DriverFace(two))[1] == 0x35


def test_by_driver_order_picks_the_family_whose_reading_the_score_accepts():
    # the PDF font numbers its glyphs 1, 2, ...; the names give the original glyph IDs (slot + 3)
    word = "کوردستان"
    slots = {ch: _ORDER_LETTERS.index(ch) + 0x20 for ch in word}
    driver = {i + 1: s + 3 for i, s in enumerate(sorted(set(slots.values())))}
    pdf_gid = {orig: gid for gid, orig in driver.items()}
    blank = len(driver) + 1
    visual = [pdf_gid[slots[ch] + 3] for ch in reversed(word)]  # drawn in visual order
    sample = [*visual, blank, *visual]
    labels = {gid: Counter({"": 2}) for gid in driver}
    labels[blank] = Counter({"": 1})
    fp = lambda gid: None if gid == blank else f"fp{gid}"  # noqa: E731
    shifted = replace(_ORDER_TABLE, family="other", slots={s + 1: v for s, v in _ORDER_TABLE.slots.items()})
    tables = {"other": shifted, "toy": _ORDER_TABLE}
    score = lambda text: (text.count(word),) if word in text else None  # noqa: E731
    table, order = by_driver_order(tables, driver, labels, fp, sample, score)
    assert table is _ORDER_TABLE and order is _ORDER_TABLE.orders[0]
    assert on_driver(order, driver) == {gid: orig - 3 for gid, orig in driver.items()}
    assert by_driver_order(tables, driver, labels, fp, sample, lambda text: None) == (None, None)


def _driver_font(xref, sample):
    fi = SimpleNamespace(xref=xref, font_class=FontClass.C5, evidence="opaque font")
    return fi, SimpleNamespace(sample=sample)


def test_latin_driver_font_reads_in_the_macintosh_order():
    from kurdpdf.extract import _driver_fallback

    text = "Ecole Normale 1938"
    driver = {i + 1: ord(ch) - 29 for i, ch in enumerate(dict.fromkeys(text.replace(" ", "")))}
    pdf_gid = {chr(orig + 29): gid for gid, orig in driver.items()}
    blank = len(driver) + 1
    sample = [pdf_gid[ch] if ch != " " else blank for ch in text]
    drawn = {gid: Counter({"": 1}) for gid in driver} | {blank: Counter({"": 1})}
    fp = lambda gid: None if gid == blank else f"fp{gid}"  # noqa: E731
    assert mac_latin(driver, drawn, fp)
    fi, font = _driver_font(11, sample)
    found = {}
    _driver_fallback(fi, font, driver, drawn, fp, {}, found)
    assert fi.font_class == FontClass.LATIN and found[11].family == MAC_LATIN.family
    assert "".join(found[11].slots[found[11].order[g]][0] for g in sample if g != blank) == text.replace(" ", "")
    # Kurdish letters sit at glyph IDs past the ASCII part: no Latin font
    assert not mac_latin({**driver, blank + 1: 300}, {**drawn, blank + 1: Counter({"": 50})}, fp)


def test_driver_font_without_listed_words_takes_the_order_another_driver_font_confirmed():
    from kurdpdf.extract import _driver_fallback

    # a family whose letters sit past the ASCII part of the Macintosh order, as Ali-K's do
    order = {gid + 200: slot for gid, slot in _ORDER_TABLE.orders[0].items()}
    driver = {i + 1: orig for i, orig in enumerate(list(order)[:12])}  # a heading: few glyphs, no words
    drawn = {gid: Counter({"": 2}) for gid in driver}
    fp = lambda gid: f"fp{gid}"  # noqa: E731
    fi, font = _driver_font(6, list(driver))
    found = {}
    _driver_fallback(fi, font, driver, drawn, fp, {("toy", 1): (_ORDER_TABLE, order)}, found)
    assert fi.font_class == FontClass.C4 and "another driver font" in fi.evidence
    assert found[6].order == {gid: order[orig] for gid, orig in driver.items()}
    unread = {gid: orig + 500 for gid, orig in driver.items()}  # glyph IDs the order does not hold
    fi, font = _driver_font(7, list(unread))
    _driver_fallback(fi, font, unread, drawn, fp, {("toy", 1): (_ORDER_TABLE, order)}, found)
    assert fi.font_class == FontClass.C5 and 7 not in found


def test_known_words_score_rejects_junk_and_prefers_sorani():
    from kurdpdf.extract import _known_words

    score = _known_words(None)  # the built-in fallback list
    assert score("زمان کوردی کوردستان") is not None
    assert score("نزمب یتسرد قبلو") is None  # nothing listed
    assert score("کرد کوردی") is None  # two listed words are not enough


def test_shipped_ali_k_second_v_below():
    k = load_tables()["ali-k"]
    assert k.marks[0xEA] == k.marks[0xF8] == "below"  # drawn under ر in every Ali-K design


def test_shipped_ali_vowel_mark_slots():
    t = load_tables()
    a, k = t["ali-a"], t["ali-k"]
    assert a.slots[0xE4] == ("\u064e", "mark") and a.slots[0xEA] == ("\u0650", "mark")
    assert a.slots[0xEC] == k.slots[0xEC] == ("\u0651\u064e", "mark")
    assert k.slots[0xE9] == ("\u0651", "mark")
    assert 0xE4 not in k.slots and 0xEA not in k.slots  # Ali-K draws its v marks there


def test_shipped_ali_second_vowel_mark_run():
    # after the letter at 0xF1 (Ali-K گ, Ali-A ط) every design draws 0xE4-0xF0 again (005's Ali-A
    # sukun, kasra and shadda pairs at glyph IDs 242-252 were unread)
    t = load_tables()
    a, k = t["ali-a"], t["ali-k"]
    for s in range(0xF2, 0xFF):
        for table in (a, k):
            if s in table.slots:
                assert table.slots[s] == table.slots[s - 14], (table.family, hex(s))
    assert a.slots[0xF4] == ("ْ", "mark") and a.slots[0xF8] == ("ِ", "mark")
    assert a.slots[0xFE] == k.slots[0xFE] == ("ِّ", "mark")
    assert k.marks[0xF2] == "above" and k.marks[0xF8] == "below"


def test_identify_by_fingerprint_then_name():
    a = LegacyTable("a", 1, fingerprints={f"a{i}": i for i in range(5)} | {"shared": 9})
    b = LegacyTable("b", 1, fingerprints={"b0": 0, "shared": 9})
    tables = {"a": a, "b": b}
    assert identify(["a0", "a1", "a2", "shared"], "Whatever", tables) == (a, "fingerprint")
    assert identify(["shared", "a0"], "Whatever", tables) == (None, "")  # too few fingerprints
    assert identify(["a0", "a1", "a2", *map(str, range(20))], "x", tables) == (None, "")  # too small a share
    b.fingerprints |= {"a0": 0, "a1": 1, "a2": 2}
    assert identify(["a0", "a1", "a2"], "x", tables)[0] is a  # a tie goes to the hinted/first family
    assert identify(["a0", "a1", "a2"], "x", tables | {"b": b})[0] is a
    real = load_tables()
    assert identify([], "ABCDEF+Ali_K_Alwand", real)[1] == "name"
    assert identify([], "Times New Roman", real) == (None, "")


# -- marks --------------------------------------------------------------------------------------


def _legacy(chars, x, form="", y=100.0):
    g = glyph(chars, x, source="legacy" if chars else None, form=form, y=y)
    return g


def test_mark_composes_with_letter_at_same_origin():
    reh, alef = _legacy("ر", 10, "isol"), _legacy("ا", 20, "fina")
    mark = _legacy("", 10, "mark")
    left = compose_marks([(mark, "below")], [reh, mark, alef])
    assert left == 0 and reh.chars == "ڕ" and mark.form == "part" and mark.source == "legacy"


def test_dilan_stroke_makes_kaf_gaf():
    # the Dilan fonts draw گ as ک and a separate stroke; the stroke takes no other letter
    kaf, alef = _legacy("ک", 10, "medi"), _legacy("ا", 20, "fina")
    stroke = _legacy("", 10, "mark")
    assert compose_marks([(stroke, "bar")], [kaf, stroke, alef]) == 0 and kaf.chars == "گ"
    lam, stroke = _legacy("ل", 10, "init"), _legacy("", 10, "mark")
    assert compose_marks([(stroke, "bar")], [lam, stroke], lambda g: (10.0, 90.0, 12.0, 100.0)) == 1
    assert lam.chars == "ل"


def test_mark_on_a_ligature_goes_to_the_letter_under_its_ink():
    # Ali-K's لي ligature drawn with the v at its left end, over the ي: لێ, not ڵي; with the v at
    # the right end (over ل) it is ڵي, and without ink boxes the first letter takes it
    inks = {}

    def case(mark_x):
        lig, mark = _legacy("لي", 10, "liga"), _legacy("", 10, "mark")
        inks.update({id(lig): (10.0, 90.0, 18.5, 100.0), id(mark): (mark_x, 88.0, mark_x + 2.2, 90.0)})
        assert compose_marks([(mark, "above")], [mark, lig], lambda g: inks.get(id(g))) == 0
        return lig.chars

    assert case(10.2) == "لێ"
    assert case(16.0) == "ڵي"
    lig, mark = _legacy("لي", 10, "liga"), _legacy("", 10, "mark")
    compose_marks([(mark, "above")], [mark, lig])
    assert lig.chars == "ڵي"


def test_mark_at_the_next_letters_pen_goes_to_the_letter_beside_it_that_takes_it():
    # Ali-K designs that draw the v at the pen of the next letter (028, 021): the v of ڕ just past
    # the end of ر's tail under ە (بنەڕەتی), the v of ێ at the far end of the kashidas after ی
    # (یەکێـــک); a letter drawn between the mark and the taker, or too wide a gap, keeps it unread
    def run(kind, letters, mark_x, mark_ink, size=14.0):
        inks = {}
        glyphs = []
        for chars, x, form, box in letters:
            g = _legacy(chars, x, form)
            g.size = size
            inks[id(g)] = box
            glyphs.append(g)
        mark = _legacy("", mark_x, "mark")
        mark.size = size
        inks[id(mark)] = mark_ink
        left = compose_marks([(mark, kind)], [*glyphs, mark], lambda g: inks.get(id(g)))
        return left, [g.chars for g in glyphs]

    reh = ("ر", 253.1, "isol", (252.8, 95.0, 257.0, 100.0))
    heh = ("ە", 249.5, "isol", (250.4, 94.0, 252.5, 100.0))
    assert run("below", [reh, heh], 249.5, (249.8, 101.0, 252.1, 103.0)) == (0, ["ڕ", "ە"])
    yeh = ("ی", 166.6, "medi", (166.4, 92.0, 172.5, 100.0))
    kashidas = [("ـ", x, "isol", (x - 0.2, 98.0, x + 3.0, 100.0)) for x in (158.3, 161.0, 163.8)]
    kaf = ("ک", 148.0, "fina", (148.0, 91.0, 158.9, 100.0))
    left, chars = run("above", [yeh, *kashidas, kaf], 158.3, (159.3, 88.0, 162.5, 92.0), size=18.0)
    assert left == 0 and chars[0] == "ێ" and chars[-1] == "ک"
    noon = ("ن", 252.6, "medi", (252.6, 95.0, 253.0, 100.0))
    far = ("ر", 260.0, "isol", (259.7, 95.0, 264.0, 100.0))
    assert (
        run(
            "below", [("ر", 253.6, "isol", (253.3, 95.0, 257.0, 100.0)), noon, heh], 249.5, (249.8, 101.0, 252.1, 103.0)
        )[0]
        == 1
    )
    assert run("below", [far, heh], 249.5, (249.8, 101.0, 252.1, 103.0)) == (1, ["ر", "ە"])


def test_long_kashida_run_after_the_letter_keeps_its_mark_in_reach():
    # 021's کــــە مێــــک: the v of ێ at the far end of four kashidas, 6.7 pt from ی at 18 pt
    inks = {}

    def at(chars, x, form, box):
        g = _legacy(chars, x, form)
        g.size, inks[id(g)] = 18.0, box
        return g

    yeh = at("ی", 184.6, "medi", (184.4, 142.9, 190.5, 151.3))
    kashidas = [at("ـ", x, "isol", (x - 0.1, 146.3, x + 3.0, 148.2)) for x in (173.5, 176.3, 179.0, 181.8)]
    kaf = at("ک", 163.2, "fina", (163.2, 138.9, 174.1, 148.2))
    mark = at("", 173.5, "mark", (174.6, 138.6, 177.7, 142.3))
    assert compose_marks([(mark, "above")], [yeh, *kashidas, kaf, mark], lambda g: inks.get(id(g))) == 0
    assert yeh.chars == "ێ" and kaf.chars == "ک"
    # a kashida run that does not join the letter does not stretch it
    yeh.chars, mark.source, mark.form = "ی", None, "mark"
    inks[id(yeh)] = (186.4, 142.9, 192.5, 151.3)
    assert compose_marks([(mark, "above")], [yeh, *kashidas, kaf, mark], lambda g: inks.get(id(g))) == 1


def test_mark_typed_twice_over_a_composed_mark_is_part_of_its_letter():
    # 028 draws the v of ڕ twice at one place, in two glyphs; one composes, the other is no letter
    reh = _legacy("ر", 274.4, "isol")
    first, second = _legacy("", 274.4, "mark"), _legacy("", 274.4, "mark")
    inks = {id(reh): (274.0, 254.5, 278.2, 259.5), id(first): (274.7, 260.4, 277.0, 262.6)}
    inks[id(second)] = (274.8, 260.3, 277.1, 262.4)
    left = compose_marks([(first, "below"), (second, "below")], [reh, first, second], lambda g: inks.get(id(g)))
    assert left == 0 and reh.chars == "ڕ" and second.source == "legacy" and second.form == "part"
    # a second mark further off (a letter's width past the composed one) stays unread
    reh2, a, b = _legacy("ر", 274.4, "isol"), _legacy("", 274.4, "mark"), _legacy("", 274.4, "mark")
    inks = {id(reh2): inks[id(reh)], id(a): inks[id(first)], id(b): (285.0, 260.3, 287.3, 262.4)}
    assert compose_marks([(a, "below"), (b, "below")], [reh2, a, b], lambda g: inks.get(id(g))) == 1


def test_mark_typed_twice_at_the_next_pen_is_part_of_the_composed_letter():
    # 005's Ali_K_Sahifa دەبەستێت: the v of ێ struck twice, the second at the pen of the ت before it
    yeh, teh = _legacy("ی", 83.8, "medi"), _legacy("ت", 88.0, "medi")
    first, second = _legacy("", 83.8, "mark"), _legacy("", 88.0, "mark")
    for g in (yeh, teh, first, second):
        g.size = 15.0
    inks = {id(yeh): (83.6, 407.5, 88.1, 414.1), id(teh): (87.9, 404.7, 92.4, 411.1)}
    inks |= {id(first): (83.8, 404.3, 86.5, 406.9), id(second): (88.0, 404.3, 90.7, 406.9)}
    glyphs = [yeh, first, teh, second]
    assert compose_marks([(first, "above"), (second, "above")], glyphs, lambda g: inks.get(id(g))) == 0
    assert (yeh.chars, teh.chars, second.form) == ("ێ", "ت", "part")
    look = lambda g: inks.get(id(g))  # noqa: E731
    # a smaller mark there (another sign) or one on another height is not the same key struck again
    for box in ((88.0, 404.3, 89.4, 405.6), (88.0, 400.0, 90.7, 402.6)):
        yeh.chars, teh.chars = "ی", "ت"
        first, second = _legacy("", 83.8, "mark"), _legacy("", 88.0, "mark")
        first.size = second.size = 15.0
        inks |= {id(first): (83.8, 404.3, 86.5, 406.9), id(second): box}
        glyphs = [yeh, first, teh, second]
        assert compose_marks([(first, "above"), (second, "above")], glyphs, look) == 1


def test_v_typed_on_the_wrong_side_of_a_one_sided_letter():
    # 026: the v drawn above ر (پڒ, which the text layer reads پڕ) and under لا (بەڵام)
    def run(kind, chars, form, letter_ink, mark_ink):
        letter, mark = _legacy(chars, 10, form), _legacy("", 10, "mark")
        inks = {id(letter): letter_ink, id(mark): mark_ink}
        return compose_marks([(mark, kind)], [letter, mark], lambda g: inks.get(id(g))), letter.chars, mark.form

    assert run("above", "ر", "fina", (129.4, 92.3, 135.8, 98.6), (130.5, 87.3, 133.0, 90.2)) == (0, "ڒ", "part")
    assert run("below", "لا", "liga", (406.6, 76.1, 411.8, 83.6), (406.3, 86.7, 408.8, 89.5)) == (0, "ڵا", "part")
    # beside the letter's ink, not over it: unread
    assert run("above", "ر", "fina", (129.4, 92.3, 135.8, 98.6), (135.0, 87.3, 137.5, 90.2))[0] == 1
    # a letter that takes no v either way keeps it unread
    assert run("above", "د", "isol", (129.4, 92.3, 135.8, 98.6), (130.5, 87.3, 133.0, 90.2))[0] == 1


def test_marks_of_text_drawn_twice_go_to_their_own_copy():
    # fake bold: the same ی + v drawn again 0.3 pt lower at the same x; each v belongs to the ی of
    # its own copy, or one ی takes both marks and the other stays ی
    yeh1, yeh2 = _legacy("ی", 10, "fina", y=100.0), _legacy("ی", 10, "fina", y=100.3)
    v1, v2 = _legacy("", 10, "mark", y=100.0), _legacy("", 10, "mark", y=100.3)
    assert compose_marks([(v1, "above"), (v2, "above")], [yeh1, v1, yeh2, v2]) == 0
    assert yeh1.chars == yeh2.chars == "ێ"


def test_marks_of_text_drawn_twice_in_the_same_place_go_to_their_own_copy():
    # the same چ ی ئ with its v drawn twice at one position (each copy: mark, then its letter):
    # both ی read ێ, and no mark is left over because the other copy's ی took it first
    def copy():
        return [_legacy("چ", 4, "fina"), _legacy("", 10, "mark"), _legacy("ی", 10, "medi"), _legacy("ئ", 14, "init")]

    first, second = copy(), copy()
    marks = [(first[1], "above"), (second[1], "above")]
    assert compose_marks(marks, first + second) == 0
    assert first[2].chars == second[2].chars == "ێ"
    # a letter that is ێ in the table (not composed here) still stops a stray mark
    yeh, ae = _legacy("ێ", 10, "fina"), _legacy("ی", 11, "medi")
    stray = _legacy("", 10, "mark")
    assert compose_marks([(stray, "above")], [stray, yeh, ae]) == 1 and ae.chars == "ی"


def test_shipped_ali_teh_reh_and_teh_meem_ligatures():
    # read from renders of every Ali-K and Ali-A design: ت with two dots joined to ر (not نز), and
    # Ali-A's تم
    t = load_tables()
    assert t["ali-k"].slots[0x16] == t["ali-a"].slots[0x16] == ("تر", "liga")
    assert t["ali-a"].slots[0x03] == ("تم", "liga")
    tr, v = _legacy("تر", 10, "liga"), _legacy("", 10, "mark")
    assert compose_marks([(v, "below")], [tr, v]) == 0 and tr.chars == "تڕ"


def test_shipped_ali_a_reads_the_ligature_and_bracket_slots_ali_k_reads():
    # 005's Ali-A-Sahifa/Sharif draw بي ني تي (أمتي) and Ali-A-Traditional في لى and brackets in
    # slots the derived Ali-A table left empty; every Ali-A design draws them as Ali-K does
    t = load_tables()
    a, k = t["ali-a"], t["ali-k"]
    for slot in (0x1C, 0x1D, 0x1E, 0x1F, 0x28, 0x29, 0x8D, 0x9F):
        assert a.slots[slot] == k.slots[slot]
    assert a.slots[0x95] == ("لى", "liga")
    assert sum(s in (0x1D, 0x1E, 0x1F, 0x95, 0x9F) for s in a.fingerprints.values()) >= 5 * 15


def test_mark_without_letter_stays_unresolved():
    alef = _legacy("ا", 10, "fina")
    far, wrong = _legacy("", 40, "mark"), _legacy("", 10, "mark")
    assert compose_marks([(far, "above"), (wrong, "below")], [alef, far, wrong]) == 2
    assert far.source is None and wrong.source is None and alef.chars == "ا"  # never guessed (FR-40)


# -- a PDF set in a legacy font -----------------------------------------------------------------


@pytest.fixture(scope="module")
def ali_k() -> pymupdf.Font:
    files = sorted(ALI_K.glob("*.[tT][tT][fF]")) if ALI_K.is_dir() else []
    if not files:
        pytest.skip("temp/fonts/legacy/Ali_K_Sahifa is missing")
    return files[0]


def _slot(table: LegacyTable, chars: str, form: str) -> int:
    return next(s for s, v in sorted(table.slots.items()) if v == (chars, form))


def _legacy_pdf(path, fontfile, runs):
    """One line drawn glyph by glyph, left to right; ``runs`` holds (slot, is_mark), a mark after its letter."""
    doc = pymupdf.open()
    page = doc.new_page()
    font = pymupdf.Font(fontfile=str(fontfile))
    x = last = 60.0
    size = 20
    for slot, is_mark in runs:  # a mark is drawn at its letter's pen position, as legacy PDFs do
        ch = chr(0xF200 + slot)
        page.insert_text((last if is_mark else x, 100), ch, fontname="F0", fontfile=str(fontfile), fontsize=size)
        if not is_mark:
            last, x = x, x + font.text_length(ch, size)
    doc.save(path)
    return path


DILAN = ROOT / "temp" / "fonts" / "legacy" / "Dilan" / "KDAVESTA.TTF"


def test_dilan_pdf_reads_marks_and_strokes(tmp_path):
    # KDAVESTA draws the v of ێ and the stroke of گ as spacing glyphs typed before their letter,
    # each word in visual order: "بێ دەگەڵ (کورد)"
    if not DILAN.is_file():
        pytest.skip("temp/fonts/legacy/Dilan/KDAVESTA.TTF is missing")
    words = [
        [0x28, 0x65, 0x69, 0xCC, 0xB7, 0x29],  # (کورد): the leftmost glyph, drawn (, closes
        [0xA2, 0xD2, 0xF6, 0xB8, 0xD1, 0x65],  # دەگەڵ
        [0xE5, 0x4F, 0x49],  # بێ
    ]
    doc = pymupdf.open()
    page = doc.new_page()
    text = chr(0xF220).join("".join(chr(0xF200 + s) for s in w) for w in words)  # its space is slot 0x20
    page.insert_text((60, 100), text, fontname="F0", fontfile=str(DILAN), fontsize=20)
    doc.save(tmp_path / "dilan.pdf")
    result = KurdPDF(tmp_path / "dilan.pdf").extract()
    assert any(f.font_class == FontClass.C4 and "dilan" in f.evidence for f in result.fonts)
    assert result.pages[0].resolved.strip() == "بێ دەگەڵ (کورد)"


def test_legacy_pdf_is_read_slot_by_slot(tmp_path, ali_k):
    k = load_tables()["ali-k"]
    s = lambda c, f: (_slot(k, c, f), False)  # noqa: E731
    reh_v = [(_slot(k, "ر", "isol"), False), (0xF8, True)]  # ڕ is ر plus the v below
    # "ڕووبار کوردستان" drawn left to right: the second word first, then the filler "@" as space
    kurdistan = [
        s("ن", "isol"),
        s("ا", "fina"),
        s("ت", "medi"),
        s("س", "init"),
        s("د", "isol"),
        s("ر", "isol"),
        s("و", "fina"),
        s("ک", "init"),
    ]
    rubar = [s("ر", "isol"), s("ا", "fina"), s("ب", "init"), s("و", "isol"), s("و", "isol"), *reh_v]
    pdf = _legacy_pdf(tmp_path / "k.pdf", ali_k, [*kurdistan, (0x20, False), *rubar])
    doc = KurdPDF(pdf).extract()
    font = next(f for f in doc.fonts if f.font_class == FontClass.C4)
    assert "legacy table ali-k" in font.evidence and "by fingerprint" in font.evidence
    page = doc.pages[0]
    assert page.coverage == 1.0 and set(page.sources) == {"legacy"}
    assert page.resolved == "ڕووبار کوردستان"


def test_rotated_page_reads_like_upright(tmp_path, sorani_font, ref_atlas):  # noqa: F811
    # content drawn turned a quarter, shown upright by /Rotate 90 (as Distiller writes landscape books)
    src = pymupdf.open(_shaped(tmp_path / "u.pdf", sorani_font, SORANI_SAMPLE))
    doc = pymupdf.open()
    page = doc.new_page(width=842, height=595)
    page.show_pdf_page(page.rect, src, 0, rotate=90)
    page.set_rotation(90)
    doc.save(tmp_path / "r.pdf")
    page = KurdPDF(tmp_path / "r.pdf", atlas=ref_atlas).extract().pages[0]
    assert cer(page.resolved, SORANI_SAMPLE) <= 0.03


def test_by_glyph_order_chooses_the_reading_the_rank_prefers():
    # two families with the same slots and order, one drawing Kurdish letters, one Arabic stand-ins
    kurdish = replace(_ORDER_TABLE, family="kurdish")
    arabic = replace(
        _ORDER_TABLE,
        family="arabic",
        slots={s: ({"ە": "ة", "ی": "ي", "پ": "ث"}.get(ch, ch), f) for s, (ch, f) in _ORDER_TABLE.slots.items()},
    )
    pairs = [(0x20 + i + 3, 0x20 + i) for i in range(len(_ORDER_LETTERS))]
    labels = _labels(pairs)
    chars = [chr(s + 0x20) for _, s in pairs]
    tables = {"arabic": arabic, "kurdish": kurdish}
    for prefer in ("ە", "ة"):
        rank = lambda t, p=prefer: (p in t,)  # noqa: E731
        table, order, agree, _ = by_glyph_order(tables, labels, lambda g: f"fp{g}", chars, rank)
        assert table.family == ("kurdish" if prefer == "ە" else "arabic")
        assert order == _ORDER_TABLE.orders[0] and agree == len(pairs)


def test_by_glyph_order_needs_the_order_and_the_letters():
    pairs = [(0x20 + i + 3, 0x20 + i) for i in range(len(_ORDER_LETTERS))]
    chars = [chr(s + 0x20) for _, s in pairs]
    # a table that reads only half the glyphs the font draws is no candidate
    half = replace(_ORDER_TABLE, slots=dict(list(_ORDER_TABLE.slots.items())[:15]))
    assert by_glyph_order({"half": half}, _labels(pairs), lambda g: f"fp{g}", chars, lambda t: (0,))[0] is None
    # glyph IDs out of the family order
    renumbered = [(0x20 + i + 3, 0x20 + (i * 7) % 30) for i in range(20)]
    toy = {"toy": _ORDER_TABLE}
    assert by_glyph_order(toy, _labels(renumbered), lambda g: f"fp{g}", chars, lambda t: (0,))[0] is None
