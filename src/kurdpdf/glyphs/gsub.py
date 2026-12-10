"""Check a ToUnicode map against the font's own joining forms (PRD FR-30, bad-map detection).

Producers such as Word embed an Arabic font twice: a CIDFont subset without cmap or GSUB that
keeps the original glyph numbering, and a TrueType sibling that still has GSUB. Shaping a letter
with the sibling's GSUB, through a one-entry cmap pointing at a glyph id, yields that glyph's
initial, medial and final forms. All forms of one letter must carry the same ToUnicode value; when
most of them do not, the map is wrong (Word assigns code points in glyph order) and the font is
treated as class C2.

The letters of such a map are not lost: the forms of one group draw one letter, and GSUB says
whether that letter joins on both sides. ``MapCheck.variables`` describes each group that failed
(and each glyph with an unchecked letter) so the word list can choose one letter for it across the
document (``text/ambiguity.py:choose_letters``).
"""

from __future__ import annotations

import struct
import unicodedata
from collections import Counter
from dataclasses import dataclass, field

import uharfbuzz as hb

from .charset import SORANI_LETTERS, is_arabic_letter, joining
from .faces import LoadedFace
from .fingerprint import outline_fingerprint

PROBE = 0x0628  # BEH: dual-joining, so GSUB applies init, medi and fina to it
FORM_TEXT = {"init": "ب‍", "medi": "‍ب‍", "fina": "‍ب"}
MIN_BAD = 3  # letter groups that must disagree before the whole map is distrusted
BAD_SHARE = 0.15
ALIGN_SAMPLE = 200
ALIGN_SHARE = 0.9
ALIGN_MIN = 3  # outlines both fonts must draw at the same ids before the ids count as aligned
MAX_PROBE = 6000  # glyphs; larger fonts are not probed
SPAN = 12  # glyph ids: alternate forms between a group's first and last id belong to it
CANDIDATES = SORANI_LETTERS + "آأؤإةثذصضطظكيى"  # letters a failed group may stand for


def _cmap(gid: int) -> bytes:
    """A cmap table with one format 4 subtable mapping PROBE to ``gid``."""
    segs = [(PROBE, PROBE, (gid - PROBE) & 0xFFFF), (0xFFFF, 0xFFFF, 1)]
    n = len(segs)
    body = b"".join(struct.pack(">H", s[1]) for s in segs) + b"\0\0"
    body += b"".join(struct.pack(">H", s[0]) for s in segs)
    body += b"".join(struct.pack(">H", s[2]) for s in segs) + b"\0\0" * n
    sub = struct.pack(">HHHHHHH", 4, 14 + len(body), 0, 2 * n, 0, 0, 0) + body
    return struct.pack(">HHHHI", 0, 1, 3, 1, 12) + sub


def gsub_provider(face: LoadedFace, siblings: list[LoadedFace]) -> LoadedFace | None:
    """The face whose GSUB describes ``face``'s glyph ids: itself, or a sibling with aligned ids.

    ``siblings`` are fonts of the same family in the same document (the name is only the hint that
    makes them candidates). Both are usually subsets, so few glyphs have an outline in both; the ids
    count as aligned when the glyph counts are equal, at least ``ALIGN_MIN`` outlines are drawn by
    both at the same ids and nearly all of them agree. Glyph ids alone, without outlines in common,
    say nothing: two subsets of one name can put other glyphs at the same ids.
    """
    if face.kind == "sfnt" and "GSUB" in face.tables:
        return face
    for sib in siblings:
        if sib is face or sib.kind != "sfnt" or "GSUB" not in sib.tables or sib.glyph_count != face.glyph_count:
            continue
        shared, conflicts = _shared_outlines(face, sib, max(1, face.glyph_count // ALIGN_SAMPLE))
        if shared < ALIGN_MIN:  # the sample missed them: subsets ink few glyphs, compare every id
            shared, conflicts = _shared_outlines(face, sib, 1)
        if shared >= ALIGN_MIN and conflicts <= (1 - ALIGN_SHARE) * shared:
            return sib
    return None


def _shared_outlines(face: LoadedFace, sib: LoadedFace, step: int) -> tuple[int, int]:
    """(ids both fonts draw an outline at, ids where those outlines differ), every ``step`` ids."""
    shared = conflicts = 0
    for g in range(1, face.glyph_count, step):
        a = outline_fingerprint(face.font, g, face.upem)
        if not a:
            continue
        b = outline_fingerprint(sib.font, g, sib.upem)
        if b:
            shared += 1
            conflicts += a != b
    return shared, conflicts


def form_groups(provider: LoadedFace, gids: set[int]) -> dict[int, dict[str, int]]:
    """Nominal glyph id -> {form: glyph id} for every id in ``gids`` that GSUB gives other forms."""
    tables = {t: provider.face.reference_table(t).data for t in provider.tables if t != "cmap"}
    groups: dict[int, dict[str, int]] = {}
    for gid in sorted(g for g in gids if 0 < g < provider.glyph_count):
        tables["cmap"] = _cmap(gid)
        face = hb.Face.create_for_tables(lambda _f, tag, tb=tables: tb.get(tag), tables)
        face.upem = provider.upem
        face.glyph_count = provider.glyph_count
        font = hb.Font(face)
        forms: dict[str, int] = {}
        for name, text in FORM_TEXT.items():
            buf = hb.Buffer()
            buf.add_str(text)
            buf.direction, buf.script, buf.language = "rtl", "Arab", "ckb"
            hb.shape(font, buf)
            out = [i.codepoint for i in buf.glyph_infos if i.codepoint]  # ZWJ has no glyph here
            if len(out) == 1 and out[0] not in (0, gid):
                forms[name] = out[0]
        if forms:
            groups[gid] = forms
    return groups


# letters that one glyph legitimately stands for in Kurdish and Arabic documents
SAME_LETTER = {c: k for k, group in enumerate(("هەھہ", "یيىې", "کك", "اأإآٱ")) for c in group}


@dataclass(slots=True)
class Variable:
    """Glyph ids whose letter the document's words decide: a failed joining group, or one glyph."""

    forms: dict[int, str]  # glyph id -> joining form ("" for alternates and lone glyphs)
    candidates: tuple[str, ...]  # letters it may stand for, the ToUnicode majority first
    group: bool  # True: one letter for every form; False: keep or drop the ToUnicode value


@dataclass(slots=True)
class MapCheck:
    checked: int = 0
    bad_groups: int = 0
    good: set[int] = field(default_factory=set)  # glyph ids whose forms agree on one letter
    bad: set[int] = field(default_factory=set)  # glyph ids in groups that disagree or are left to the word list
    variables: list[Variable] = field(default_factory=list)

    @property
    def wrong(self) -> bool:
        return self.bad_groups >= MIN_BAD and self.bad_groups >= BAD_SHARE * self.checked

    @property
    def evidence(self) -> str:
        return f"ToUnicode disagrees with the font's own joining forms in {self.bad_groups} of {self.checked} letters"


def _base(value: str) -> str:
    """A presentation form (U+FB50–FDFF, U+FE70–FEFF) as its base letters: a map may give one
    form of a letter its presentation code point and the others the letter itself."""
    if value and ("\ufb50" <= value[0] <= "\ufdff" or "\ufe70" <= value[0] <= "\ufeff"):
        return unicodedata.normalize("NFKC", value[0]) + value[1:]
    return value


def _letter(labels: dict[int, Counter], gid: int) -> str | None:
    counter = labels.get(gid)
    if counter:
        value = _base(counter.most_common(1)[0][0])
        if value and is_arabic_letter(value[0]):
            return value
    return None


def _arabic(labels: dict[int, Counter], gid: int) -> bool:
    """True when the glyph's ToUnicode value is an Arabic letter or mark (a letter form drawn as a
    mark is a wrong map, not a mark)."""
    counter = labels.get(gid)
    if not counter:
        return False
    value = counter.most_common(1)[0][0]
    return bool(value) and (is_arabic_letter(value[0]) or "\u064b" <= value[0] <= "\u0670")


def check_map(groups: dict[int, dict[str, int]], labels: dict[int, Counter]) -> MapCheck:
    """Compare the ToUnicode letters of each nominal glyph and its GSUB forms."""
    result = MapCheck()
    failed: list[tuple[int, dict[int, str]]] = []
    letters: dict[int, str] = {}  # nominal of a group that passed -> its letter
    for nominal, forms in groups.items():
        seen: dict[int, str] = {}
        for gid in {nominal, *forms.values()}:
            value = _letter(labels, gid)
            if value:
                seen[gid] = value[0]
        if len(seen) < 2:
            if any(_arabic(labels, g) for g in (nominal, *forms.values())):  # too few letters to check
                failed.append((nominal, {nominal: "isol", **{g: f for f, g in forms.items()}}))
            continue
        result.checked += 1
        if len({SAME_LETTER.get(v, v) for v in seen.values()}) > 1:
            result.bad_groups += 1
            result.bad.update(seen)
            failed.append((nominal, {nominal: "isol", **{g: f for f, g in forms.items()}}))
        else:
            result.good.update(seen)
            letters[nominal] = Counter(seen.values()).most_common(1)[0][0]
    result.good -= result.bad
    _add_variables(result, groups, labels, failed, letters)
    return result


def _span(nominal: int, forms: dict[str, int], taken: set[int]) -> range | None:
    """Glyph ids from a group's first to its last id, when they are close and hold no other group."""
    ids = [nominal, *forms.values()]
    lo, hi = min(ids), max(ids)
    if hi - lo > SPAN or any(g in taken for g in range(lo, hi + 1) if g not in ids):
        return None
    return range(lo, hi + 1)


def _add_variables(result, groups, labels, failed, letters) -> None:
    taken = {g for nominal, forms in groups.items() for g in (nominal, *forms.values())}
    held = set(letters.values())
    placed: set[int] = set()
    for nominal, forms in failed:
        span = _span(nominal, groups[nominal], taken)
        members = dict(forms)
        for gid in span or ():
            if gid not in members and gid not in result.good and _arabic(labels, gid):
                members[gid] = ""  # an alternate form between the group's ids
        dual = any(f in ("init", "medi") for f in members.values())
        seen = Counter()
        for gid in members:
            if value := _letter(labels, gid):
                seen[value[0]] += sum(labels[gid].values())
        first = [c for c, _ in seen.most_common() if c in CANDIDATES]
        fits = [c for c in CANDIDATES if (joining(c) == "D") == dual and c not in held]
        candidates = tuple(dict.fromkeys(first + fits))
        if candidates:
            result.variables.append(Variable(members, candidates, True))
            placed.update(members)
            result.bad.update(members)  # their ToUnicode values are never kept
    for nominal, letter in letters.items():  # alternates of a group that passed, when they agree
        for gid in _span(nominal, groups[nominal], taken) or ():
            value = _letter(labels, gid)
            if (
                value
                and gid not in result.bad
                and SAME_LETTER.get(value[0], value[0]) == SAME_LETTER.get(letter, letter)
            ):
                result.good.add(gid)
    for gid in sorted(labels):
        value = _letter(labels, gid)
        if value and gid not in result.good and gid not in result.bad and gid not in placed:
            result.variables.append(Variable({gid: ""}, (value,), False))


def check_font(face: LoadedFace, siblings: list[LoadedFace], labels: dict[int, Counter]) -> MapCheck | None:
    """Joining-form check of a font's ToUnicode values; None when no GSUB describes the font."""
    provider = gsub_provider(face, siblings)
    if provider is None or provider.glyph_count > MAX_PROBE:
        return None
    groups = form_groups(provider, set(range(1, provider.glyph_count)))  # nominals may be unused
    return check_map(groups, labels)
