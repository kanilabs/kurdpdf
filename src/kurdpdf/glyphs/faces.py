"""Load embedded font programs into HarfBuzz faces (PRD FR-11).

HarfBuzz reads sfnt fonts (TrueType, OpenType/CFF) directly. PDFs also embed *bare* CFF programs
(FontFile3/Type1C and CIDFontType0C). Those are given to HarfBuzz through a table callback that
serves the CFF data as the ``CFF `` table plus a synthetic ``maxp`` with the glyph count, which is
enough for outlines and glyph names. Type 1 (PFA/PFB) programs cannot be read by HarfBuzz.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass

import uharfbuzz as hb

SFNT_MAGICS = (b"\x00\x01\x00\x00", b"OTTO", b"true", b"typ1")


class FontLoadError(ValueError):
    """The font program is missing, truncated or in a format HarfBuzz cannot read."""


@dataclass(slots=True)
class LoadedFace:
    face: hb.Face
    font: hb.Font
    kind: str  # "sfnt" or "cff"
    tables: list[str]
    _keepalive: object = None  # tables dict for CFF faces, must outlive the face

    @property
    def glyph_count(self) -> int:
        return self.face.glyph_count

    @property
    def upem(self) -> int:
        return self.face.upem


def _cff_index(data: bytes, off: int) -> tuple[list[tuple[int, int]], int]:
    """Parse a CFF INDEX at ``off``; return item (start, end) ranges and the offset after it."""
    count = struct.unpack_from(">H", data, off)[0]
    if count == 0:
        return [], off + 2
    off_size = data[off + 2]
    if not 1 <= off_size <= 4:
        raise FontLoadError("bad CFF INDEX offset size")
    base = off + 3
    offsets = [
        int.from_bytes(data[base + i * off_size : base + (i + 1) * off_size], "big")
        for i in range(count + 1)
    ]
    data_start = base + (count + 1) * off_size - 1
    items = [(data_start + offsets[i], data_start + offsets[i + 1]) for i in range(count)]
    end = data_start + offsets[-1]
    if end > len(data):
        raise FontLoadError("truncated CFF INDEX")
    return items, end


def _cff_top_dict(data: bytes, start: int, end: int) -> dict[int, list[int]]:
    """Decode the integer operands of a CFF Top DICT (reals are skipped as 0)."""
    out: dict[int, list[int]] = {}
    ops: list[int] = []
    i = start
    while i < end:
        b0 = data[i]
        if b0 <= 21:
            op = b0
            i += 1
            if b0 == 12:
                op = 1200 + data[i]
                i += 1
            out[op] = ops
            ops = []
        elif b0 == 28:
            ops.append(struct.unpack_from(">h", data, i + 1)[0])
            i += 3
        elif b0 == 29:
            ops.append(struct.unpack_from(">i", data, i + 1)[0])
            i += 5
        elif b0 == 30:  # real number: skip nibbles until the end marker
            i += 1
            while i < end:
                nib = data[i]
                i += 1
                if (nib & 0x0F) == 0x0F or (nib >> 4) == 0x0F:
                    break
            ops.append(0)
        elif 32 <= b0 <= 246:
            ops.append(b0 - 139)
            i += 1
        elif 247 <= b0 <= 250:
            ops.append((b0 - 247) * 256 + data[i + 1] + 108)
            i += 2
        elif 251 <= b0 <= 254:
            ops.append(-(b0 - 251) * 256 - data[i + 1] - 108)
            i += 2
        else:
            i += 1
    return out


def cff_glyph_count(data: bytes) -> int:
    """Number of glyphs in a bare CFF program (count of the CharStrings INDEX)."""
    try:
        if len(data) < 4 or data[0] != 1:
            raise FontLoadError("not a CFF version 1 program")
        _, off = _cff_index(data, data[2])  # Name INDEX
        tops, _ = _cff_index(data, off)  # Top DICT INDEX
        if not tops:
            raise FontLoadError("CFF has no Top DICT")
        top = _cff_top_dict(data, *tops[0])
        if 17 not in top or not top[17]:
            raise FontLoadError("CFF Top DICT has no CharStrings")
        return struct.unpack_from(">H", data, top[17][0])[0]
    except (IndexError, struct.error) as exc:
        raise FontLoadError(f"truncated CFF program: {exc}") from exc


def load_face(data: bytes | None, program: str = "") -> LoadedFace:
    """Load a font program extracted from a PDF.

    ``program`` is the extension the PDF engine reports (``ttf``, ``otf``, ``cff``, ``pfa``...).
    Raises :class:`FontLoadError` when HarfBuzz cannot use it.
    """
    if not data:
        raise FontLoadError("no font program")
    if data[:4] in SFNT_MAGICS:
        face = hb.Face(data)
        if face.glyph_count == 0:
            raise FontLoadError("font program has no glyphs")
        return LoadedFace(face, hb.Font(face), "sfnt", sorted(face.table_tags))
    if program == "cff" or data[0] == 1:
        count = cff_glyph_count(data)
        tables = {"CFF ": data, "maxp": struct.pack(">IH", 0x00005000, count)}
        face = hb.Face.create_for_tables(lambda _face, tag, _ud: tables.get(tag), None)
        if face.glyph_count == 0:
            raise FontLoadError("CFF program has no glyphs")
        return LoadedFace(face, hb.Font(face), "cff", ["CFF "], tables)
    raise FontLoadError(f"unsupported font program format: {program or 'unknown'}")


def face_names(loaded: LoadedFace) -> set[str]:
    """Names stored in the font program (family, full, PostScript), for matching text traces."""
    names: set[str] = set()
    if loaded.kind != "sfnt":
        return names
    for nid in (
        hb.OTNameIdPredefined.FONT_FAMILY,
        hb.OTNameIdPredefined.FULL_NAME,
        hb.OTNameIdPredefined.POSTSCRIPT_NAME,
    ):
        try:
            value = loaded.face.get_name(nid)
        except Exception:  # broken name table
            value = None
        if value:
            names.add(value)
    return names
