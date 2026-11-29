"""Settle ambiguity classes with the word list (PRD FR-34, FR-54).

Some glyphs draw more than one character (HEH and AE share outlines in many Kurdish fonts; Arabic
and Farsi YEH and KAF look alike). The resolver settles them with a ToUnicode value that names one
of the class, and leaves the rest on a default with ``Glyph.alternatives`` set. Here every word
that holds such glyphs is tried with each combination; the known word with the highest frequency
wins. Words the list does not settle keep the default and are counted for a warning, unless every
class in them only holds spellings zimankit writes alike (ك and ک, ۲ and ٢).

``choose_letters`` works on the whole document instead: a font whose ToUnicode map failed the
joining-form check (``glyphs/gsub.py``) has groups of glyph ids that draw one unknown letter. Every
group takes the candidate that turns the most words of the document into known words, one group at
a time, until no group changes. A choice the words do not support is left unresolved; before
it is dropped, inflected forms are tried through zimankit's analyser (``Lexicon.recognises``), and
a single value (a glyph the joining-form check could not reach) is also kept when its words begin
like words the document writes with trusted glyphs.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import islice, product
from typing import TYPE_CHECKING

from ..glyphs.charset import ZWNJ, is_arabic_letter
from ..layout.order import Item, Line, join_text
from .lexicon import Lexicon
from .orthography import HEH, heh_spellings, same_reading

if TYPE_CHECKING:
    from ..glyphs.gsub import Variable

MAX_COMBINATIONS = 64  # words with more combinations than this keep their defaults
ROUNDS = 6  # passes over the variables of choose_letters
MIN_HITS = 3  # known words a chosen letter needs
MIN_RATE = 0.5  # its share of known words, against the share in words without variables
PREFIX_MIN = 4  # letters a word must begin with, through a single-value glyph, to match a document word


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
            same = all(same_reading(o) for o in options)
            if count > MAX_COMBINATIONS:
                result.undecided += not same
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
                result.undecided += not same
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


Token = str | tuple[int, str]  # fixed text, or (variable, text after the letter)


def _tokens(word: list[Item], var_of: dict[tuple[int | None, int], int]) -> tuple[Token, ...]:
    out: list[Token] = []
    for it in word:
        g = it.glyphs[0] if it.glyphs else None
        v = var_of.get((g.font_xref, g.gid)) if g is not None else None
        if v is None:
            out.append(it.text)
        else:
            out.append((v, it.text[len(g.chars) :] if it.text.startswith(g.chars) else ""))
    return tuple(out)


def choose_letters(
    pages: list[list[Line]], var_of: dict[tuple[int | None, int], int], variables: list[Variable], lexicon: Lexicon
) -> dict[int, str]:
    """Variable index -> letter for the variables the document's words support.

    ``pages`` are lines ordered with every variable glyph drawn as its first candidate; ``var_of``
    maps (font xref, glyph id) to the variable index.
    """
    words: Counter[tuple[Token, ...]] = Counter()
    plain = plain_known = 0
    known: dict[tuple[str, bool], bool] = {}
    known_ae: dict[str, bool] = {}
    every: list[tuple[list[Item], tuple[Token, ...]]] = []

    def is_known(text: str, stems: bool = False, legacy: bool = False) -> bool:
        """``legacy``: also known when an ە spelling is listed (legacy text writes ە as ه)."""
        form = _lookup_form(text)
        if (form, stems) not in known:
            known[form, stems] = lexicon.recognises(form) if stems else lexicon.frequency(form) > 0
        if known[form, stems] or not legacy or stems or HEH not in form[1:]:
            return known[form, stems]
        if form not in known_ae:
            known_ae[form] = any(lexicon.frequency(s) > 0 for s in heh_spellings(form))
        return known_ae[form]

    for lines in pages:
        for line in lines:
            for word in _words(line.logical):
                toks = _tokens(word, var_of)
                every.append((word, toks))
                if any(isinstance(t, tuple) for t in toks):
                    words[toks] += 1
                elif any(is_arabic_letter(c) for t in toks for c in t):  # Kurdish words without variables
                    plain += 1
                    plain_known += is_known("".join(toks))  # type: ignore[arg-type]
    index: dict[int, list[tuple[Token, ...]]] = defaultdict(list)
    for w in words:
        for v in dict.fromkeys(t[0] for t in w if isinstance(t, tuple)):
            index[v].append(w)
    assign: dict[int, str | None] = {v: spec.candidates[0] for v, spec in enumerate(variables)}

    def text(w: tuple[Token, ...]) -> str:
        return "".join(t if isinstance(t, str) else (assign[t[0]] or "\ufffd") + t[1] for t in w)

    def hits(v: int, letter: str | None, stems: bool = False, exact: bool = False) -> int:
        # ە spellings only help choose between letters: a single value (Rabar's الله ligature
        # mapped to يه) is kept only on its own words, or يه would pass as يە
        keep, assign[v], legacy = assign[v], letter, variables[v].group and not exact
        n = sum(words[w] for w in index[v] if is_known(text(w), stems, legacy))
        assign[v] = keep
        return n

    for _ in range(ROUNDS):
        changed = False
        for v in index:
            spec = variables[v]
            options = spec.candidates if spec.group else (spec.candidates[0],)
            # words known as written break ties (ه or ە when ە spellings count for both), then
            # the earlier candidate
            score = {c: (hits(v, c), hits(v, c, exact=True)) for c in dict.fromkeys((*options, assign[v]))}
            best = max(options, key=score.__getitem__)
            if score[best] > score[assign[v]]:
                assign[v], changed = best, True
        if not changed:
            break
    rate = plain_known / plain if plain else 0.0
    chosen: dict[int, str] = {}
    for v, ws in index.items():
        letter = assign[v]
        total = sum(words[w] for w in ws)
        if not letter:
            continue
        need = max(MIN_HITS, MIN_RATE * rate * total)
        if hits(v, letter) >= need or hits(v, letter, stems=True) >= need:  # stems are slow: only when needed
            chosen[v] = letter
    singles = [v for v in index if v not in chosen and assign[v] and not variables[v].group]
    if singles:
        prefixes = _prefixes(every, chosen)
        for v in singles:
            need = max(MIN_HITS, MIN_RATE * rate * sum(words[w] for w in index[v]))
            ws = index[v]
            if sum(words[w] for w in ws if is_known(text(w)) or _begins(w, v, assign[v], chosen) in prefixes) >= need:
                chosen[v] = assign[v]  # type: ignore[assignment]
    return chosen


def _prefixes(every: list[tuple[list[Item], tuple[Token, ...]]], chosen: dict[int, str]) -> set[str]:
    """Beginnings (``PREFIX_MIN`` letters or more) of the document's words, read up to their first
    glyph that is still unsettled: glyphs the atlas, labels or the font resolved are drawn as
    resolved, variables by their chosen letter."""
    out: set[str] = set()
    for word, toks in every:
        lead = []
        for it, t in zip(word, toks, strict=True):
            if it.glyphs and it.glyphs[0].source is None:
                break
            if isinstance(t, str) or it.glyphs[0].source != "wordlist":
                lead.append(it.text)
            elif t[0] in chosen:
                lead.append(chosen[t[0]] + t[1])
            else:
                break
        form = _lookup_form("".join(lead))
        out.update(form[:i] for i in range(PREFIX_MIN, len(form) + 1))
    return out


def _begins(w: tuple[Token, ...], v: int, letter: str, chosen: dict[int, str]) -> str:
    """The word's beginning through the letter of ``v``, extended to ``PREFIX_MIN`` letters; other
    variables by their chosen letter. Empty when the word is too short."""
    out, letters, seen = [], 0, False
    for t in w:
        if isinstance(t, str):
            chars = t
        else:
            chars = letter if t[0] == v else chosen.get(t[0], "\ufffd")
        for ch in chars:
            if seen and letters >= PREFIX_MIN:
                break
            out.append(ch)
            letters += is_arabic_letter(ch)
        seen = seen or (not isinstance(t, str) and t[0] == v)
        if seen and letters >= PREFIX_MIN:
            break
    form = _lookup_form("".join(out))
    return form if seen and sum(map(is_arabic_letter, form)) >= PREFIX_MIN else ""
