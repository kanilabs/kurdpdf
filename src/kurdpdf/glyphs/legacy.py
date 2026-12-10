"""Legacy Kurdish fonts: per-family glyph tables (PRD FR-37).

Fonts such as Ali-K, Ali-A and Zanest draw Kurdish letters at Latin code points. Every font of a
family puts the same letter in the same *slot*: the font's cmap entry is ``U+F200 + slot``, and a
PDF names the slot through its ToUnicode value (a cp1252 character, ``U+F0xx`` or ``U+F2xx``).

A table maps slot -> (characters, joining form). It is applied per glyph, before ordering, never as
string replacement. The family is identified by glyph outline fingerprints (a renamed or subset
font still matches); the font name is only a fallback hint. Tables hold fingerprints and labels,
never outlines (FR-35), and are derived from the legacy fonts and Unicode reference fonts with
``derive_tables()``: a slot takes the letter of the reference glyph with the same outline.

Some legacy letters are a base glyph plus a separate mark glyph (Ali-K draws ڕ as ر with a small v
below). Mark glyphs are composed with the letter under them by position (``compose_marks``); a mark
with nothing to compose with stays unresolved (FR-40).
"""

from __future__ import annotations

import gzip
import json
import math
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from ..model import Glyph
from .atlas import iter_font_files, shape_entries
from .faces import face_names, load_face
from .fingerprint import outline_fingerprint

FORMAT = 1
TABLE_DIR = Path(__file__).resolve().parent.parent / "data" / "legacy"
SLOT_BASE = 0xF200
MIN_VOTES = 3  # fingerprints a family must hold to identify a font by its outlines
MIN_SHARE = 0.3  # ... and the share of the font's fingerprints it must hold
PRIORITY = ("ali-k", "zanest", "ali-a")  # a tie means only shared glyphs were used; prefer Kurdish
MAP_MIN = 100  # glyphs drawn before a Unicode font's map is compared with its family table
MAP_AGREE = 0.55  # share of them whose ToUnicode letter matches the table, below which the map is wrong
ORDER_MIN = 10  # glyph IDs that must agree with a family glyph order before a font is read by it
ORDER_AGREE = 0.75  # ... and the share of the compared glyph IDs that must agree
ORDER_COVER = 0.95  # share of a font's drawn glyphs a table must read to be chosen by glyph order alone
# letters with one skeleton: Ali-K documents type ە as ة, پ as ث, ۆ as ؤ, ڕ as ر with a mark ...
SKELETON = {
    c: k
    for k, g in enumerate(
        ("اأإآٱ", "بتثپ", "جچحخ", "دذ", "رزڕژ", "سش", "صض", "طظ", "عغ", "فڤق", "کكگ", "لڵ", "هەةھہ", "وۆؤ", "یيىێې")
    )
    for c in g
}
KURDISH = set("پچژگڤڕڵێۆەکیۊ")
REFERENCE_LETTERS = "پچژگ"  # a reference font votes only when its cmap has these (honest Kurdish fonts)

# Name hints, used for derivation and as the fallback when no outline matches (never first, FR-37).
NAME_HINTS = {
    "ali-k": r"(?<![a-z])ali[-_ ]?k(?![a-z])|^al_k",  # not Thalia, Natalia
    "ali-a": r"(?<![a-z])ali[-_ ]?a(?![a-z])|^al_a",
    "zanest": r"zanest",
    # one byte encoding drawn by seven designs; "Unikurd Nali" and other Unicode fonts are not it
    "halabja": r"(?:^|\+)(?:halabja|mewlewi|kerkuk|diyarbekir|nesrin|nali|mettin)regular",
    # the old Dilan byte fonts (KDAVESTA …, printed as K-Dylan-Avesta…); KDMEM, KDZIN and the web
    # designs are Unicode fonts
    "dilan": r"k-?dylan|(?:^|\+)kd(?:apo|asngr|avesta|bbthr|cizri|dewane|dildar|dylan|goran|hkkoy|mewlwi"
    r"|mezda|nali|nihdol|pirmrd|smnd[os]i?|talbni|teyran|xani|ybesnr|yezdn|zara)(?![a-z])",
    # Mac Arabic XT fonts of Kurdish books (KXtGIHaneLight, KXtSAlwaBold, the ...Arabic layouts)
    "kxt": r"(?:^|\+)kxt[a-z]",
}
HAND_LABELLED = {"halabja", "dilan", "kxt"}  # tables read from glyph renders, not derived from reference fonts
# Family facts the reference fonts cannot give, checked against renders of the glyphs.
# 0xE4: the low v over ی teeth; 0xEA: a second v below, a little higher than 0xF8 in some designs
MARKS = {"ali-k": {0xF8: "below", 0xEA: "below", 0xF2: "above", 0xE4: "above"}}
DOUBLED_SHARE = 0.8  # of each ink: a leftover mark over a composed mark of its side is that mark typed twice
BESIDE_GAP = 0.2  # font sizes: a leftover mark this close beside a composed mark of its side is typed twice too
CHAIN_GAP = 0.05  # font sizes between kashidas that still join (_taker_beside)
TAKER_GAP = 0.3  # font sizes between a mark's ink and a letter beside it that takes it (_taker_beside)
# Readings that override the votes. Brackets are the drawn shapes (the ordering step mirrors them);
# Ali-K de/df are lam with a v above, which some reference fonts draw at another letter. ALI_SHARED
# are glyphs no reference font draws, read from renders of the Ali-K and Ali-A designs: ligatures,
# symbols (one design draws a star for *, another straight quotes) and the ornate parentheses.
# The four thin bars at 0x0c-0x0f (joiner and direction stand-ins) are left without a reading.
ALI_SHARED = {
    0x01: ("الله", "liga"),
    0x10: ("لمح", "liga"),
    0x11: ("لمج", "liga"),
    0x16: ("تر", "liga"),  # every design draws ت (two dots) joined to ر; the votes gave نز
    0x22: ('"', "isol"),
    0x26: ("×", "isol"),
    0x27: ("÷", "isol"),
    0x2A: ("*", "isol"),
    0x3C: ("“", "isol"),
    0x3E: ("”", "isol"),
    0x5E: (",", "isol"),
    0x7B: ("\ufd3e", ""),
    0x7D: ("\ufd3f", ""),
    # vowel marks with their own advance, typed after the letter
    0xE5: ("\u064f", "mark"),
    0xE7: ("\u064b", "mark"),
    0xE8: ("\u064c", "mark"),
    0xE9: ("\u0651", "mark"),
    0xEB: ("\u064d", "mark"),
    0xEC: ("\u0651\u064e", "mark"),
    0xED: ("\u0651\u064f", "mark"),
    0xEE: ("\u0651\u064b", "mark"),
    0xEF: ("\u0651\u064c", "mark"),
    0xF0: ("\u0651\u0650", "mark"),
    # after the letter at 0xF1 (Ali-K گ, Ali-A ط) the run 0xE4-0xF0 is drawn again; the Traditional
    # designs draw other shadda pairs at 0xFA-0xFD, but typists used the keys (005: الَّذِينَ, تَخُطُّهُ)
    0xF3: ("\u064f", "mark"),
    0xF5: ("\u064b", "mark"),
    0xF6: ("\u064c", "mark"),
    0xF7: ("\u0651", "mark"),
    0xF9: ("\u064d", "mark"),
    0xFA: ("\u0651\u064e", "mark"),
    0xFB: ("\u0651\u064f", "mark"),
    0xFC: ("\u0651\u064b", "mark"),
    0xFD: ("\u0651\u064c", "mark"),
    0xFE: ("\u0651\u0650", "mark"),
}
# Ali-A also has fatha, sukun and kasra where Ali-K draws its v marks and ع
ALI_A_MARKS = {
    0xE4: ("\u064e", "mark"),
    0xE6: ("\u0652", "mark"),
    0xEA: ("\u0650", "mark"),
    0xF2: ("\u064e", "mark"),
    0xF4: ("\u0652", "mark"),
    0xF8: ("\u0650", "mark"),
}
EXTRA = {
    "ali-k": {
        **ALI_SHARED,
        0x04: ("پم", "liga"),
        0x28: ("(", ""),
        0x29: (")", ""),
        0xDE: ("ڵ", "isol"),
        0xDF: ("ڵ", "fina"),
    },
    "ali-a": {
        **ALI_SHARED,
        **ALI_A_MARKS,
        0x03: ("تم", "liga"),
        0x04: ("ثم", "liga"),
        # every Ali-A design draws these as Ali-K does (the votes left them empty); 0x95 has a dotless ى
        0x1C: ("لي", "liga"),
        0x1D: ("بي", "liga"),
        0x1E: ("تي", "liga"),
        0x1F: ("ني", "liga"),
        0x28: ("(", ""),
        0x29: (")", ""),
        0x8D: ("نح", "liga"),
        0x95: ("لى", "liga"),
        0x9F: ("في", "liga"),
    },
}
PREFER_KURDISH = {"ali-k": True, "ali-a": False, "zanest": True}  # Ali-A is the Arabic layout
COMPOSE = {
    "below": {"ر": "ڕ"},
    "above": {"ل": "ڵ", "و": "ۆ", "ی": "ێ", "ي": "ێ"},
    "bar": {"ک": "گ", "ك": "گ"},  # the Dilan fonts draw گ as ک and its stroke
}
# a v typed on the other side of a letter that takes it on one side only (_wrong_side): ر with
# the v above is ڒ, which the text layer reads ڕ; Unicode has no ل with a v below, so it is ڵ
WRONG_SIDE = {"above": {"ر": "ڒ"}, "below": {"ل": "ڵ"}}
WRONG_SIDE_SHARE = 0.75  # of the mark's ink width drawn over the letter's ink


@dataclass(slots=True)
class LegacyTable:
    family: str
    version: int
    slots: dict[int, tuple[str, str]] = field(default_factory=dict)  # slot -> (chars, form)
    marks: dict[int, str] = field(default_factory=dict)  # slot -> "above" | "below"
    fingerprints: dict[str, int] = field(default_factory=dict)  # outline fingerprint -> slot
    name_hint: str = ""
    # glyph orders of the family's fonts (glyph ID -> slot), most common first; see ``gid_order``
    orders: list[dict[int, int]] = field(default_factory=list)
    order: dict[int, int] | None = None  # the order one PDF font was checked to follow (not saved)

    def slot_for(self, g: Glyph) -> int | None:
        """The glyph's slot: from its outline when the table knows it, then from its glyph ID when
        the font follows one of the family's glyph orders, else from its ToUnicode value."""
        if g.fingerprint and g.fingerprint in self.fingerprints:
            return self.fingerprints[g.fingerprint]
        if self.order is not None and g.gid in self.order:
            return self.order[g.gid]
        return slot_of(g.unicode)

    def to_json(self) -> dict:
        return {
            "format": FORMAT,
            "family": self.family,
            "version": self.version,
            "name_hint": self.name_hint,
            "slots": {f"{s:#04x}": list(v) for s, v in sorted(self.slots.items())},
            "marks": {f"{s:#04x}": k for s, k in sorted(self.marks.items())},
            "fingerprints": dict(sorted(self.fingerprints.items())),
            "orders": [{str(g): s for g, s in sorted(o.items())} for o in self.orders],
        }

    @classmethod
    def from_json(cls, data: dict) -> LegacyTable:
        if data.get("format") != FORMAT:
            raise ValueError(f"legacy table has format {data.get('format')!r}, expected {FORMAT}")
        return cls(
            data["family"],
            int(data["version"]),
            {int(s, 16): (v[0], v[1]) for s, v in data["slots"].items()},
            {int(s, 16): k for s, k in data["marks"].items()},
            {fp: int(s) for fp, s in data["fingerprints"].items()},
            data.get("name_hint", ""),
            [{int(g): int(s) for g, s in o.items()} for o in data.get("orders", [])],
        )

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(path, "wt", encoding="utf-8") as fh:
            json.dump(self.to_json(), fh, ensure_ascii=False, separators=(",", ":"))


def byte_slot(byte: int) -> int | None:
    """Slot of a single-byte code: the printable bytes in order, 0x7F skipped."""
    if byte < 0x20 or byte == 0x7F or byte > 0xFF:
        return None
    return byte - 0x20 if byte < 0x7F else byte - 0x21


def slot_of(value: str) -> int | None:
    """Slot named by a PDF ToUnicode value, or None when it names none."""
    if len(value) != 1:
        return None
    o = ord(value)
    if SLOT_BASE <= o <= SLOT_BASE + 0xFF:
        return o - SLOT_BASE
    if 0xF000 <= o <= 0xF0FF:
        return byte_slot(o - 0xF000)
    try:
        return byte_slot(value.encode("cp1252")[0])
    except UnicodeEncodeError:
        return byte_slot(o) if o <= 0xFF else None


def code_slot(cp: int) -> int | None:
    """Slot of a code point in a legacy font's own cmap."""
    if SLOT_BASE <= cp <= SLOT_BASE + 0xFF:
        return cp - SLOT_BASE
    return slot_of(chr(cp))


@lru_cache(maxsize=4)
def load_tables(directory: str = str(TABLE_DIR)) -> dict[str, LegacyTable]:
    tables = {}
    for path in sorted(Path(directory).glob("*.json.gz")):
        with gzip.open(path, "rt", encoding="utf-8") as fh:
            table = LegacyTable.from_json(json.load(fh))
        tables[table.family] = table
    return tables


def family_from_name(name: str, tables: Iterable[str] | None = None) -> str | None:
    for family, pattern in NAME_HINTS.items():
        if (tables is None or family in tables) and re.search(pattern, name, re.I):
            return family
    return None


def identify(fingerprints: Iterable[str], name: str, tables: dict[str, LegacyTable]) -> tuple[LegacyTable | None, str]:
    """The family of a font: by outline fingerprints, else by name hint.

    A family wins on the number of the font's fingerprints it holds, then on those only it holds
    (Ali-K and Ali-A share most outlines), then on the name hint, then on ``PRIORITY``. It needs
    ``MIN_VOTES`` fingerprints and ``MIN_SHARE`` of the font's, so a Unicode font that happens to
    share some outlines with a legacy family keeps its own map. Returns (table, how) where how is
    "fingerprint", "name" or "".
    """
    fps = set(fingerprints)
    held = {f: fps & t.fingerprints.keys() for f, t in tables.items()}
    hinted = family_from_name(name, tables)
    if fps:

        def rank(f: str) -> tuple:
            unique = held[f] - set().union(*(h for g, h in held.items() if g != f))
            order = PRIORITY.index(f) if f in PRIORITY else len(PRIORITY)
            return len(held[f]), len(unique), f == hinted, -order

        best = max(tables, key=rank, default=None)
        if best and len(held[best]) >= MIN_VOTES and len(held[best]) >= MIN_SHARE * len(fps):
            return tables[best], "fingerprint"
    return (tables[hinted], "name") if hinted else (None, "")


def map_agreement(table: LegacyTable, labels: dict[str, Counter]) -> tuple[float, int]:
    """How well a font's ToUnicode letters match its family table: (share, glyphs compared).

    ``labels`` maps the font's outline fingerprints to the ToUnicode values drawn with them. Only
    glyphs the table knows as an Arabic letter are compared, by skeleton (``SKELETON``), so the
    usual Ali-K stand-ins (ة for ە, ث for پ) agree, and a map in another font's order does not.
    """
    agree = total = 0
    for fp, values in labels.items():
        slot = table.fingerprints.get(fp)
        chars = table.slots.get(slot, ("", ""))[0] if slot is not None else ""
        if not chars or not "\u0621" <= chars[0] <= "\u06ff":
            continue
        value, _ = values.most_common(1)[0]
        n = sum(values.values())
        total += n
        a, b = value[:1], chars[0]
        agree += n * (a == b or (a in SKELETON and SKELETON.get(a) == SKELETON.get(b)))
    return (agree / total if total else 1.0), total


def gid_order(
    table: LegacyTable, gid_labels: dict[int, Counter], fingerprint: Callable[[int], str | None]
) -> tuple[dict[int, int] | None, int, int]:
    """The family glyph order a font follows, if any: (order, glyph IDs that agree, compared).

    Legacy fonts of one design keep their glyphs in a fixed order, and PDF producers keep the
    glyph IDs when they subset them, but not always the codes: Word gives glyphs outside the
    symbol cmap (the kashida it adds for justification, ligatures) new codes such as ``!``, and a
    slightly re-encoded program loses its fingerprints. Each glyph ID drawn is compared with an
    order by the slot its outline names, else by the slot its ToUnicode value names; a glyph ID
    counts once. An order needs ``ORDER_MIN`` glyph IDs that agree and ``ORDER_AGREE`` of those
    compared, so a renumbered subset or a design in another order is not read by it.
    """

    def same(a: int, b: int) -> bool:
        return (
            a == b
            or (a in table.slots and table.slots[a] == table.slots.get(b))
            or (a in table.marks and table.marks[a] == table.marks.get(b))
        )

    known: dict[int, int] = {}
    for gid, values in gid_labels.items():
        slot = table.fingerprints.get(fingerprint(gid) or "")
        if slot is None:
            slot = slot_of(values.most_common(1)[0][0])
        if slot is not None and (slot in table.slots or slot in table.marks):
            known[gid] = slot
    best: tuple[dict[int, int] | None, int, int] = (None, 0, 0)
    for order in table.orders:
        compared = [g for g in known if g in order]
        agree = sum(same(known[g], order[g]) for g in compared)
        if agree > best[1]:
            best = (order, agree, len(compared))
    order, agree, total = best
    if order is None or agree < ORDER_MIN or agree < ORDER_AGREE * total:
        return None, agree, total
    return order, agree, total


def by_glyph_order(
    tables: dict[str, LegacyTable],
    gid_labels: dict[int, Counter],
    fingerprint: Callable[[int], str | None],
    chars: Iterable[str],
    rank: Callable[[str], tuple],
) -> tuple[LegacyTable | None, dict[int, int] | None, int, int]:
    """The family of a legacy font that no fingerprint or name identifies, from its glyph order.

    A design missing from the reference fonts (an Ali-K naskh named after the Arabic font it
    imitates) still keeps the family's glyph order and slots. A table is a candidate when the font
    follows one of its orders (``gid_order``) and the table reads ``ORDER_COVER`` of the glyphs the
    font draws with an outline. Ali-K and Ali-A share their slots and differ in the letters drawn
    there (ە and ة, ی and ي, پ and ث), so the candidates read the font's text and ``rank`` (a
    language score of the text as written) chooses. Returns (table, order, agree, compared).
    """
    text = "".join(chars)
    best: tuple = (None, None, 0, 0)
    best_rank: tuple | None = None
    for table in tables.values():
        if not table.orders:
            continue
        order, agree, total = gid_order(table, gid_labels, fingerprint)
        if order is None:
            continue
        drawn = read = 0
        for gid, values in gid_labels.items():
            if fingerprint(gid) is None:
                continue  # blanks and fillers
            n = sum(values.values())
            drawn += n
            slot = order.get(gid)
            read += n if slot is not None and (slot in table.slots or slot in table.marks) else 0
        if not drawn or read < ORDER_COVER * drawn:
            continue
        decoded = "".join(
            " " if (s := slot_of(c)) == 0x20 else table.slots.get(s, ("", ""))[0] if s is not None else c for c in text
        )
        r = rank(decoded)
        if best_rank is None or r > best_rank:
            best, best_rank = (table, order, agree, total), r
    return best


DRIVER_NAME = re.compile(r"G([0-9A-F]+)")


def driver_readings(face) -> list[tuple[int, dict[int, int]]]:
    """The readings of a font a printer driver downloaded by glyph index: glyph ID -> the glyph ID
    of the font the program was made from. Windows drivers (the MSTT31… fonts) name every glyph
    ``G`` and two hex digits of its original TrueType glyph ID; others (ڕیشەی وشە's K-Dylan-Avesta
    Type 1 fonts) write it in decimal, which a hex letter or a name of another length shows (G4,
    G100). Names of only two decimal digits fit both, hex first. Returns (base, reading) pairs;
    empty for other fonts.
    """
    names: list[tuple[int, str]] = []
    for gid in range(1, face.glyph_count):
        m = DRIVER_NAME.fullmatch(face.font.get_glyph_name(gid) or "")
        if m is None:
            return []
        names.append((gid, m.group(1)))
    if len(names) < ORDER_MIN:
        return []
    two = all(len(n) == 2 for _, n in names)
    digits = all(n.isdigit() for _, n in names)
    bases = ([16] if two else []) + ([10] if digits else [])
    return [(base, {gid: int(n, base) for gid, n in names}) for base in bases]


def driver_gids(face) -> dict[int, int] | None:
    """The first reading of ``driver_readings``, or None for a font no driver downloaded."""
    readings = driver_readings(face)
    return readings[0][1] if readings else None


# A Latin TrueType font keeps the standard Macintosh glyph order at its start: glyph 3 is the space
# and glyphs 3-97 draw U+0020-007E in order. Slots of this table are those glyph IDs.
MAC_LATIN = LegacyTable("mac-latin", 1, {gid: (chr(gid + 29), "") for gid in range(3, 98)})


def driver_cover(
    table: LegacyTable,
    order: dict[int, int],
    driver: dict[int, int],
    gid_labels: dict[int, Counter],
    fingerprint: Callable[[int], str | None],
) -> bool:
    """True when ``order`` (original glyph ID -> slot) reads ``ORDER_COVER`` of the glyphs a
    driver font (``driver_gids``) draws with an outline."""
    drawn = read = 0
    for gid, values in gid_labels.items():
        if fingerprint(gid) is None:
            continue  # blanks
        n = sum(values.values())
        drawn += n
        slot = order.get(driver.get(gid, -1))
        read += n if slot is not None and (slot in table.slots or slot in table.marks) else 0
    return bool(drawn) and read >= ORDER_COVER * drawn


def driver_text(
    table: LegacyTable,
    order: dict[int, int],
    driver: dict[int, int],
    fingerprint: Callable[[int], str | None],
    sample: list[int],
) -> str:
    """The sample of a driver font's glyph IDs read through ``order``: blanks as spaces, marks and
    glyphs the table does not know left out."""
    letters = []
    for gid in sample:
        slot = order.get(driver.get(gid, -1))
        if fingerprint(gid) is None:
            letters.append(" ")
        elif slot in table.slots:
            letters.append(table.slots[slot][0])
    return "".join(letters)


def by_driver_order(
    tables: dict[str, LegacyTable],
    driver: dict[int, int],
    gid_labels: dict[int, Counter],
    fingerprint: Callable[[int], str | None],
    sample: list[int],
    score: Callable[[str], tuple | None],
) -> tuple[LegacyTable | None, dict[int, int] | None]:
    """The family table and glyph order of a driver-downloaded legacy font (``driver_gids``).

    Such a font has no map and outlines converted to another format, so neither its values nor its
    fingerprints name a slot; its original glyph IDs still follow the family's glyph order. An
    order is a candidate when it reads ``ORDER_COVER`` of the glyphs drawn with an outline
    (``driver_cover``), which any order covering low glyph IDs does (a Latin font downloaded the
    same way too), so each candidate decodes the sample of the font's text (glyph IDs in drawing
    order, often visual order, so reversed as well) and ``score`` judges the reading: None rejects
    it, the highest wins. Returns (table, the family order: original glyph ID -> slot); ``on_driver``
    keys it by the PDF font's glyph IDs.
    """
    best: tuple = (None, None)
    best_score: tuple | None = None
    for table in tables.values():
        for order in table.orders:
            if not driver_cover(table, order, driver, gid_labels, fingerprint):
                continue
            text = driver_text(table, order, driver, fingerprint, sample)
            scores = [s for s in (score(text), score(text[::-1])) if s is not None]
            if scores and (best_score is None or max(scores) > best_score):
                best, best_score = (table, order), max(scores)
    return best


def on_driver(order: dict[int, int], driver: dict[int, int]) -> dict[int, int]:
    """A family order (original glyph ID -> slot) keyed by a driver font's own glyph IDs."""
    return {gid: order[orig] for gid, orig in driver.items() if orig in order}


def mac_latin(driver: dict[int, int], gid_labels: dict[int, Counter], fingerprint: Callable[[int], str | None]) -> bool:
    """True when ``ORDER_COVER`` of the glyphs a driver font draws with an outline have an original
    glyph ID in the ASCII part of the Macintosh order (``MAC_LATIN``): a Latin font, not a legacy
    Kurdish one (their letters sit at higher glyph IDs)."""
    drawn = read = 0
    for gid, values in gid_labels.items():
        if fingerprint(gid) is not None:
            n = sum(values.values())
            drawn += n
            read += n if driver.get(gid, -1) in MAC_LATIN.slots else 0
    return bool(drawn) and read >= ORDER_COVER * drawn


# -- marks --------------------------------------------------------------------------------------


def compose_marks(
    marks: list[tuple[Glyph, str]],
    glyphs: list[Glyph],
    ink: Callable[[Glyph], tuple[float, float, float, float] | None] | None = None,
) -> int:
    """Fold each mark glyph into the letter it sits on (ر + v below -> ڕ). Returns the marks left over.

    Legacy fonts draw a mark at the pen position of its letter (the mark does not advance), and
    glyph boxes are advance boxes, not ink. So a mark belongs to the resolved legacy glyph of the
    same font on the same baseline whose origin is nearest to the mark's origin, within a fifth of
    the font size. The mark glyph then becomes a "part" of that letter. The distance counts both
    axes: text drawn several times a fraction of a point apart (fake bold) pairs each mark with the
    letter of its own copy. Text drawn twice at the same place ties on distance; the letter nearest
    the mark in the content stream wins, and a letter another mark already composed (ێ from the
    other copy's v) is skipped when nothing in it is left to change. A mark left over whose ink
    covers a mark of the same side composed in this call (``DOUBLED_SHARE`` of each ink) is that
    mark typed twice (028 draws the v of ڕ in two glyphs at one place) and becomes a part too; so
    does one of its height and size within ``BESIDE_GAP`` beside it (the key struck again at the
    next pen: 005's دەبەست□ێت).
    A mark on the other side of a letter that takes a v on one side only, drawn over its ink, is a
    slip of the typist (``WRONG_SIDE``: پڒ, بەڵام with the v under لا in 026).

    On a ligature with more than one letter the mark could change (Ali-K's لي with the v of ێ),
    the letter under the mark's ink takes it when ``ink`` gives ink boxes: a ligature draws its
    letters right to left, so the mark's place across the glyph's ink picks the letter.
    """
    left = 0
    index = {id(g): i for i, g in enumerate(glyphs)}
    taken: set[int] = set()  # letters a mark composed in this call
    composed: list[tuple[Glyph, str, Glyph]] = []  # (mark, side, letter)
    spare: list[tuple[Glyph, str]] = []
    for m, kind in marks:
        size = max(m.size, 1.0)
        table = COMPOSE[kind]
        at = index.get(id(m), 0)
        best, best_key = None, (0.2 * size, math.inf)
        for i, b in enumerate(glyphs):
            if (
                b is m
                or b.source != "legacy"
                or not b.chars
                or b.form in ("part", "mark")
                or b.font_xref != m.font_xref
                or abs(b.origin[1] - m.origin[1]) > 0.5 * size
                or (id(b) in taken and not any(ch in table for ch in b.chars))
            ):
                continue
            key = (math.hypot(b.origin[0] - m.origin[0], b.origin[1] - m.origin[1]), abs(i - at))
            if key <= best_key:
                best, best_key = b, key
        options = [i for i, ch in enumerate(best.chars) if ch in table] if best else []
        if not options and ink is not None and best is not None and _over(m, best, ink):
            wrong = WRONG_SIDE.get(kind, {})
            if any(ch in wrong for ch in best.chars) and id(best) not in taken:
                table, options = wrong, [i for i, ch in enumerate(best.chars) if ch in wrong]
        if not options and ink is not None and (near := _taker_beside(m, table, glyphs, ink, taken)) is not None:
            best, options = near, [i for i, ch in enumerate(near.chars) if ch in table]
        i = _letter_under(m, best, options, ink) if len(options) > 1 and ink else (options[0] if options else None)
        if best is None or i is None:
            spare.append((m, kind))
            continue
        best.chars = best.chars[:i] + table[best.chars[i]] + best.chars[i + 1 :]
        taken.add(id(best))
        composed.append((m, kind, best))
        m.chars, m.source, m.confidence, m.form, m.alternatives = "", "legacy", best.confidence, "part", ()
    for m, kind in spare:
        letter = _doubled(m, kind, composed, ink) if ink is not None else None
        if letter is None:
            left += 1
            continue
        m.chars, m.source, m.confidence, m.form, m.alternatives = "", "legacy", letter.confidence, "part", ()
    return left


def _over(mark: Glyph, letter: Glyph, ink: Callable) -> bool:
    """Whether ``WRONG_SIDE_SHARE`` of the mark's ink width lies over the letter's ink."""
    m, b = ink(mark), ink(letter)
    if m is None or b is None or m[2] <= m[0]:
        return False
    return min(m[2], b[2]) - max(m[0], b[0]) >= WRONG_SIDE_SHARE * (m[2] - m[0])


def _doubled(mark: Glyph, kind: str, composed: list[tuple[Glyph, str, Glyph]], ink: Callable) -> Glyph | None:
    """The letter of a composed mark of the same side and font that ``mark``'s ink lies on, or None."""
    a = ink(mark)
    if a is None:
        return None
    area_a = (a[2] - a[0]) * (a[3] - a[1])
    beside, beside_gap = None, BESIDE_GAP * max(mark.size, 1.0)
    for other, side, letter in composed:
        if side != kind or other.font_xref != mark.font_xref or (b := ink(other)) is None:
            continue
        w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
        area_b = (b[2] - b[0]) * (b[3] - b[1])
        if w > 0 and h > 0 and w * h >= DOUBLED_SHARE * max(area_a, area_b):
            return letter
        # the same key struck again lands at the next pen: same height and size, just beside it
        if (
            h >= DOUBLED_SHARE * max(a[3] - a[1], b[3] - b[1])
            and min(area_a, area_b) >= DOUBLED_SHARE * max(area_a, area_b)
            and -w <= beside_gap
        ):
            beside, beside_gap = letter, -w
    return beside


def _taker_beside(mark: Glyph, table: dict, glyphs: list[Glyph], ink: Callable, taken: set[int]) -> Glyph | None:
    """The letter beside a mark that takes it, when the letter at the mark's pen does not.

    Some Ali-K designs draw the v at the pen of the next letter: the v of ڕ just past the end of
    ر's tail, under the ە after it (بنەڕەتی in 028), or the v of ێ at the far end of the kashidas
    that stretch ی (یەکیـــک in 021; kashidas joined to the letter's left end count as the letter, so
    a long run does not put it out of reach). The nearest letter of the same font and baseline whose ink is
    within ``TAKER_GAP`` font sizes of the mark's ink, with nothing but kashidas or blanks drawn
    wholly between them, takes it.
    """
    m = ink(mark)
    if m is None:
        return None
    size = max(mark.size, 1.0)
    same = [
        (b, box)
        for b in glyphs
        if b is not mark
        and b.source == "legacy"
        and b.form not in ("part", "mark")
        and b.font_xref == mark.font_xref
        and abs(b.origin[1] - mark.origin[1]) <= 0.5 * size
        and (box := ink(b)) is not None
    ]
    kashidas = sorted((x for o, x in same if o.chars and not o.chars.strip("ـ")), key=lambda x: -x[2])
    best, best_gap = None, TAKER_GAP * size
    for b, box in same:
        if not b.chars or not any(ch in table for ch in b.chars) or id(b) in taken:
            continue
        for x in kashidas:  # kashidas joined to the letter's left end stretch it (کیـــک)
            if x[0] < box[0] <= x[2] + CHAIN_GAP * size:
                box = (x[0], box[1], box[2], box[3])
        lo, hi = (m[2], box[0]) if box[0] >= m[2] else (box[2], m[0])
        gap = max(0.0, hi - lo)
        if gap > best_gap:
            continue
        if any(o is not b and lo <= x[0] and x[2] <= hi and o.chars.strip("ـ ") for o, x in same):
            continue  # a letter drawn between them
        best, best_gap = b, gap
    return best


def _letter_under(mark: Glyph, base: Glyph, options: list[int], ink: Callable) -> int:
    """Index (one of ``options``) of the letter of a ligature that the mark's ink is drawn over."""
    m, b = ink(mark), ink(base)
    if m is None or b is None or b[2] <= b[0]:
        return options[0]
    slot = (b[2] - (m[0] + m[2]) / 2) / (b[2] - b[0]) * len(base.chars)  # letters from the right edge
    return min(options, key=lambda i: abs(i + 0.5 - slot))


# -- derivation (derive_tables) --------------------------------------------------------------------


def _reference_votes(paths: Iterable[str | Path]) -> tuple[dict[str, Counter], int]:
    votes: dict[str, Counter] = {}
    used = 0
    for path in iter_font_files(paths):
        try:
            loaded = load_face(path.read_bytes(), path.suffix.lstrip("."))
            cmap = set(loaded.face.unicodes)
            if not all(ord(c) in cmap for c in REFERENCE_LETTERS):
                continue  # Arabic-only fonts, or fonts drawing Kurdish letters on Arabic code points
            glyphs, _ = shape_entries(loaded, 0)
        except Exception:
            continue
        used += 1
        for fp, entry in glyphs.items():
            votes.setdefault(fp, Counter())[entry.choose()] += 1
    return votes, used


def _pick(counter: Counter, prefer_kurdish: bool) -> tuple[str, str]:
    """Most voted reading; on a tie or split vote the family's preference decides."""
    if len(counter) == 1:
        return next(iter(counter))
    kurdish = [k for k in counter if any(c in KURDISH for c in k[0])]
    other = [k for k in counter if k not in kurdish]
    choice = (kurdish or other) if prefer_kurdish else (other or kurdish)
    return max(choice, key=lambda k: (counter[k], k))


def derive_tables(
    legacy: Iterable[str | Path], reference: Iterable[str | Path], version: int = 1
) -> tuple[dict[str, LegacyTable], dict[str, int]]:
    """Build the family tables from legacy font files and Unicode reference fonts.

    Returns (tables, stats) where stats counts the fonts read per family and the reference fonts used.
    """
    ref, used = _reference_votes(reference)
    slot_votes: dict[str, dict[int, Counter]] = defaultdict(lambda: defaultdict(Counter))
    fp_slots: dict[str, dict[str, set[int]]] = defaultdict(lambda: defaultdict(set))
    orders: dict[str, Counter] = defaultdict(Counter)
    stats: Counter = Counter({"reference": used})
    for path in iter_font_files(legacy):
        try:
            loaded = load_face(path.read_bytes(), path.suffix.lstrip("."))
        except Exception:
            continue
        family = family_from_name(" ".join([path.stem, path.parent.name, *face_names(loaded)]))
        if family is None or family in HAND_LABELLED:
            continue
        stats[family] += 1
        order: dict[int, int] = {}
        for cp in sorted(loaded.face.unicodes):
            slot = code_slot(cp)
            gid = loaded.font.get_nominal_glyph(cp)
            if slot is None or gid is None:
                continue
            order.setdefault(gid, slot)
            fp = outline_fingerprint(loaded.font, gid, loaded.upem)
            if fp is None:
                continue
            fp_slots[family][fp].add(slot)
            if fp in ref:
                for reading, n in ref[fp].items():
                    slot_votes[family][slot][reading] += n
        orders[family][tuple(sorted(order.items()))] += 1
    tables = {}
    for family, fps in fp_slots.items():
        prefer = PREFER_KURDISH.get(family, True)
        slots = {s: _pick(c, prefer) for s, c in slot_votes[family].items()}
        slots.update(EXTRA.get(family, {}))
        marks = dict(MARKS.get(family, {}))
        for s in marks:
            slots.pop(s, None)
        table = LegacyTable(family, version, slots, marks, name_hint=NAME_HINTS[family])
        # most common first; ties by the order itself so a rebuild gives the same table
        table.orders = [dict(o) for o, _ in sorted(orders[family].items(), key=lambda kv: (-kv[1], kv[0]))]
        for fp, ss in fps.items():
            readings = {slots.get(s, ("?", str(s)) if s not in marks else ("mark", marks[s])) for s in ss}
            if len(readings) == 1:  # one outline at slots that disagree tells nothing
                table.fingerprints[fp] = min(ss)
        tables[family] = table
    return tables, dict(stats)
