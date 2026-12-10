"""Checks for text that came out wrong without any glyph being unread (silent corruption).

Two scores are kept per page:

- ``latin_agreement``: in fonts whose map KurdPDF trusts (Unicode and Latin fonts), Latin letters and
  digits the PDF engine reports for a glyph are what the page should read. Where the resolver gave
  such a glyph other characters (an atlas or label reading of a same-named font's outline), the text
  changed where it should not have. The score is one minus the character error rate of the resolved
  characters against the engine's characters, glyph by glyph (``metrics.edit_distance``; the two
  sequences are aligned by glyph, so no alignment search is needed).
- ``known_word_ratio``: the share of words of ``MIN_LETTERS`` letters or more on Sorani lines that the
  Sorani word list recognises and on Kurmanji lines that the Kurmanji list knows. Shifted letters,
  legacy-font mojibake and misread glyphs make words no list holds. Languages whose list is only the
  built-in fallback are not scored.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable

from ..metrics import edit_distance
from ..model import FontClass, Glyph
from .lexicon import Lexicon

TRUSTED = {FontClass.C1, FontClass.C3, FontClass.LATIN}  # fonts whose ToUnicode values the resolver trusts
LATIN_MIN = 20  # Latin letters a page needs for an agreement score
LATIN_AGREE = 0.98  # agreement below which a page gets a latin-mismatch warning
MIN_LETTERS = 3  # shorter words are left out: two-letter junk is often listed too
MIN_WORDS = 20  # words of the scored languages a page needs for a ratio
SCORED = ("ckb", "kmr")  # zimankit line languages that have a word list
_WORD = re.compile(r"[^\W\d_]+")
_MARKS = re.compile("[\u064b-\u065f\u0670\u0640]")  # harakat and kashida split no word


def _latin(ch: str) -> bool:
    """A Latin letter. Figures are left out: Arabic fonts often map ASCII figures to the
    Arabic-Indic ones they draw, or give figures a wrong map, and the atlas reading them by
    outline is a correction, not a misread (001's 2014 mapped as 2015)."""
    if len(ch) != 1:
        return False
    if ch.isascii():
        return ch.isalpha()
    name = unicodedata.name(ch, "")
    return name.startswith("LATIN ") and "LIGATURE" not in name and unicodedata.category(ch).startswith("L")


def latin_agreement(glyphs: Iterable[Glyph], classes: dict[int, FontClass]) -> tuple[float | None, int]:
    """(score, glyphs compared): resolved characters against the engine's Latin characters in
    trusted fonts; the score is None under ``LATIN_MIN`` glyphs."""
    edits = total = 0
    for g in glyphs:
        if g.invisible or g.source == "blank" or g.font_xref is None or classes.get(g.font_xref) not in TRUSTED:
            continue
        ref = unicodedata.normalize("NFC", g.unicode)
        if not _latin(ref):
            continue
        total += 1
        hyp = unicodedata.normalize("NFC", g.chars)
        if hyp != ref:
            edits += edit_distance(hyp, ref)
    if total < LATIN_MIN:
        return None, total
    return round(max(0.0, 1 - edits / total), 4), total


def known_words(
    lines: list[str], langs: list[str], lists: Callable[[str], Lexicon | None]
) -> dict[str, tuple[int, int]]:
    """Language -> (known words, words) over the lines in a scored language.

    ``lists(lang)`` gives the word list of a language, or None when there is only the fallback.
    """
    found: dict[str, list[int]] = {}
    usable: dict[str, Lexicon | None] = {}
    for line, lang in zip(lines, langs, strict=False):
        if lang not in SCORED:
            continue
        if lang not in usable:
            usable[lang] = lists(lang)
        lexicon = usable[lang]
        if lexicon is None:
            continue
        counts = found.setdefault(lang, [0, 0])
        for word in _WORD.findall(_MARKS.sub("", line)):
            if len(word) < MIN_LETTERS:
                continue
            counts[1] += 1
            counts[0] += lexicon.recognises(word)
    return {lang: (k, n) for lang, (k, n) in found.items() if n}


def known_ratio(counts: dict[str, tuple[int, int]]) -> float | None:
    """Known share over all scored languages, None under ``MIN_WORDS`` words."""
    known = sum(k for k, _ in counts.values())
    total = sum(n for _, n in counts.values())
    return round(known / total, 4) if total >= MIN_WORDS else None
