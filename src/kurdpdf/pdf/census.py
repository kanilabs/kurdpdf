"""Font census: decide each font's class from evidence, not from its name (PRD FR-10 to FR-12).

Phase-1 evidence is the text layer (ToUnicode values of the glyphs the font draws), whether the
font program is embedded and loadable by HarfBuzz, and its cmap. Atlas matches of outlines are
added in phase 2 and can move a font from C1 to C2 when its map disagrees with its outlines.
"""

from __future__ import annotations

import re
from collections import Counter

from ..model import FontClass

PRESENTATION = ((0xFB50, 0xFDFF), (0xFE70, 0xFEFF))
ARABIC = ((0x0600, 0x06FF), (0x0750, 0x077F), (0x08A0, 0x08FF))
PRIVATE_USE = ((0xE000, 0xF8FF), (0xF0000, 0x10FFFF))

# Name hints only break ties; the class must also fit the text-layer evidence.
LEGACY_NAME = re.compile(
    r"ali[-_ ]?[ak](?![a-z])|ali[-_ ]?web|mewlewi|halabja|zanest|yadgar|arez|krmanj|chro[-_]|"
    r"k ?dylan|gkpro|kurdistan[-_ ]?a",
    re.I,
)
OPAQUE_NAME = re.compile(r"(^|[+ ])MSTT31", re.I)

SHARE_BAD = 0.2  # U+FFFD, private use, controls
SHARE_PRESENTATION = 0.2  # of Arabic-script characters
SHARE_HIGH_LATIN = 0.15  # Latin-1 supplement among Latin characters: legacy Kurdish encodings


def _in(cp: int, ranges: tuple[tuple[int, int], ...]) -> bool:
    return any(lo <= cp <= hi for lo, hi in ranges)


def text_stats(chars: str) -> Counter:
    """Count the kinds of characters a font's text layer produces (spaces ignored)."""
    c: Counter = Counter()
    for ch in chars:
        cp = ord(ch)
        if ch.isspace():
            continue
        c["total"] += 1
        if cp == 0xFFFD or cp < 0x20 or _in(cp, PRIVATE_USE):
            c["bad"] += 1
        elif _in(cp, PRESENTATION):
            c["presentation"] += 1
        elif _in(cp, ARABIC):
            c["arabic"] += 1
        elif 0x80 <= cp <= 0xFF:
            c["high_latin"] += 1
        elif cp < 0x80 or 0x100 <= cp <= 0x24F:
            c["latin"] += 1
        else:
            c["other"] += 1
    return c


def classify_font(
    chars: str,
    *,
    name: str,
    embedded: bool,
    loadable: bool,
    symbol_cmap: bool = False,
    font_type: str = "",
) -> tuple[FontClass, str]:
    """Return the font class and a short human-readable reason."""
    s = text_stats(chars)
    total = s["total"]
    if total == 0:
        return FontClass.UNUSED, "draws no visible characters"

    arabic_script = s["arabic"] + s["presentation"]
    latin_all = s["latin"] + s["high_latin"]
    legacy_hint = bool(LEGACY_NAME.search(name))

    if s["bad"] / total >= SHARE_BAD:
        if OPAQUE_NAME.search(name) or font_type == "Type3":
            return FontClass.C5, f"{s['bad']}/{total} characters are U+FFFD/private use; opaque font"
        if not loadable:
            return FontClass.C6, f"{s['bad']}/{total} characters unmapped and no usable font program"
        return FontClass.C2, f"{s['bad']}/{total} characters are U+FFFD/private use"

    if arabic_script and arabic_script >= latin_all:
        if s["presentation"] / arabic_script >= SHARE_PRESENTATION:
            return FontClass.C3, f"{s['presentation']}/{arabic_script} Arabic characters are presentation forms"
        if not loadable:
            return FontClass.C6, "Arabic text but no usable font program; ToUnicode cannot be checked"
        return FontClass.C1, f"{s['arabic']}/{total} characters are Arabic-script letters"

    if latin_all:
        high = s["high_latin"] / latin_all
        if symbol_cmap or high >= SHARE_HIGH_LATIN or (legacy_hint and high > 0):
            why = "symbol cmap" if symbol_cmap else f"{s['high_latin']}/{latin_all} Latin-1 supplement"
            if legacy_hint:
                why += "; legacy family name"
            return FontClass.C4, f"Latin code points standing for Kurdish letters ({why})"
        if legacy_hint:
            return FontClass.C4, "legacy Kurdish family name with Latin code points"
        return FontClass.LATIN, f"{latin_all}/{total} characters are Latin"

    # no Arabic-script and no Latin letters: symbols, punctuation or other scripts
    if legacy_hint:
        return FontClass.C4, f"legacy Kurdish family name; {s['other']}/{total} non-Latin symbols"
    return FontClass.LATIN, f"no Arabic-script text ({s['other']}/{total} symbols or other scripts)"


def has_symbol_cmap(unicodes: set[int]) -> bool:
    """True when most mapped code points sit in U+F000-U+F0FF (Windows symbol encoding)."""
    if not unicodes:
        return False
    sym = sum(1 for u in unicodes if 0xF000 <= u <= 0xF0FF)
    return sym / len(unicodes) > 0.5
