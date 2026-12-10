"""Glyph atlas: outline fingerprints to characters and joining forms (PRD FR-31, FR-33 to FR-35, FR-41).

The atlas is built by shaping text with HarfBuzz on reference fonts: every letter in its four
joining forms (ZWJ supplies the context), letter pairs for ligatures and contextual alternates,
the الله and لله word ligatures, digits, punctuation and marks. Each drawn glyph is fingerprinted and recorded with the
character(s) its cluster stands for. One fingerprint can stand for several characters (an
ambiguity class, FR-34); multi-glyph clusters (a base plus separate dots) are kept as sequences.

The file holds fingerprints and labels only, never outlines or font data (FR-35). Format (JSON,
gzip-compressed)::

    {"format": 1,
     "fonts": [{"family": ..., "version": ..., "sha256": ..., "path": ...}],
     "glyphs": {"<fp>": {"c": {"<chars>": ["isol", "fina"]}, "f": [font ids]}},
     "sequences": {"<fp> <fp>": {"c": {...}, "f": [...]}}}
"""

from __future__ import annotations

import gzip
import hashlib
import json
import os
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path

import uharfbuzz as hb

from ..config import user_data_dir
from .charset import (
    ARABIC_PUNCT,
    ASCII_PUNCT,
    DIGITS,
    LATIN_LETTERS,
    LETTERS,
    MARKS,
    SORANI_LETTERS,
    SORANI_PREFERENCE,
    TATWEEL,
    ZWJ,
    joining,
)
from .faces import LoadedFace, load_face
from .fingerprint import outline_fingerprint
from .markpairs import contours

FORMAT = 1
FORMS = ("isol", "init", "medi", "fina")
CONTEXT = {"isol": ("", ""), "init": ("", ZWJ), "medi": (ZWJ, ZWJ), "fina": (ZWJ, "")}
MAX_CLASS = 6  # more characters than this for one outline in one font: the entry is dropped
PAIR_LETTERS = SORANI_LETTERS + "كيىةأإآؤ"
WORD_LIGATURES = ("الله", "لله")  # drawn as one glyph by many Arabic fonts
SHADDA = "\u0651"
SHADDA_PAIRS = tuple(SHADDA + h for h in "\u064b\u064c\u064d\u064e\u064f\u0650")  # often one glyph


@dataclass(slots=True)
class Entry:
    """What one fingerprint (or fingerprint sequence) stands for."""

    chars: dict[str, set[str]] = field(default_factory=dict)  # characters -> joining forms
    fonts: set[int] = field(default_factory=set)

    def add(self, chars: str, form: str, font: int) -> None:
        self.chars.setdefault(chars, set()).add(form)
        self.fonts.add(font)

    def merge(self, other: Entry, font_map: dict[int, int]) -> None:
        for chars, forms in other.chars.items():
            self.chars.setdefault(chars, set()).update(forms)
        self.fonts.update(font_map[f] for f in other.fonts)

    @property
    def ambiguous(self) -> bool:
        return len(self.chars) > 1

    def choose(self, hint: str = "") -> tuple[str, str]:
        """Pick (chars, form): the hint if it is in the class, else the Sorani preference."""
        if hint in self.chars:
            chars = hint
        else:
            chars = min(self.chars, key=_preference)
        forms = self.chars[chars]
        if len(forms) == 1:
            return chars, next(iter(forms))
        if joining(chars[:1]) == "R":  # right-joining letters: initial is isolated, medial is final
            if forms <= {"isol", "init"}:
                return chars, "isol"
            if forms <= {"medi", "fina"}:
                return chars, "fina"
        return chars, ""  # one glyph drawn for several forms: the form is not known

    def to_json(self) -> dict:
        return {"c": {k: sorted(v) for k, v in sorted(self.chars.items())}, "f": sorted(self.fonts)}

    @classmethod
    def from_json(cls, data: dict) -> Entry:
        return cls({k: set(v) for k, v in data["c"].items()}, set(data["f"]))


def _preference(chars: str) -> tuple[int, int, str]:
    first = chars[:1]
    rank = SORANI_PREFERENCE.find(first)
    return (rank if rank >= 0 else len(SORANI_PREFERENCE), 0 if first in SORANI_LETTERS else 1, chars)


class Atlas:
    """Fingerprint lookup table merged from one or more atlas files."""

    def __init__(self) -> None:
        self.fonts: list[dict] = []
        self.glyphs: dict[str, Entry] = {}
        self.sequences: dict[tuple[str, ...], Entry] = {}
        self.max_sequence = 1
        self.sources: list[tuple[str, int]] = []  # (file, entries) of each atlas file loaded, in order

    def __len__(self) -> int:
        return len(self.glyphs) + len(self.sequences)

    def lookup(self, fp: str | None) -> Entry | None:
        return self.glyphs.get(fp) if fp else None

    def lookup_sequence(self, fps: tuple[str, ...]) -> Entry | None:
        return self.sequences.get(fps)

    def with_entries(self, extra: dict[str, Entry]) -> Atlas:
        """A copy that also knows ``extra`` (fingerprint -> entry); this atlas is not changed."""
        atlas = Atlas()
        atlas.fonts, atlas.sequences, atlas.max_sequence = self.fonts, self.sequences, self.max_sequence
        atlas.sources = self.sources
        atlas.glyphs = {**self.glyphs, **extra}
        return atlas

    def families(self) -> list[dict]:
        return list(self.fonts)

    def font_path(self, font_id: int) -> str | None:
        path = self.fonts[font_id].get("path") if 0 <= font_id < len(self.fonts) else None
        return path if path and Path(path).is_file() else None

    # -- building -------------------------------------------------------------------------

    def add_font(self, loaded: LoadedFace, meta: dict) -> int:
        """Shape the atlas strings with ``loaded`` and add every glyph it draws. Returns glyphs added."""
        font_id = len(self.fonts)
        self.fonts.append(meta)
        glyphs, sequences = shape_entries(loaded, font_id)
        before = len(self)
        for fp, entry in glyphs.items():
            self.glyphs.setdefault(fp, Entry()).merge(entry, {font_id: font_id})
        for seq, entry in sequences.items():
            self.sequences.setdefault(seq, Entry()).merge(entry, {font_id: font_id})
            self.max_sequence = max(self.max_sequence, len(seq))
        return len(self) - before

    def merge(self, other: Atlas) -> None:
        """Add ``other`` (lower priority: its labels extend entries that already exist)."""
        offset = len(self.fonts)
        self.fonts.extend(other.fonts)
        font_map = {i: i + offset for i in range(len(other.fonts))}
        for fp, entry in other.glyphs.items():
            self.glyphs.setdefault(fp, Entry()).merge(entry, font_map)
        for seq, entry in other.sequences.items():
            self.sequences.setdefault(seq, Entry()).merge(entry, font_map)
        self.max_sequence = max(self.max_sequence, other.max_sequence)
        self.sources.extend(other.sources)

    # -- files ----------------------------------------------------------------------------

    def save(self, path: str | Path) -> None:
        data = {
            "format": FORMAT,
            "fonts": self.fonts,
            "glyphs": {fp: e.to_json() for fp, e in sorted(self.glyphs.items())},
            "sequences": {" ".join(s): e.to_json() for s, e in sorted(self.sequences.items())},
        }
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        with gzip.open(tmp, "wt", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, separators=(",", ":"))
        tmp.replace(path)

    @classmethod
    def load(cls, path: str | Path) -> Atlas:
        try:
            with gzip.open(path, "rt", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            raise ValueError(f"cannot read atlas {path}: {exc}") from exc
        if data.get("format") != FORMAT:
            raise ValueError(f"atlas {path} has format {data.get('format')!r}, expected {FORMAT}")
        atlas = cls()
        atlas.fonts = data["fonts"]
        atlas.glyphs = {fp: Entry.from_json(e) for fp, e in data["glyphs"].items()}
        atlas.sequences = {tuple(k.split()): Entry.from_json(e) for k, e in data["sequences"].items()}
        atlas.max_sequence = max((len(s) for s in atlas.sequences), default=1)
        atlas.sources = [(str(Path(path).resolve()), len(atlas))]
        return atlas


# -- shaping ------------------------------------------------------------------------------


def shape(
    font: hb.Font, text: str, direction: str = "rtl", features: dict[str, bool] | None = None
) -> list[tuple[int, int]]:
    """Shape ``text`` and return (glyph id, cluster) in visual order, one cluster per character."""
    buf = hb.Buffer()
    buf.add_str(text)
    buf.direction = direction
    if direction == "rtl":
        buf.script = "Arab"
        buf.language = "ckb"
    else:
        buf.guess_segment_properties()
    buf.cluster_level = hb.BufferClusterLevel.MONOTONE_CHARACTERS
    hb.shape(font, buf, features or {})
    return [(i.codepoint, i.cluster) for i in buf.glyph_infos]


def word_glyph(font: hb.Font, word: str) -> int | None:
    """The one glyph that draws ``word``, plain or as a discretionary ligature (Rabar's الله)."""
    for features in (None, {"dlig": True}):
        out = shape(font, word, "rtl", features)
        if len(out) == 1 and out[0][0]:
            return out[0][0]
    return None


def _strings() -> Iterator[tuple[str, int, int, str]]:
    """Yield (text, start, end, form): ``text[start:end]`` is the labelled part, in that form."""
    for ch in LETTERS:
        forms = FORMS if joining(ch) == "D" else ("isol", "fina")
        for form in forms:
            pre, post = CONTEXT[form]
            yield pre + ch + post, len(pre), len(pre) + 1, form
    for ch in DIGITS + ARABIC_PUNCT + ASCII_PUNCT + LATIN_LETTERS:
        yield ch, 0, 1, "isol"
    for mark in MARKS:  # on tatweel, so HarfBuzz draws no dotted circle
        yield TATWEEL + mark, 1, 2, "mark"
    for pair in SHADDA_PAIRS:
        yield TATWEEL + pair, 1, 3, "markpair"
    yield TATWEEL, 0, 1, "isol"
    for a in PAIR_LETTERS:
        if joining(a) != "D":
            continue
        for b in PAIR_LETTERS:
            for pre, post, fa, fb in (
                ("", "", "init", "fina"),
                (ZWJ, "", "medi", "fina"),
                ("", ZWJ, "init", "medi"),
                (ZWJ, ZWJ, "medi", "medi"),
            ):
                if joining(b) != "D" and post:
                    continue
                yield pre + a + b + post, len(pre), len(pre) + 2, f"{fa}+{fb}"
    for word in WORD_LIGATURES:
        yield word, 0, len(word), "word"


# Keyboard-display fonts (Ali Web, Rabar_068) draw the Kurdish letter at the code point of its
# Arabic-keyboard stand-in, and other letters (or nothing) at the Sorani code points.
KEYBOARD = {"ط": "گ", "ذ": "ژ", "ث": "پ", "ض": "چ", "ظ": "ڤ", "ؤ": "ۆ"}
KEYBOARD_PAIRS = ("ذژ", "ثپ", "ضچ")  # the stand-in has fewer dots, so never more contours
KEYBOARD_DROP = frozenset("گژپچڤۆەێڕڵکی")


def keyboard_display(loaded: LoadedFace) -> bool:
    """True when every pair in ``KEYBOARD_PAIRS`` draws more contours at the stand-in's code point."""
    font = loaded.font
    for stand_in, letter in KEYBOARD_PAIRS:
        a, b = font.get_nominal_glyph(ord(stand_in)), font.get_nominal_glyph(ord(letter))
        if not a or not b or len(contours(loaded, a)) <= len(contours(loaded, b)):
            return False
    return True


def _label(target: str, keyboard: bool) -> str | None:
    """The characters a string labels in this font: None when a keyboard-display font draws other letters."""
    if not keyboard:
        return target
    if any(c in KEYBOARD_DROP for c in target):
        return None
    return "".join(KEYBOARD.get(c, c) for c in target)


def shape_entries(loaded: LoadedFace, font_id: int) -> tuple[dict[str, Entry], dict[tuple[str, ...], Entry]]:
    """Fingerprints (and sequences) for every glyph the atlas strings draw with this font."""
    font, upem = loaded.font, loaded.upem
    cmap = set(loaded.face.unicodes)
    keyboard = keyboard_display(loaded)
    fps: dict[int, str | None] = {}
    glyphs: dict[str, Entry] = {}
    sequences: dict[tuple[str, ...], Entry] = {}

    def fp(gid: int) -> str | None:
        if gid not in fps:
            fps[gid] = outline_fingerprint(font, gid, upem) if gid else None
        return fps[gid]

    for text, start, end, form in _strings():
        target = text[start:end]
        if any(ord(c) not in cmap for c in target):
            continue
        label = _label(target, keyboard)
        if label is None:
            continue
        if form == "word":
            gid = word_glyph(font, target)
            f = fp(gid) if gid else None
            if f:
                _add(glyphs, sequences, [f], label, "liga", font_id)
            continue
        direction = "rtl" if any(joining(c) != "U" or c in ARABIC_PUNCT for c in target) else "ltr"
        out = shape(font, text, direction)  # visual order, as producers write glyphs into PDFs
        by_cluster: dict[int, list[str]] = {}
        for gid, cluster in out:
            f = fp(gid)
            if f and start <= cluster < end:
                by_cluster.setdefault(cluster, []).append(f)
        if form == "markpair":  # shadda and a vowel drawn as one glyph, or nothing
            seqs = list(by_cluster.values())
            if len(seqs) == 1 and len(seqs[0]) == 1:
                _add(glyphs, sequences, seqs[0], label, "mark", font_id)
            continue
        if "+" in form:  # pair: ligature (one cluster) or contextual alternates
            fa, fb = form.split("+")
            if len(by_cluster) == 1 and start in by_cluster:
                _add(glyphs, sequences, by_cluster[start], label, "liga", font_id)
                continue
            for cluster, seq in by_cluster.items():
                ch = label[cluster - start]
                _add(glyphs, sequences, seq, ch, fa if cluster == start else fb, font_id)
            continue
        if form == "mark":
            for seq in by_cluster.values():
                _add(glyphs, sequences, seq, label, "mark", font_id)
            continue
        seq = [f for c in sorted(by_cluster) for f in by_cluster[c]]
        if seq:
            _add(glyphs, sequences, seq, label, form, font_id)
    # one outline for many characters: a placeholder or symbol font, not a usable reference
    for table in (glyphs, sequences):
        for key in [k for k, e in table.items() if len(e.chars) > MAX_CLASS]:
            del table[key]
    return glyphs, sequences


def _add(glyphs, sequences, seq: list[str], chars: str, form: str, font_id: int) -> None:
    if len(seq) == 1:
        glyphs.setdefault(seq[0], Entry()).add(chars, form, font_id)
    else:
        sequences.setdefault(tuple(seq), Entry()).add(chars, form, font_id)


# -- embedded self-shaping (FR-33) --------------------------------------------------------


def self_shape_map(loaded: LoadedFace) -> dict[int, tuple[str, str]]:
    """Reverse table glyph id -> (chars, form) from an embedded font that still has a cmap."""
    if loaded.kind != "sfnt" or "cmap" not in loaded.tables:
        return {}
    cmap = set(loaded.face.unicodes)
    if not cmap:
        return {}
    result: dict[int, tuple[str, str]] = {}
    font = loaded.font
    keyboard = keyboard_display(loaded)
    for text, start, end, form in _strings():
        target = text[start:end]
        if any(ord(c) not in cmap for c in target):
            continue
        label = _label(target, keyboard)
        if label is None:
            continue
        if "+" in form:  # a pair counts only when the font draws it as one glyph (005's لأ, لإ, لآ)
            gids = [gid for gid, cluster in shape(font, text, "rtl") if gid and start <= cluster < end]
            if len(gids) == 1 and gids[0] not in result:
                result[gids[0]] = (label, "liga")
            continue
        if form == "word":  # one glyph for the whole word, or nothing
            gid = word_glyph(font, target)
            if gid and gid not in result:
                result[gid] = (label, "liga")
            continue
        direction = "rtl" if any(joining(c) != "U" or c in ARABIC_PUNCT for c in target) else "ltr"
        out = shape(font, text, direction)
        if form == "markpair":
            gids = [gid for gid, cluster in out if gid and start <= cluster < end]
            if len(gids) == 1 and gids[0] not in result:
                result[gids[0]] = (label, "mark")
            continue
        for gid, cluster in out:
            if gid and start <= cluster < end and gid not in result:
                result[gid] = (label, form)
    return result


# -- locations ----------------------------------------------------------------------------


def user_atlas_path() -> Path:
    """``$KURDPDF_ATLAS``, else the per-user data directory."""
    if env := os.environ.get("KURDPDF_ATLAS"):
        return Path(env)
    return user_data_dir() / "atlas.json.gz"


SHIPPED_ATLAS = Path(__file__).resolve().parent.parent / "data" / "atlas.json.gz"


def default_atlas() -> Atlas:
    """The user's atlas (used first, FR-41) merged with the shipped one, if either exists."""
    atlas = Atlas()
    for path in (user_atlas_path(), SHIPPED_ATLAS):
        if path.is_file():
            atlas.merge(Atlas.load(path))
    return atlas


FONT_SUFFIXES = (".ttf", ".otf", ".ttc")


def iter_font_files(paths: Iterable[str | Path]) -> Iterator[Path]:
    for p in map(Path, paths):
        if p.is_dir():
            yield from sorted(q for q in p.rglob("*") if q.suffix.lower() in FONT_SUFFIXES and q.is_file())
        elif p.is_file():
            yield p


def font_meta(path: Path, loaded: LoadedFace, data: bytes) -> dict:
    names = {}
    for key, nid in (("family", hb.OTNameIdPredefined.FONT_FAMILY), ("version", hb.OTNameIdPredefined.VERSION_STRING)):
        try:
            names[key] = loaded.face.get_name(nid) or ""
        except Exception:  # broken name table
            names[key] = ""
    return {
        "family": names["family"] or path.stem,
        "version": names["version"],
        "sha256": hashlib.sha256(data).hexdigest(),
        "path": str(path.resolve()),
    }


def build(paths: Iterable[str | Path], atlas: Atlas | None = None) -> tuple[Atlas, list[tuple[Path, str]]]:
    """Add every font under ``paths`` to ``atlas``. Returns the atlas and (file, problem) pairs."""
    atlas = atlas or Atlas()
    known = {f.get("sha256") for f in atlas.fonts}
    problems: list[tuple[Path, str]] = []
    for path in iter_font_files(paths):
        try:
            data = path.read_bytes()
            sha = hashlib.sha256(data).hexdigest()
            if sha in known:
                continue
            loaded = load_face(data)
        except (OSError, ValueError) as exc:
            problems.append((path, str(exc)))
            continue
        if not set(loaded.face.unicodes) & {ord(c) for c in LETTERS}:
            problems.append((path, "no Arabic-script letters in cmap"))
            continue
        atlas.add_font(loaded, font_meta(path, loaded, data))
        known.add(sha)
    return atlas, problems
