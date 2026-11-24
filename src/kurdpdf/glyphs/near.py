"""Near outline matches: fonts whose outlines were re-encoded when the PDF was made.

Some producers rewrite an embedded font (another em size and back, or rounding offsets), so many
coordinates move by a unit or two and the exact fingerprints miss while the glyphs are the same.
The reference font that holds most of the font's exact matches is loaded from the path recorded in
the atlas, and each glyph without an atlas entry is compared with its outlines: the same commands
with every coordinate within ``TOLERANCE`` units of a 1000-unit em. A match borrows the reference
glyph's atlas entry for this document only.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Iterable
from pathlib import Path

import uharfbuzz as hb

from .atlas import Atlas, Entry
from .faces import FontLoadError, load_face
from .fingerprint import _QuantizingPen, outline_fingerprint

TOLERANCE = 3  # units of a 1000-unit em; dots and strokes of different letters differ by far more
MIN_VOTES = 10  # exact matches a reference font must hold before its outlines are compared
MAX_REFERENCES = 3  # reference fonts tried per PDF font, most votes first
NUMBER = re.compile(r"-?\d+")

Outline = tuple[str, tuple[int, ...]]  # command letters, coordinates


def outline(font: hb.Font, gid: int, upem: int) -> Outline | None:
    """A glyph's outline as command letters and quantized coordinates, or None without one."""
    pen = _QuantizingPen(upem)
    try:
        font.draw_glyph_with_pen(gid, pen)
    except OverflowError, ValueError:
        return None
    if not pen.parts:
        return None
    letters = "".join(p[0] + str(p.count(" ")) for p in pen.parts)  # command and point count
    return letters, tuple(int(n) for p in pen.parts for n in NUMBER.findall(p[1:]))


def _distance(a: tuple[int, ...], b: tuple[int, ...]) -> int:
    return max((abs(x - y) for x, y in zip(a, b, strict=True)), default=0)


class Reference:
    """The outlines of one reference font that have atlas entries, indexed by their commands."""

    def __init__(self, font: hb.Font, upem: int, glyph_count: int, atlas: Atlas) -> None:
        self.index: dict[str, list[tuple[tuple[int, ...], str]]] = {}
        for gid in range(glyph_count):
            fp = outline_fingerprint(font, gid, upem)
            if fp is None or atlas.lookup(fp) is None:
                continue
            o = outline(font, gid, upem)
            if o is not None:
                self.index.setdefault(o[0], []).append((o[1], fp))

    def match(self, o: Outline) -> str | None:
        """Fingerprint of the closest reference glyph within the tolerance, if there is one."""
        best, found = TOLERANCE + 1, None
        for coords, fp in self.index.get(o[0], ()):
            d = _distance(o[1], coords)
            if d < best:
                best, found = d, fp
        return found


def votes(atlas: Atlas, fingerprints: Iterable[str]) -> Counter:
    """How many of a font's fingerprints each atlas font draws."""
    counts: Counter = Counter()
    for fp in fingerprints:
        if (entry := atlas.lookup(fp)) is not None:
            counts.update(entry.fonts)
    return counts


def near_entries(
    atlas: Atlas,
    fonts: Iterable[tuple[dict[int, str | None], Callable[[int], Outline | None]]],
    load_reference: Callable[[int], Reference | None],
) -> dict[str, Entry]:
    """Atlas entries for fingerprints the atlas lacks, borrowed from near reference outlines.

    ``fonts`` gives, per PDF font, its glyph fingerprints by glyph ID and a function that draws a
    glyph's outline. ``load_reference`` loads an atlas font by its ID, or None without its file.
    """
    found: dict[str, Entry] = {}
    for fps, draw in fonts:
        missing = {gid: fp for gid, fp in fps.items() if fp and atlas.lookup(fp) is None and fp not in found}
        if not missing:
            continue
        tried = 0
        for font_id, n in votes(atlas, filter(None, fps.values())).most_common():
            if n < MIN_VOTES or tried == MAX_REFERENCES or not missing:
                break
            ref = load_reference(font_id)
            if ref is None:
                continue
            tried += 1
            for gid, fp in list(missing.items()):
                o = draw(gid)
                if o is not None and (ref_fp := ref.match(o)) is not None:
                    found[fp] = atlas.glyphs[ref_fp]
                    del missing[gid]
    return found


def reference_loader(atlas: Atlas) -> Callable[[int], Reference | None]:
    """Load atlas fonts from their recorded paths, once each."""
    cache: dict[int, Reference | None] = {}

    def load(font_id: int) -> Reference | None:
        if font_id not in cache:
            path = atlas.font_path(font_id)
            ref = None
            if path is not None:
                try:
                    face = load_face(Path(path).read_bytes())
                    ref = Reference(face.font, face.upem, face.glyph_count, atlas)
                except OSError, FontLoadError, ValueError:
                    ref = None
            cache[font_id] = ref
        return cache[font_id]

    return load
