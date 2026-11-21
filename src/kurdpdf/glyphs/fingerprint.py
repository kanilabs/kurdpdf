"""Outline fingerprints (PRD FR-22).

A glyph's outline is drawn through HarfBuzz, scaled to a 1000-unit em, quantized to whole units
and hashed. The same glyph in different subsets of one font, or in the full reference font, gives
the same fingerprint, so a glyph can be identified without trusting names, IDs or ToUnicode maps.
"""

from __future__ import annotations

import hashlib

import uharfbuzz as hb

EM = 1000
FINGERPRINT_BYTES = 10  # 20 hex characters


class _QuantizingPen:
    """Collects outline commands with coordinates scaled to ``EM`` and rounded."""

    __slots__ = ("parts", "scale")

    def __init__(self, upem: int) -> None:
        self.scale = EM / (upem or EM)
        self.parts: list[str] = []

    def _pt(self, p: tuple[float, float]) -> str:
        return f"{round(p[0] * self.scale)},{round(p[1] * self.scale)}"

    def moveTo(self, p):  # noqa: N802 - pen protocol names
        self.parts.append("M" + self._pt(p))

    def lineTo(self, p):  # noqa: N802
        self.parts.append("L" + self._pt(p))

    def qCurveTo(self, *pts):  # noqa: N802
        self.parts.append("Q" + " ".join(self._pt(p) for p in pts))

    def curveTo(self, *pts):  # noqa: N802
        self.parts.append("C" + " ".join(self._pt(p) for p in pts))

    def closePath(self):  # noqa: N802
        self.parts.append("Z")

    def endPath(self):  # noqa: N802
        self.parts.append("E")


def outline_fingerprint(font: hb.Font, gid: int, upem: int) -> str | None:
    """Fingerprint of glyph ``gid``, or ``None`` when it has no outline (space, missing glyph)."""
    if gid < 0:
        return None
    pen = _QuantizingPen(upem)
    try:
        font.draw_glyph_with_pen(gid, pen)
    except (OverflowError, ValueError):
        return None
    if not pen.parts:
        return None
    digest = hashlib.blake2b("".join(pen.parts).encode("ascii"), digest_size=FINGERPRINT_BYTES)
    return digest.hexdigest()


class FingerprintCache:
    """Fingerprints per (font key, glyph id): each distinct glyph is drawn once per document."""

    def __init__(self) -> None:
        self._cache: dict[tuple[object, int], str | None] = {}

    def get(self, key: object, font: hb.Font, gid: int, upem: int) -> str | None:
        k = (key, gid)
        if k not in self._cache:
            self._cache[k] = outline_fingerprint(font, gid, upem)
        return self._cache[k]
