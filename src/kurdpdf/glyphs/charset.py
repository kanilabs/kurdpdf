"""Characters the atlas covers, their Arabic joining types and the bidi helpers they need.

Python's ``unicodedata`` has no joining type and no mirroring pairs, so the small tables needed for
Arabic-script text are kept here (values from Unicode ArabicShaping.txt and BidiMirroring.txt).
"""

from __future__ import annotations

import unicodedata

ZWJ = "‍"
ZWNJ = "‌"
TATWEEL = "ـ"

# Sorani alphabet (the letters a Kurdish reader expects), then other Arabic-script letters.
SORANI_LETTERS = "ئابپتجچحخدرڕزژسشعغفڤقکگلڵمنهھەوۆیێ"
OTHER_LETTERS = (
    "ءآأؤإةثذصضطظكيىٱۇۋېڭۊڵڕۉۈيكھۀۂۃۍێۓ"
    "ٹڈڑںہۂےۓګڅځڼډړښږۍېۀ"
)
DIGITS = "0123456789٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹"
ARABIC_PUNCT = "،؛؟٪٫٬۔«»"
ASCII_PUNCT = "()[]{}<>.,:;!?-–—/\\\"'%*+=#&@_|~^$"
MARKS = "ًٌٍَُِّْٰٕٜٔٚٛٞ"
LATIN_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


def _unique(s: str) -> str:
    return "".join(dict.fromkeys(s))


LETTERS = _unique(SORANI_LETTERS + OTHER_LETTERS)

# Joining type R (joins only to the previous letter). Everything else in LETTERS is dual-joining.
RIGHT_JOINING = set(
    "آأؤإاةدذرزوٱۇۆۈۉۊۋۏۀۃۄۅۍےۓەڈډڊڋڌڍڎڏڐڑڒړڔڕږڗژڙ"
)
NON_JOINING = set("ء")

# Characters whose atlas outline stands for more than one character in many fonts; the first one
# is the Sorani choice when nothing else decides (PRD FR-34).
SORANI_PREFERENCE = "ەیکهھ٠١٢٣٤٥٦٧٨٩"

MIRROR = dict(zip("()[]{}<>«»‹›", ")(][}{><»«›‹", strict=True))


def joining(ch: str) -> str:
    """'D' dual, 'R' right, 'C' join-causing (tatweel, ZWJ), 'U' non-joining, 'T' transparent."""
    if ch in RIGHT_JOINING:
        return "R"
    if ch in (TATWEEL, ZWJ):
        return "C"
    if unicodedata.category(ch) == "Mn":
        return "T"
    if ch in NON_JOINING or not is_arabic_letter(ch):
        return "U"
    return "D"


def is_arabic_letter(ch: str) -> bool:
    return len(ch) == 1 and unicodedata.bidirectional(ch) == "AL" and unicodedata.category(ch) == "Lo"


def is_presentation_form(ch: str) -> bool:
    return any(0xFB50 <= ord(c) <= 0xFDFF or 0xFE70 <= ord(c) <= 0xFEFF for c in ch)


def bidi_class(ch: str) -> str:
    """Bidi category of the first character; '' for an empty string."""
    return unicodedata.bidirectional(ch[0]) if ch else ""


def is_mark(ch: str) -> bool:
    return bool(ch) and all(unicodedata.category(c) in ("Mn", "Me") for c in ch)
