"""Characters from glyph names and presentation forms (PRD FR-36, C3 text layers).

Glyph names follow the Adobe Glyph List conventions: ``uni06D5``, ``uni06440627`` (ligature),
``u1EE00`` and a suffix such as ``.fina`` or ``.init`` that names the joining form. Arabic
presentation-form code points (U+FB50 to U+FEFF) decompose to their base letters with the form
recorded in the Unicode decomposition tag.
"""

from __future__ import annotations

import re
import unicodedata

from .charset import is_presentation_form

_UNI = re.compile(r"^uni((?:[0-9A-F]{4})+)$")
_U = re.compile(r"^u([0-9A-F]{4,6})$")
SUFFIX_FORMS = {
    "isol": "isol",
    "init": "init",
    "medi": "medi",
    "fina": "fina",
    "liga": "liga",
    "ini": "init",
    "med": "medi",
    "fin": "fina",
    "iso": "isol",
}
TAG_FORMS = {"<isolated>": "isol", "<initial>": "init", "<medial>": "medi", "<final>": "fina"}


def from_presentation(text: str) -> tuple[str, str]:
    """Map presentation forms to base characters; returns (text, form of the last form char)."""
    out: list[str] = []
    form = ""
    for ch in text:
        if not is_presentation_form(ch):
            out.append(ch)
            continue
        decomp = unicodedata.decomposition(ch).split()
        if decomp and decomp[0] in TAG_FORMS:
            form = TAG_FORMS[decomp[0]]
            decomp = decomp[1:]
        if decomp and not decomp[0].startswith("<"):
            out.append("".join(chr(int(h, 16)) for h in decomp))
            if len(decomp) > 1 and form in ("", "isol"):
                form = form or "liga"
        else:
            out.append(unicodedata.normalize("NFKC", ch))
    return "".join(out), form


def from_glyph_name(name: str | None) -> tuple[str, str]:
    """(chars, form) for an AGL-style glyph name, or ("", "") when it says nothing."""
    if not name:
        return "", ""
    base, _, suffix = name.partition(".")
    form = ""
    for part in suffix.split("."):
        if part.lower() in SUFFIX_FORMS:
            form = SUFFIX_FORMS[part.lower()]
    chars = ""
    if base.startswith("uni") and (m := _UNI.match(base)):
        hexes = m.group(1)
        cps = [int(hexes[i : i + 4], 16) for i in range(0, len(hexes), 4)]
        if all(not 0xD800 <= c <= 0xDFFF for c in cps):
            chars = "".join(map(chr, cps))
    elif m := _U.match(base):
        cp = int(m.group(1), 16)
        if cp <= 0x10FFFF and not 0xD800 <= cp <= 0xDFFF:
            chars = chr(cp)
    if not chars:
        return "", ""
    if is_presentation_form(chars):
        chars, pform = from_presentation(chars)
        form = form or pform
    if len(chars) > 1 and not form:
        form = "liga"
    return chars, form
