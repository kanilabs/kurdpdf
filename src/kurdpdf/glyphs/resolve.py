"""Decide each glyph's characters from the first source that passes its check (PRD FR-23 to FR-40).

Order: ToUnicode (only for fonts whose map is trusted, and only when it agrees with the atlas or
the document-local labels), atlas exact match, document-local labels, embedded self-shaping,
glyph names. Legacy fonts (C4) with a family table are read slot by slot first (FR-37). Glyphs no
source resolves stay unresolved; they are never guessed (FR-40).
"""

from __future__ import annotations

import unicodedata
from collections import Counter
from dataclasses import dataclass, field

from ..model import FontClass, Glyph
from .atlas import Atlas, Entry, self_shape_map
from .charset import MIRROR, is_arabic_letter, is_presentation_form
from .dots import Metrics, compose_dots, compose_unread_marks, ink_box, place_marks
from .dotted import dotted_letter
from .faces import LoadedFace
from .fingerprint import outline_fingerprint
from .gsub import MapCheck
from .legacy import LegacyTable, compose_marks
from .names import from_glyph_name, from_presentation
from .symbols import symbol_for

TRUSTED_MAP = {FontClass.C1, FontClass.C3, FontClass.LATIN}  # ToUnicode may be used (FR-30)
NO_SELF_MAP = {FontClass.C4, FontClass.C5}  # their cmap maps Latin codes to Kurdish glyphs
LABEL_MAJORITY = 0.75
LABEL_MIN_COUNT = 2
REPLACE_MIN_COUNT = 5  # occurrences a label needs before it may overrule a C3 ToUnicode value
LABEL_SHARE = 0.1  # share of an outline's occurrences a label needs to overrule a word-list choice

# Sources whose characters describe what the glyph looks like. In right-to-left runs a mirrored
# glyph (a ")" drawn for a logical "(") must be mirrored back; ToUnicode values are logical already.
VISUAL_SOURCES = {"atlas", "self", "name", "legacy"}
YEHS = str.maketrans("\u0649\u06cc", "\u064a\u064a")  # alef maksura, Farsi yeh -> Arabic yeh


def clean_unicode(value: str) -> str:
    """ToUnicode value usable as text: no U+FFFD, private use, controls or unassigned code points."""
    if not value:
        return ""
    for ch in value:
        cat = unicodedata.category(ch)
        if ch == "�" or cat in ("Co", "Cn", "Cs") or (cat == "Cc" and ch not in "\t\n"):
            return ""
    return value


def normalize_value(value: str) -> tuple[str, str]:
    """ToUnicode value with presentation forms mapped to base letters, plus the form they named."""
    if is_presentation_form(value):
        return from_presentation(value)
    return value, ""


def draws_nothing(face: LoadedFace | None, gid: int) -> bool:
    """True when the loaded program has the glyph and HarfBuzz finds no ink in it (a space glyph).

    A face that cannot draw the glyph gives no extents, so it is not taken for a blank.
    """
    if face is None or gid < 0:
        return False
    try:
        ext = face.font.get_glyph_extents(gid)
    except OverflowError, ValueError:
        return False
    return ext is not None and ext.width == 0 and ext.height == 0


def mark_for_letter(ctx: FontContext, gid: int, value: str) -> tuple[str, str] | None:
    """The mark the font itself draws with ``gid`` when a map gives that glyph a spacing letter.

    KFGQPC KSA writes its fatha and shadda+fatha glyphs with ToUnicode values ا and ه; the font's
    own cmap reaches them from the marks, and they have no advance. Only such a glyph changes: a
    glyph with an advance, or one the font's cmap gives no mark, keeps its map value.
    """
    if not value or not is_arabic_letter(value[0]) or unicodedata.category(value[0]) == "Mn":
        return None
    hit = ctx.self_map().get(gid)
    if not hit or hit[1] != "mark" or ctx.face is None:
        return None
    try:
        advance = ctx.face.font.get_glyph_h_advance(gid)
    except OverflowError, ValueError:
        return None
    return hit if advance == 0 else None


@dataclass(slots=True)
class FontContext:
    xref: int
    font_class: FontClass
    face: LoadedFace | None
    groups: dict[int, int] | None = None  # glyph id -> nominal glyph id from GSUB, when known
    map_check: MapCheck | None = None  # joining-form check that demoted the font to C2
    map_readable: bool = False  # C2 only for U+FFFD/private-use values: its other values may be read
    legacy: LegacyTable | None = None  # family table of a legacy font (FR-37)
    choices: dict[int, tuple[str, str]] | None = None  # glyph id -> (letter, form) the word list chose
    dots: dict[str, str] | None = None  # dot font: outline fingerprint of an unmapped body -> its dotless letter
    unread_marks: bool = False  # U+FFFD font the atlas reads: unread marks fold into letters by ink
    mark_pairs: dict[int, str] | None = None  # glyph id -> shadda + vowel read from its contours
    map_letters: dict[int, tuple[str, str]] | None = None  # glyph id -> letter its map gives and the check passed
    _self_map: dict[int, tuple[str, str]] | None = None
    _dotted: dict[int, tuple[str, str] | None] = field(default_factory=dict)  # glyph id -> dotted sibling

    def self_map(self) -> dict[int, tuple[str, str]]:
        if self._self_map is None:
            ok = self.face is not None and self.font_class not in NO_SELF_MAP
            self._self_map = self_shape_map(self.face) if ok else {}
        return self._self_map

    def glyph_name(self, gid: int) -> str | None:
        if self.face is None or gid < 0 or self.font_class in NO_SELF_MAP:
            return None
        try:
            return self.face.font.get_glyph_name(gid)
        except OverflowError, ValueError:
            return None


@dataclass(slots=True)
class Label:
    entry: Entry
    count: int  # occurrences behind the label
    drawn: int = 0  # occurrences of the outline with any ToUnicode value, in every font


def document_labels(counts: dict[tuple[int, str], Counter], classes: dict[int, FontClass]) -> dict[str, Label]:
    """Fingerprint -> characters seen with trusted ToUnicode values in this document (FR-32)."""
    merged: dict[str, Counter] = {}
    drawn: Counter = Counter()
    for (xref, fp), counter in counts.items():
        drawn[fp] += sum(counter.values())
        if classes.get(xref) not in TRUSTED_MAP:
            continue
        for value, n in counter.items():
            chars, _ = normalize_value(clean_unicode(value))
            if chars and not chars.isspace():
                merged.setdefault(fp, Counter())[chars] += n
    labels: dict[str, Label] = {}
    for fp, counter in merged.items():
        total = sum(counter.values())
        if total < LABEL_MIN_COUNT:
            continue
        entry = Entry()
        top, top_n = counter.most_common(1)[0]
        if top_n / total >= LABEL_MAJORITY:
            entry.chars[top] = {"label"}
        else:  # split labels: an ambiguity class (FR-34)
            for chars, n in counter.items():
                if n / total >= 1 - LABEL_MAJORITY:
                    entry.chars[chars] = {"label"}
        labels[fp] = Label(entry, total, drawn[fp])
    return labels


def _outvoted(label: Label, ctx: FontContext | None, gid: int) -> bool:
    """A word-list choice for the glyph that the label contradicts with under ``LABEL_SHARE`` of
    the outline's occurrences behind it: a few trusted values (004's ە drawn about 2000 times under
    private code points, 12 times mapped to ه) do not overrule what the document's words chose."""
    if ctx is None or not ctx.choices or gid not in ctx.choices:
        return False
    return ctx.choices[gid][0] not in label.entry.chars and label.count < LABEL_SHARE * label.drawn


@dataclass(slots=True)
class PageStats:
    sources: Counter = field(default_factory=Counter)
    replaced: int = 0  # trusted ToUnicode values overruled by atlas or labels
    ambiguous: int = 0  # ambiguity classes decided by the Sorani default
    unresolved: int = 0
    partial: int = 0  # ToUnicode values kept from a map that failed the joining-form check
    countable: int = 0  # visible glyphs that have an outline or a code


class Resolver:
    def __init__(
        self,
        atlas: Atlas,
        labels: dict[str, Label],
        fonts: dict[int, FontContext],
        reviewed: dict[str, str] | None = None,
    ) -> None:
        self.atlas = atlas
        self.labels = labels
        self.fonts = fonts
        self.reviewed = reviewed or {}  # fingerprint -> characters a person gave (kurdpdf review)
        self._marks: list[tuple[Glyph, str]] = []  # legacy mark glyphs of the page, composed after
        self._extents: Metrics = {}

    def resolve_page(self, glyphs: list[Glyph]) -> PageStats:
        stats = PageStats()
        self._marks = []
        for g in glyphs:
            if not g.invisible:
                self._resolve(g, stats)
        self._sequences(glyphs, stats)
        faces = {x: ctx.face for x, ctx in self.fonts.items()}
        if self._marks:
            compose_marks(self._marks, glyphs, lambda g: ink_box(g, faces, self._extents))
            self._marks = []
        compose_dots(glyphs, self.fonts, self._extents)
        compose_unread_marks(glyphs, self.fonts, self._extents)
        place_marks(glyphs, faces, self._extents)
        for g in glyphs:
            if g.invisible or g.source == "blank":
                continue
            stats.countable += 1
            if g.source is None:
                stats.unresolved += 1
            else:
                stats.sources[g.source] += 1
        return stats

    def _resolve(self, g: Glyph, stats: PageStats) -> None:
        ctx = self.fonts.get(g.font_xref) if g.font_xref is not None else None
        cls = ctx.font_class if ctx else FontClass.C6
        value, value_form = normalize_value(clean_unicode(g.unicode))
        trusted = cls in TRUSTED_MAP
        if g.gid == 0 and value.isspace():  # .notdef written for a space the font lacks
            self._set(g, value, "blank", 1.0, "")
            return
        if g.fingerprint is None:  # no outline: spaces and other blanks
            if value.isspace() or value in ("‌", "‍", "‏", "‎"):
                self._set(g, value, "blank", 1.0, "")
            elif ctx is not None and ctx.legacy is not None:
                self._set(g, "", "blank", 1.0, "")  # filler glyphs (Ali-K "@"): spaced by position
            elif value and trusted:
                self._set(g, value, "tounicode", 0.8, value_form)
            elif not value or (ctx is not None and draws_nothing(ctx.face, g.gid)):
                # an empty glyph (a space) is no letter, whatever a broken map says it is
                self._set(g, "", "blank", 1.0, "")
            return
        entry = self.atlas.lookup(g.fingerprint)
        label = self.labels.get(g.fingerprint)
        if ctx is not None and ctx.legacy is not None and self._legacy(g, ctx.legacy):
            return

        # FR-30: ToUnicode, checked against the atlas and the document-local labels.
        if value and trusted:
            if (sign := symbol_for(g.fingerprint)) and sign != value:
                # a hand-labelled outline names what is drawn: the Quran basmala font maps its ornate
                # verse brackets to shadda+vowel ligatures (U+FC60, U+FC61)
                self._set(g, sign, "symbol", 0.9, "")
                return
            if entry is not None:
                if value in entry.chars:
                    # a bracket whose value names the glyph drawn (one glyph id for both directions)
                    # describes the drawing, so the ordering step must mirror it in right-to-left runs
                    source = "atlas" if value in MIRROR and MIRROR[value] not in entry.chars else "tounicode"
                    self._set(g, value, source, 1.0, value_form or entry.choose(value)[1])
                    return
                if not _compatible(value, entry):
                    stats.replaced += 1
                    self._from_entry(g, entry, "atlas", 0.95, "", stats)
                    return
                self._set(g, value, "tounicode", 0.9, value_form)
                return
            if ctx is not None and (hit := mark_for_letter(ctx, g.gid, value)):
                stats.replaced += 1
                self._set(g, hit[0], "self", 0.8, hit[1])
                return
            # labels come from the document's own ToUnicode values, so they only overrule a minority
            # value when they are clear, and never inside a C1 font (its map is the label source)
            if (
                label is not None
                and value not in label.entry.chars
                and not label.entry.ambiguous
                and label.count >= REPLACE_MIN_COUNT
                and cls != FontClass.C1
            ):
                stats.replaced += 1
                self._from_entry(g, label.entry, "labels", 0.85, "", stats)
                return
            agree = label is not None and value in label.entry.chars
            self._set(g, value, "tounicode", 0.9 if agree else 0.8, value_form)
            return
        if value and cls == FontClass.C6 and (is_arabic_letter(value[0]) or value.isprintable()):
            self._set(g, value, "tounicode", 0.5, value_form)  # no program to check against
            return

        # A map that failed the joining-form check is still right for the letters that passed it.
        if value and ctx is not None and ctx.map_check is not None:
            if g.gid in ctx.map_check.good:
                stats.partial += 1
                self._set(g, value, "tounicode", 0.85, value_form)
                return
            if g.gid not in ctx.map_check.bad and not any(is_arabic_letter(c) for c in value):
                stats.partial += 1
                self._set(g, value, "tounicode", 0.7, value_form)
                return

        # FR-31 to FR-36 for fonts whose map is not trusted.
        if sign := symbol_for(g.fingerprint):  # a symbol font's bullet or box: no letter, whatever its code
            self._set(g, sign, "symbol", 0.9, "")
            return
        hint = value if trusted else ""
        if entry is not None:
            if entry.ambiguous and value in entry.chars and not any(is_arabic_letter(c) for c in value):
                # one outline drawn for several non-letters (a font whose . and ' share a glyph): an
                # untrusted map that names one of them settles it; its letters are not used this way
                hint = value
            self._from_entry(g, entry, "atlas", 0.95, hint, stats)
            return
        if label is not None and not _outvoted(label, ctx, g.gid):
            self._from_entry(g, label.entry, "labels", 0.85, hint, stats)
            return
        if ctx is not None:
            gid = ctx.groups.get(g.gid, g.gid) if ctx.groups else g.gid
            hit = ctx.self_map().get(g.gid)
            if hit:
                self._set(g, hit[0], "self", 0.8, hit[1])
                return
            chars, form = from_glyph_name(ctx.glyph_name(g.gid))
            if not chars and gid != g.gid:
                chars, _ = from_glyph_name(ctx.glyph_name(gid))
            if chars and clean_unicode(chars):
                self._set(g, chars, "name", 0.7, form)
                return
        if value.strip() and ctx is not None and ctx.map_readable:  # an unknown outline the map names
            self._set(g, value, "tounicode", 0.6, value_form)
            return
        if ctx is not None and ctx.mark_pairs and g.gid in ctx.mark_pairs:  # the font's own shadda and vowel
            self._set(g, ctx.mark_pairs[g.gid], "self", 0.8, "mark")
            return
        if ctx is not None and (hit := self._dotted(ctx, g.gid)):  # a read letter of the font plus dots
            self._set(g, hit[0], "self", 0.8, hit[1])
            return
        if chars := self.reviewed.get(g.fingerprint):  # a person's reading, before the word list's guess
            self._set(g, chars, "review", 0.9, "mark" if all(unicodedata.combining(c) for c in chars) else "")
            return
        if ctx is not None and ctx.choices and g.gid in ctx.choices:  # after the font's own cmap and names
            chars, form = ctx.choices[g.gid]
            self._set(g, chars, "wordlist", 0.75, form)
            return
        self._set(g, "", None, 0.0, "")

    def _dotted(self, ctx: FontContext, gid: int) -> tuple[str, str] | None:
        """(letter, form) of an unread glyph drawn as another glyph of its font plus dots."""
        if ctx.face is None or ctx.font_class not in (FontClass.C1, FontClass.C2, FontClass.C3):
            return None
        if gid not in ctx._dotted:
            loaded = ctx.face

            def reading(b: int) -> tuple[str, str] | None:
                entry = self.atlas.lookup(outline_fingerprint(loaded.font, b, loaded.upem))
                if entry is not None:
                    return None if entry.ambiguous else entry.choose()
                # the font's own shaping, a map letter the joining-form check passed, the word list's letter
                return ctx.self_map().get(b) or (ctx.map_letters or {}).get(b) or (ctx.choices or {}).get(b)

            ctx._dotted[gid] = dotted_letter(loaded, gid, reading)
        return ctx._dotted[gid]

    def _legacy(self, g: Glyph, table: LegacyTable) -> bool:
        """FR-37: the glyph's slot in its family table. False when the table does not know it."""
        slot = table.slot_for(g)
        if slot is None:
            return False
        if slot in table.marks:  # composed with the letter under it once the page is resolved
            self._set(g, "", None, 0.0, "mark")
            self._marks.append((g, table.marks[slot]))
            return True
        hit = table.slots.get(slot)
        if hit is None:
            return False
        value = clean_unicode(g.unicode)
        if hit[0] in MIRROR and value == MIRROR[hit[0]]:
            # an Arabic map of a legacy font gives the logical bracket where the table names the
            # shape drawn (005's Ali_K_Traditional): the map's value needs no mirroring
            self._set(g, value, "tounicode", 0.9, "")
            return True
        self._set(g, hit[0], "legacy", 0.9, hit[1])
        return True

    def _sequences(self, glyphs: list[Glyph], stats: PageStats) -> None:
        """FR-24: base glyphs drawn with separate dot or mark glyphs, longest sequence first."""
        longest = self.atlas.max_sequence
        if longest < 2:
            return
        i, n = 0, len(glyphs)
        while i < n:
            if glyphs[i].source is not None or glyphs[i].fingerprint is None:
                i += 1
                continue
            for size in range(min(longest, n - i), 1, -1):
                window = glyphs[i : i + size]
                if any(w.fingerprint is None or w.font_xref != glyphs[i].font_xref for w in window):
                    continue
                entry = self.atlas.lookup_sequence(tuple(w.fingerprint for w in window))
                if entry is None:
                    continue
                self._from_entry(window[0], entry, "atlas", 0.9, "", stats)
                for w in window[1:]:
                    self._set(w, "", "atlas", 0.9, "part")
                i += size
                break
            else:
                i += 1

    def _from_entry(self, g: Glyph, entry: Entry, source: str, conf: float, hint: str, stats: PageStats) -> None:
        chars, form = entry.choose(hint)
        if entry.ambiguous and hint not in entry.chars:
            stats.ambiguous += 1
            conf = min(conf, 0.75)
        self._set(g, chars, source, conf, "" if form == "label" else form)
        if entry.ambiguous and hint not in entry.chars:  # the word list may settle it later
            g.alternatives = (chars, *sorted(c for c in entry.chars if c != chars))

    @staticmethod
    def _set(g: Glyph, chars: str, source: str | None, conf: float, form: str) -> None:
        g.chars, g.source, g.confidence, g.form, g.alternatives = chars, source, conf, form, ()


def _compatible(value: str, entry: Entry) -> bool:
    """True when a ToUnicode value and the atlas entry do not really disagree.

    The atlas labels a glyph with what it draws. A ToUnicode value may legitimately carry more (a
    ligature glyph mapped to its letters, a letter plus ZWNJ), a mirrored bracket, or punctuation
    from another script; only a different letter or digit is a real disagreement (FR-30).
    """
    base = value.replace("\u200c", "").replace("\u200d", "")
    if base in entry.chars or MIRROR.get(base) in entry.chars:
        return True
    if any(base.startswith(c) or c.startswith(base) for c in entry.chars if len(c) > 1 or len(base) > 1):
        return True
    if len(base) > 1:  # ligatures are labelled from pair letters only: لى is drawn like لي or لی
        folded = base.translate(YEHS)
        if any(len(c) > 1 and c.translate(YEHS) == folded for c in entry.chars):
            return True
    return not any(ch.isalnum() for ch in base)
