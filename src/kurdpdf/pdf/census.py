"""Font census: decide each font's class from evidence, not from its name (PRD FR-10 to FR-12).

Phase-1 evidence is the text layer (ToUnicode values of the glyphs the font draws), whether the
font program is embedded and loadable by HarfBuzz, and its cmap. Atlas matches of outlines are
added in phase 2 and can move a font from C1 to C2 when its map disagrees with its outlines.
"""

from __future__ import annotations

import re
from collections import Counter

from zimankit.shared_utils.normalizer import EMAIL_RE, URL_RE

from ..model import FontClass

PRESENTATION = ((0xFB50, 0xFDFF), (0xFE70, 0xFEFF))
ARABIC = ((0x0600, 0x06FF), (0x0750, 0x077F), (0x08A0, 0x08FF))
PRIVATE_USE = ((0xE000, 0xF8FF), (0xF0000, 0x10FFFF))

# Name hints only break ties; the class must also fit the text-layer evidence.
LEGACY_NAME = re.compile(
    r"(?<![a-z])ali[-_ ]?[ak](?![a-z])|(?<![a-z])ali[-_ ]?web|mewlewi|halabja|zanest|yadgar|arez|krmanj|chro[-_]|"
    r"k ?dylan|gkpro|kurdistan[-_ ]?a",
    re.I,
)
OPAQUE_NAME = re.compile(r"(^|[+ ])MSTT31", re.I)

_LEADERS = re.compile(r"([.\-_·…])\1{3,}")  # dot leaders and rules: four or more of one mark
SHARE_BAD = 0.2  # U+FFFD, private use, controls
SHARE_PRESENTATION = 0.2  # of Arabic-script characters
SHARE_HIGH_LATIN = 0.15  # Latin-1 supplement among Latin characters: legacy Kurdish encodings
WORD = re.compile(r"[A-Za-z]+")
MIN_WORD_LETTERS = 12  # letters in words before a symbol-cmap font's text can count as Latin words
VOWELS = (0.25, 0.6)  # share of vowels among the letters of Latin-script words
SHARE_FLIPS = 0.25  # capitals after a lowercase letter, per letter
SHARE_SYMBOLS = 0.2  # punctuation and symbols among letters and symbols
NUMBER_MARKS = frozenset(" .,:;/-()%…")  # … : dot leaders of a table of contents
LABEL = re.compile(r"(?<![A-Za-z])[A-Za-z]{1,3}[:.]")  # a short label before figures: Tel: 0750..., M: ...
LABEL_DIGITS = 7  # digits a labelled figure line needs (a phone number), so a legacy word is no label
SHARE_AT = 0.02  # '@' stands for the space in Ali-K encodings
BEYOND_BYTES = frozenset("şŞğĞİ")  # Latin letters in no 8-bit code page of a legacy font
KURMANJI = str.maketrans("çêîûÇÊÎÛ", "ceiuCEIU")  # the Latin-1 letters Kurmanji writes, unaccented
QUOTES = frozenset("«»")  # Latin-1 punctuation that Kurdish text uses as itself
WORD_GLYPH_INK = 0.8  # median ink width (em) of a font's drawn glyphs: one glyph per word above it ...
WORD_GLYPH_WIDE = 0.3  # ... with this share of them wider than one em
WORD_GLYPH_MIN = 5  # distinct outlined glyphs drawn before a font can count as a word-glyph font
BASIC_LETTERS = (0x0621, 0x064A)  # hamza to yeh: every font that writes Arabic letters maps them


def _in(cp: int, ranges: tuple[tuple[int, int], ...]) -> bool:
    return any(lo <= cp <= hi for lo, hi in ranges)


def text_stats(chars: str) -> Counter:
    """Count the kinds of characters a font's text layer produces (spaces ignored).

    In a font whose map includes the Arabic dot symbols, U+FFFD is a dotless letter body that the
    dots beside it complete (``glyphs/dots.py``), not a broken map: those count as ``bodies``.
    """
    c: Counter = Counter()
    dots = any(0xFBB2 <= ord(ch) <= 0xFBC1 for ch in chars)
    for ch in chars:
        cp = ord(ch)
        if ch.isspace():
            continue
        if dots and cp == 0xFFFD:
            c["bodies"] += 1
            continue
        c["total"] += 1
        if cp == 0xFFFD or cp < 0x20 or _in(cp, PRIVATE_USE):
            c["bad"] += 1
        elif _in(cp, PRESENTATION):
            c["presentation"] += 1
        elif _in(cp, ARABIC):
            c["arabic"] += 1
        elif 0x80 <= cp <= 0xFF and ch not in QUOTES:  # « » are quotation marks in Kurdish text too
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
    """Return the font class and a short human-readable reason.

    Leader runs (``.....`` in a table of contents) are left out: one page of leaders would otherwise
    outweigh a Persian font's letters and make it a Latin-mapped legacy font (KURDISH.pdf page 5).
    """
    letters = _LEADERS.sub("", chars)
    if letters.strip():  # a font that draws only leaders keeps them (a dots font is Latin, not unused)
        chars = letters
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
        if symbol_cmap and not legacy_hint and high < SHARE_HIGH_LATIN and reads_as_latin(chars):
            return FontClass.LATIN, f"{latin_all}/{total} characters are Latin words (symbol cmap)"
        if not symbol_cmap and not legacy_hint and BEYOND_BYTES.intersection(chars):
            # Kurmanji (ê î û ç beside ş): a legacy font maps Kurdish letters to 8-bit codes only
            return FontClass.LATIN, f"{latin_all}/{total} characters are Latin, with ş or ğ"
        if not symbol_cmap and not legacy_hint and high >= SHARE_HIGH_LATIN and _kurmanji_words(chars):
            # a short Kurmanji sample (Tîpên dengdar:) passes the Latin-1 share without any ş or ğ
            return FontClass.LATIN, f"{latin_all}/{total} characters are Latin words with ç ê î û"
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


def _kurmanji_words(chars: str) -> bool:
    """True when the only Latin-1 letters are Kurmanji's ç ê î û and the text reads as Latin words."""
    folded = chars.translate(KURMANJI)
    if any(c.isalpha() and 0x80 <= ord(c) <= 0xFF for c in folded):
        return False  # other Latin-1 letters (Æ É Ì Ò): a legacy encoding
    return reads_as_latin(folded)


def reads_as_latin(chars: str) -> bool:
    """True when the text looks like a Latin-script language, not a legacy Kurdish encoding.

    Word also writes plain Latin fonts (Calibri, Cambria) with a symbol cmap. Their letters carry a
    natural share of vowels and change case rarely (word spaces are not glyphs, so words run
    together). Legacy encodings use '@' for spaces, Latin-1 letters and punctuation inside words,
    and their ASCII letters fall at random: few vowels and frequent case changes. An initial capital
    (Martin Auer, ISBN) is no case change.
    """
    if chars.count("@") > SHARE_AT * len(chars):
        return False
    if any(c.isdigit() for c in chars) and all(c.isdigit() or c in NUMBER_MARKS for c in chars):
        return True  # page numbers and figures
    unlabelled = LABEL.sub(" ", chars)
    if (
        unlabelled != chars
        and sum(c.isdigit() for c in unlabelled) >= LABEL_DIGITS
        and all(c.isdigit() or c in NUMBER_MARKS for c in unlabelled)
    ):
        return True  # a phone number after its label (021's Thalia: M: 0750 4826139)
    rest = EMAIL_RE.sub(" ", URL_RE.sub(" ", chars))
    if rest != chars and not WORD.search(rest):
        return True  # a web address in the footer, with page numbers
    words = WORD.findall(chars)
    letters = sum(map(len, words))
    if letters < MIN_WORD_LETTERS:
        return False
    vowels = sum(c in "aeiouyAEIOUY" for w in words for c in w)
    # a capital after a lowercase letter: once per word in run-together words, at random in legacy text
    flips = sum(a.islower() and b.isupper() for w in words for a, b in zip(w, w[1:], strict=False))
    symbols = sum(not (c.isalpha() or c.isdigit() or c.isspace()) for c in chars)
    return (
        VOWELS[0] <= vowels / letters <= VOWELS[1]
        and flips <= SHARE_FLIPS * letters
        and symbols <= SHARE_SYMBOLS * (letters + symbols)
    )


def draws_words(widths: list[float], chars: str, unicodes: set[int]) -> float | None:
    """The median ink width (em) when the font draws a whole word per glyph, else None.

    Quran page fonts (one font per mushaf page) draw each word of the page as one glyph and give
    the glyphs presentation-form code points in sequence (U+FB51, U+FB52, ... into the ligatures), so
    their map names letters the glyphs do not draw (مم نج نح for three words). They map no basic
    Arabic letter, and their glyphs are as wide as words: the median drawn glyph is 0.9-2.2 em wide
    in the corpus, against at most 0.6 em in fonts that draw letters. ``widths`` are the ink widths
    in em of the distinct outlined glyphs drawn, ``unicodes`` the code points of the font's cmap.
    """
    if len(widths) < WORD_GLYPH_MIN or any(BASIC_LETTERS[0] <= u <= BASIC_LETTERS[1] for u in unicodes):
        return None
    s = text_stats(chars)
    arabic = s["arabic"] + s["presentation"]
    if not arabic or s["presentation"] < SHARE_PRESENTATION * arabic:
        return None
    ordered = sorted(widths)
    median = ordered[len(ordered) // 2]
    wide = sum(w > 1.0 for w in ordered) / len(ordered)
    return median if median >= WORD_GLYPH_INK and wide >= WORD_GLYPH_WIDE else None


def has_symbol_cmap(unicodes: set[int]) -> bool:
    """True when most mapped code points sit in U+F000-U+F0FF (Windows symbol encoding)."""
    if not unicodes:
        return False
    sym = sum(1 for u in unicodes if 0xF000 <= u <= 0xF0FF)
    return sym / len(unicodes) > 0.5
