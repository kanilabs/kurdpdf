"""Bullets and other signs drawn from symbol fonts, identified by outline fingerprint.

Symbol fonts give their glyphs private code points (U+F020-F0FF) or U+FFFD in ToUnicode, so the map
says nothing about what they draw. Read as private-use glyphs they became word-list variables and
took a letter (Symbol's bullet read as ە in 016). ``data/symbols.json`` is hand-labelled: each
fingerprint is a glyph of a symbol font with the character it draws, checked against a render.
To add glyphs, fingerprint them with ``fingerprints`` and label them by hand.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

import uharfbuzz as hb

from .faces import LoadedFace
from .fingerprint import outline_fingerprint

SYMBOL_FILE = Path(__file__).resolve().parent.parent / "data" / "symbols.json"


@lru_cache(maxsize=2)
def load_symbols(path: str = str(SYMBOL_FILE)) -> dict[str, str]:
    """Fingerprint -> character of the hand-labelled symbol-font glyphs."""
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    return {fp: entry["char"] for fp, entry in data["glyphs"].items()}


def symbol_for(fingerprint: str | None) -> str:
    """The character a symbol-font glyph draws, or "" for an outline the table does not hold."""
    return load_symbols().get(fingerprint, "") if fingerprint else ""


def fingerprints(loaded: LoadedFace, codes: dict[int, str]) -> dict[str, str]:
    """Fingerprint -> character for the glyphs a font's cmap gives the code points in ``codes``."""
    font = hb.Font(loaded.face)
    out = {}
    for cp, char in codes.items():
        gid = font.get_nominal_glyph(cp)
        if gid and (fp := outline_fingerprint(font, gid, loaded.face.upem)):
            out[fp] = char
    return out
