"""Shape-back verification (PRD FR-50).

The logical text of each line segment is shaped again with a font that draws the same glyphs (the
atlas reference font, or the embedded program when it still has a cmap and GSUB). The fingerprints
HarfBuzz produces are compared with the fingerprints drawn in the PDF. Matching sequences mean the
characters, their order and their joining forms are right.
"""

from __future__ import annotations

from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

from ..layout.order import Item, Line
from .atlas import Atlas, shape
from .charset import MIRROR
from .faces import FontLoadError, LoadedFace, load_face
from .fingerprint import outline_fingerprint


class Verifier:
    def __init__(self, atlas: Atlas, embedded: dict[int, LoadedFace | None]) -> None:
        self.atlas = atlas
        self.embedded = embedded
        self._faces: dict[int, LoadedFace | None] = {}  # atlas font id -> loaded reference font
        self._fps: dict[tuple[int, int], str | None] = {}

    def _reference(self, font_id: int) -> LoadedFace | None:
        if font_id not in self._faces:
            face = None
            path = self.atlas.font_path(font_id)
            if path:
                try:
                    face = load_face(Path(path).read_bytes(), Path(path).suffix.lstrip("."))
                except (OSError, FontLoadError, Exception):
                    face = None
            self._faces[font_id] = face
        return self._faces[font_id]

    def _fp(self, key: int, face: LoadedFace, gid: int) -> str | None:
        k = (key, gid)
        if k not in self._fps:
            self._fps[k] = outline_fingerprint(face.font, gid, face.upem) if gid else None
        return self._fps[k]

    def _face_for(self, items: list[Item], text: str) -> tuple[int, LoadedFace] | None:
        votes: Counter = Counter()
        for it in items:
            for g in it.glyphs:
                entry = self.atlas.lookup(g.fingerprint)
                if entry is not None:
                    votes.update(entry.fonts)
        for font_id, _ in votes.most_common(3):
            face = self._reference(font_id)
            if face is not None:
                return font_id, face
        xref = next((g.font_xref for it in items for g in it.glyphs if g.font_xref is not None), None)
        face = self.embedded.get(xref) if xref is not None else None
        if face is None or face.kind != "sfnt" or "GSUB" not in face.tables:
            return None
        cmap = set(face.face.unicodes)
        if not cmap or any(ord(c) not in cmap for c in text if not c.isspace()):
            return None
        return -1 - xref, face  # negative keys keep embedded faces apart from atlas fonts

    def line(self, line: Line) -> tuple[int, int]:
        """(matching glyphs, compared glyphs) for one line."""
        matched = total = 0
        for seg in _segments(line.items):
            odd = seg[0].level % 2 == 1
            text = "".join(MIRROR.get(it.text, it.text) if it.visual and odd else it.text
                           for it in (reversed(seg) if odd else seg))
            drawn = sorted((g for it in seg for g in it.glyphs if g.fingerprint),
                           key=lambda g: ((g.bbox[0] + g.bbox[2]) / 2, g.bbox[0]))
            if not drawn or not text.strip():
                continue
            found = self._face_for(seg, text)
            if found is None:
                continue
            key, face = found
            direction = "rtl" if odd else "ltr"
            shaped = [f for gid, _ in shape(face.font, text, direction) if (f := self._fp(key, face, gid))]
            expected = [g.fingerprint for g in drawn]
            sm = SequenceMatcher(None, expected, shaped, autojunk=False)
            matched += sum(b.size for b in sm.get_matching_blocks())
            total += max(len(expected), len(shaped))
        return matched, total


def _segments(items: list[Item]) -> list[list[Item]]:
    """Visual runs that share a font and a direction; spaces stay inside the run they split."""
    segs: list[list[Item]] = []
    key = None
    for it in items:
        if not it.text:
            continue
        if it.kind == "S":
            if segs:
                segs[-1].append(it)
            continue
        k = (it.glyphs[0].font_xref, it.level % 2)
        if segs and k == key:
            segs[-1].append(it)
        else:
            segs.append([it])
            key = k
    for seg in segs:
        while seg and seg[-1].kind == "S":
            seg.pop()
    return [s for s in segs if s]


def page_score(verifier: Verifier, lines: list[Line]) -> float | None:
    matched = total = 0
    for line in lines:
        m, t = verifier.line(line)
        matched += m
        total += t
    return round(matched / total, 4) if total else None
