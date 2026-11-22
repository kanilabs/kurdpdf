"""Settle ambiguity classes with the word list (PRD FR-34, FR-54).

Some glyphs draw more than one character (HEH and AE share outlines in many Kurdish fonts; Arabic
and Farsi YEH and KAF look alike). The resolver settles them with a ToUnicode value that names one
of the class, and leaves the rest on a default with ``Glyph.alternatives`` set. Here every word
that holds such glyphs is tried with each combination; the known word with the highest frequency
wins. Words the list does not settle keep the default and are counted for a warning.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import islice, product

from ..glyphs.charset import ZWNJ, is_arabic_letter
from ..layout.order import Item, Line, join_text
from .lexicon import Lexicon

MAX_COMBINATIONS = 64  # words with more combinations than this keep their defaults


@dataclass(slots=True)
class Settled:
    glyphs: int = 0  # glyphs changed or confirmed by the word list
    undecided: int = 0  # words with ambiguous glyphs that no known word settled


def _words(items: list[Item]) -> list[list[Item]]:
    words: list[list[Item]] = [[]]
    for it in items:
        if it.kind == "S":
            if words[-1]:
                words.append([])
        else:
            words[-1].append(it)
    return [w for w in words if w]


def _lookup_form(text: str) -> str:
    """The letters of a word without the punctuation or digits around it."""
    start, end = 0, len(text)
    while start < end and not (is_arabic_letter(text[start]) or text[start].isalpha()):
        start += 1
    while end > start and not (is_arabic_letter(text[end - 1]) or text[end - 1].isalpha()):
        end -= 1
    return text[start:end].replace(ZWNJ * 2, ZWNJ)


def _with(item: Item, chars: str) -> str:
    base = item.glyphs[0].chars
    return chars + item.text[len(base) :] if item.text.startswith(base) else item.text


def settle(lines: list[Line], lexicon: Lexicon) -> Settled:
    result = Settled()
    for line in lines:
        changed = False
        for word in _words(line.logical):
            ambiguous = [i for i, it in enumerate(word) if it.glyphs and it.glyphs[0].alternatives]
            if not ambiguous:
                continue
            options = [word[i].glyphs[0].alternatives for i in ambiguous]
            count = 1
            for o in options:
                count *= len(o)
            if count > MAX_COMBINATIONS:
                result.undecided += 1
                continue
            best, best_freq = None, 0
            for combo in islice(product(*options), MAX_COMBINATIONS):
                texts = [it.text for it in word]
                for i, chars in zip(ambiguous, combo, strict=True):
                    texts[i] = _with(word[i], chars)
                freq = lexicon.frequency(_lookup_form("".join(texts)))
                if freq > best_freq:  # ties keep the earlier combination (the defaults come first)
                    best, best_freq = combo, freq
            if best is None:
                result.undecided += 1
                continue
            for i, chars in zip(ambiguous, best, strict=True):
                it = word[i]
                g = it.glyphs[0]
                it.text = _with(it, chars)
                g.chars, g.source, g.alternatives = chars, "wordlist", ()
                g.confidence = max(g.confidence, 0.85)
                result.glyphs += 1
            changed = True
        if changed:
            line.text = join_text(line.logical).strip()
    return result
