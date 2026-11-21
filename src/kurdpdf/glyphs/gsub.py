"""Check a ToUnicode map against the font's own joining forms (PRD FR-30, bad-map detection).

Producers such as Word embed an Arabic font twice: a CIDFont subset without cmap or GSUB that
keeps the original glyph numbering, and a TrueType sibling that still has GSUB. Shaping a letter
with the sibling's GSUB, through a one-entry cmap pointing at a glyph id, yields that glyph's
initial, medial and final forms. All forms of one letter must carry the same ToUnicode value; when
most of them do not, the map is wrong (Word assigns code points in glyph order) and the font is
treated as class C2.
"""

from __future__ import annotations

import struct
from collections import Counter
from dataclasses import dataclass, field

import uharfbuzz as hb

from .charset import is_arabic_letter
from .faces import LoadedFace
from .fingerprint import outline_fingerprint

PROBE = 0x0628  # BEH: dual-joining, so GSUB applies init, medi and fina to it
FORM_TEXT = {"init": "ب‍", "medi": "‍ب‍", "fina": "‍ب"}
MIN_BAD = 3  # letter groups that must disagree before the whole map is distrusted
BAD_SHARE = 0.15
ALIGN_SAMPLE = 200
ALIGN_SHARE = 0.9
MAX_PROBE = 6000  # glyphs; larger fonts are not probed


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
    count as aligned when the glyph counts are equal and no shared outline disagrees.
    """
    if face.kind == "sfnt" and "GSUB" in face.tables:
        return face
    for sib in siblings:
        if sib is face or sib.kind != "sfnt" or "GSUB" not in sib.tables or sib.glyph_count != face.glyph_count:
            continue
        step = max(1, face.glyph_count // ALIGN_SAMPLE)
        shared = conflicts = 0
        for g in range(1, face.glyph_count, step):
            a = outline_fingerprint(face.font, g, face.upem)
            b = outline_fingerprint(sib.font, g, sib.upem)
            if a and b:
                shared += 1
                conflicts += a != b
        if conflicts <= (1 - ALIGN_SHARE) * shared:
            return sib
    return None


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
SAME_LETTER = {c: k for k, group in enumerate(("هەھہ", "یيىې", "کك")) for c in group}


@dataclass(slots=True)
class MapCheck:
    checked: int = 0
    bad_groups: int = 0
    good: set[int] = field(default_factory=set)  # glyph ids whose forms agree on one letter
    bad: set[int] = field(default_factory=set)  # glyph ids in groups that disagree

    @property
    def wrong(self) -> bool:
        return self.bad_groups >= MIN_BAD and self.bad_groups >= BAD_SHARE * self.checked

    @property
    def evidence(self) -> str:
        return (f"ToUnicode disagrees with the font's own joining forms in {self.bad_groups} of "
                f"{self.checked} letters")


def check_map(groups: dict[int, dict[str, int]], labels: dict[int, Counter]) -> MapCheck:
    """Compare the ToUnicode letters of each nominal glyph and its GSUB forms."""
    result = MapCheck()
    for nominal, forms in groups.items():
        seen: dict[int, str] = {}
        for gid in {nominal, *forms.values()}:
            counter = labels.get(gid)
            if counter:
                value = counter.most_common(1)[0][0]
                if value and is_arabic_letter(value[0]):
                    seen[gid] = value[0]
        if len(seen) < 2:
            continue
        result.checked += 1
        if len({SAME_LETTER.get(v, v) for v in seen.values()}) > 1:
            result.bad_groups += 1
            result.bad.update(seen)
        else:
            result.good.update(seen)
    result.good -= result.bad
    return result


def check_font(face: LoadedFace, siblings: list[LoadedFace], labels: dict[int, Counter]) -> MapCheck | None:
    """Joining-form check of a font's ToUnicode values; None when no GSUB describes the font."""
    provider = gsub_provider(face, siblings)
    if provider is None or provider.glyph_count > MAX_PROBE:
        return None
    groups = form_groups(provider, set(range(1, provider.glyph_count)))  # nominals may be unused
    return check_map(groups, labels)
