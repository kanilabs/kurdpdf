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
import re
from collections import Counter, defaultdict
from collections.abc import Iterable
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
    "ali-k": r"ali[-_ ]?k(?![a-z])|^al_k",
    "ali-a": r"ali[-_ ]?a(?![a-z])|^al_a",
    "zanest": r"zanest",
    # one byte encoding drawn by six designs; "Unikurd Nali" and other Unicode fonts are not it
    "halabja": r"(?:^|\+)(?:halabja|mewlewi|kerkuk|diyarbekir|nesrin|nali)regular",
}
HAND_LABELLED = {"halabja"}  # tables read from glyph renders, not derived from reference fonts
# Family facts the reference fonts cannot give, checked against renders of the glyphs.
MARKS = {"ali-k": {0xF8: "below", 0xF2: "above", 0xE4: "above"}}  # 0xE4: the low v over ی teeth
# Readings that override the votes. Brackets are the drawn shapes (the ordering step mirrors them);
# Ali-K de/df are lam with a v above, which some reference fonts draw at another letter.
EXTRA = {"ali-k": {0x28: ("(", ""), 0x29: (")", ""), 0xDE: ("ڵ", "isol"), 0xDF: ("ڵ", "fina")}}
PREFER_KURDISH = {"ali-k": True, "ali-a": False, "zanest": True}  # Ali-A is the Arabic layout
COMPOSE = {
    "below": {"ر": "ڕ"},
    "above": {"ل": "ڵ", "و": "ۆ", "ی": "ێ", "ي": "ێ"},
}


@dataclass(slots=True)
class LegacyTable:
    family: str
    version: int
    slots: dict[int, tuple[str, str]] = field(default_factory=dict)  # slot -> (chars, form)
    marks: dict[int, str] = field(default_factory=dict)  # slot -> "above" | "below"
    fingerprints: dict[str, int] = field(default_factory=dict)  # outline fingerprint -> slot
    name_hint: str = ""

    def slot_for(self, g: Glyph) -> int | None:
        """The glyph's slot: from its outline when the table knows it, else from its ToUnicode value."""
        if g.fingerprint and g.fingerprint in self.fingerprints:
            return self.fingerprints[g.fingerprint]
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


# -- marks --------------------------------------------------------------------------------------


def compose_marks(marks: list[tuple[Glyph, str]], glyphs: list[Glyph]) -> int:
    """Fold each mark glyph into the letter it sits on (ر + v below -> ڕ). Returns the marks left over.

    Legacy fonts draw a mark at the pen position of its letter (the mark does not advance), and
    glyph boxes are advance boxes, not ink. So a mark belongs to the resolved legacy glyph of the
    same font on the same baseline whose origin is nearest to the mark's origin, within a fifth of
    the font size. The mark glyph then becomes a "part" of that letter.
    """
    left = 0
    for m, kind in marks:
        size = max(m.size, 1.0)
        best, best_d = None, 0.2 * size
        for b in glyphs:
            if (
                b is m
                or b.source != "legacy"
                or not b.chars
                or b.form in ("part", "mark")
                or b.font_xref != m.font_xref
                or abs(b.origin[1] - m.origin[1]) > 0.5 * size
            ):
                continue
            d = abs(b.origin[0] - m.origin[0])
            if d <= best_d:
                best, best_d = b, d
        table = COMPOSE[kind]
        i = next((i for i, ch in enumerate(best.chars) if ch in table), None) if best else None
        if best is None or i is None:
            left += 1
            continue
        best.chars = best.chars[:i] + table[best.chars[i]] + best.chars[i + 1 :]
        m.chars, m.source, m.confidence, m.form, m.alternatives = "", "legacy", best.confidence, "part", ()
    return left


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
        for cp in loaded.face.unicodes:
            slot = code_slot(cp)
            gid = loaded.font.get_nominal_glyph(cp)
            if slot is None or gid is None:
                continue
            fp = outline_fingerprint(loaded.font, gid, loaded.upem)
            if fp is None:
                continue
            fp_slots[family][fp].add(slot)
            if fp in ref:
                for reading, n in ref[fp].items():
                    slot_votes[family][slot][reading] += n
    tables = {}
    for family, fps in fp_slots.items():
        prefer = PREFER_KURDISH.get(family, True)
        slots = {s: _pick(c, prefer) for s, c in slot_votes[family].items()}
        slots.update(EXTRA.get(family, {}))
        marks = dict(MARKS.get(family, {}))
        for s in marks:
            slots.pop(s, None)
        table = LegacyTable(family, version, slots, marks, name_hint=NAME_HINTS[family])
        for fp, ss in fps.items():
            readings = {slots.get(s, ("?", str(s)) if s not in marks else ("mark", marks[s])) for s in ss}
            if len(readings) == 1:  # one outline at slots that disagree tells nothing
                table.fingerprints[fp] = min(ss)
        tables[family] = table
    return tables, dict(stats)
