"""The orthography layer: zimankit's Sorani normalization behind a faithful wrapper (PRD FR-52, FR-53).

zimankit's ``normalize`` is written for corpora: it removes URLs, e-mail addresses and emoji, drops
harakat and tatweel, and can rewrite digits. Extraction must not lose text, so this wrapper

- keeps digits as written (``digits="keep"``),
- never passes URLs, e-mail addresses or emoji to zimankit,
- puts harakat and tatweel back unless the ``strip-harakat`` / ``strip-tatweel`` rules are on,
- runs only on lines identified as Central Kurdish (FR-54), and
- exposes every zimankit option as a named rule that can be turned off (FR-04).

The resolved layer is never changed; the result is a separate layer (``Page.text``).
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from functools import lru_cache
from importlib.metadata import PackageNotFoundError, version
from itertools import combinations

import zimankit
from zimankit.shared_utils.normalizer import EMAIL_RE, EMOJI_RE, URL_RE
from zimankit.skills_ckb.orthography import CkbOrthographyOptions, is_legacy_encoded, normalize

from .lexicon import Lexicon

TATWEEL = "ـ"
HARAKAT = frozenset(chr(c) for c in range(0x064B, 0x0660)) | {"ٰ"}

# rule name -> (default, what it does). "legacy-heh" is the only rule with an "auto" setting in
# zimankit; here it is on (auto: only for texts zimankit detects as legacy encoded) or off.
RULES: dict[str, tuple[bool, str]] = {
    "punctuation": (True, "Latin , ; ? and the Arabic percent sign to Kurdish punctuation"),
    "legacy-heh": (True, "word-final ه to ە in texts detected as legacy encoded"),
    "legacy-heh-medial": (True, "ه inside a word to ە in legacy-encoded texts, where the word list knows it"),
    "initial-r": (True, "word-initial ر to ڕ"),
    "initial-hamza": (True, "ئ before a word-initial vowel"),
    "strip-harakat": (False, "remove Arabic short-vowel marks"),
    "strip-tatweel": (False, "remove tatweel (kashida)"),
}

_PROTECTED = re.compile(f"{URL_RE.pattern}|{EMAIL_RE.pattern}|{EMOJI_RE.pattern}", re.I)
_SPACE = re.compile(r"(\s+)")
_LETTERS = re.compile(r"[\u0621-\u064a\u0671-\u06d3\u06d5]+")
HEH, AE = "ه", "ە"
_FINAL_HEH = re.compile(r"(?<=[\u0621-\u064a\u0671-\u06d3])ه(?![\u0621-\u064a\u0671-\u06d5\u200c])")
LEGACY_RATIO = 5  # word-final ه per ە above which a text is legacy encoded despite a few ە
MAX_HEH = 6  # ه letters inside one word that are tried (2**6 spellings)
MIN_LEGACY_WORDS = 3  # words the ە reading fixes before the word list calls a text legacy encoded
MIN_LID_WORDS = 3  # shorter lines take the page language
LID_SAMPLE = 4000  # characters of a font's text that ``sorani_rank`` reads


def zimankit_version() -> str:
    try:
        return version("zimankit")
    except PackageNotFoundError:  # pragma: no cover - running from a source tree
        return getattr(zimankit, "__version__", "unknown")


def parse_rules(items: list[str] | str | None, base: dict[str, bool] | None = None) -> dict[str, bool]:
    """``["-initial-r", "+strip-harakat"]`` or ``"-initial-r,+strip-harakat"`` -> rule settings.

    A bare name turns a rule on. Raises ``ValueError`` for an unknown rule.
    """
    rules = dict(base) if base else {name: default for name, (default, _) in RULES.items()}
    if isinstance(items, str):
        items = items.split(",")
    for raw in items or []:
        item = raw.strip()
        if not item:
            continue
        on = not item.startswith("-")
        name = item.lstrip("+-")
        if name not in RULES:
            raise ValueError(f"unknown orthography rule {name!r}; available: {', '.join(RULES)}")
        rules[name] = on
    return rules


@dataclass(slots=True)
class Orthography:
    rules: dict[str, bool] = field(default_factory=lambda: parse_rules(None))
    _medial: dict[str, str] = field(default_factory=dict, repr=False, compare=False)
    _medial_lexicon: Lexicon | None = field(default=None, repr=False, compare=False)

    def _options(self, legacy: bool) -> CkbOrthographyOptions:
        return CkbOrthographyOptions(
            digits="keep",
            kurdish_punctuation=self.rules["punctuation"],
            legacy="yes" if legacy and self.rules["legacy-heh"] else "no",
            fix_initial_r=self.rules["initial-r"],
            add_initial_hamza=self.rules["initial-hamza"],
        )

    def page(self, text: str, lexicon: Lexicon | Callable[[], Lexicon] | None = None) -> tuple[str, dict[str, int]]:
        """Normalize the Central Kurdish lines of one page; other lines are kept as they are.

        ``lexicon`` (or a function that loads it, called only for legacy-encoded pages) settles
        the ه letters inside words of legacy-encoded text (rule ``legacy-heh-medial``).
        Returns the text and the number of lines per language.
        """
        lines = text.split("\n")
        found = [_identify(line) if len(line.split()) >= MIN_LID_WORDS else "" for line in lines]
        page_lang = _commonest(found) or _identify(text)
        # short or undecided lines take the page language
        found = [
            lang or (page_lang if any(ch.isalpha() for ch in line) else "")
            for line, lang in zip(lines, found, strict=True)
        ]
        # legacy detection needs all the Kurdish text of the page, not single lines or words
        kurdish = "\n".join(line for line, lang in zip(lines, found, strict=True) if lang == "ckb")
        legacy = _legacy(kurdish)
        words = None
        if lexicon is not None and self.rules["legacy-heh-medial"] and (legacy or HEH in kurdish):
            words = lexicon() if callable(lexicon) else lexicon
            # some typists wrote ە after letters that do not join and ه after those that do
            legacy = legacy or _legacy_by_words(kurdish, words)
            if not legacy:
                words = None
        options = self._options(legacy)
        langs: dict[str, int] = {}
        out = []
        for line, lang in zip(lines, found, strict=True):
            if lang:
                langs[lang] = langs.get(lang, 0) + 1
            if lang == "ckb":
                line = self.line(line, options)
                if words is not None:
                    line = _LETTERS.sub(lambda m: self._medial_heh(m.group(), words), line)
            out.append(line)
        return "\n".join(out), langs

    def _medial_heh(self, word: str, lexicon: Lexicon) -> str:
        """The spelling of a legacy word with some inner ه read as ە that the word list knows.

        Legacy texts write ە as ه everywhere, but ه is also a letter of its own (هاوڕێ, شاهید), so a
        spelling is only taken from the word list: the commonest listed one, else one whose stem
        zimankit's analyser finds (inflected forms). A listed word, or one no spelling of which is
        known, stays as it is. A word never starts with ە, so the first letter is kept.
        """
        if self._medial_lexicon is not lexicon:
            self._medial, self._medial_lexicon = {}, lexicon
        if word in self._medial:
            return self._medial[word]
        result = word
        if HEH in word[1:] and lexicon.frequency(word) == 0:
            spellings = heh_spellings(word)
            best = max(spellings, key=lexicon.frequency)
            if lexicon.frequency(best) > 0:
                result = best
            else:
                result = next((s for s in spellings if lexicon.recognises(s)), word)
        self._medial[word] = result
        return result

    def line(self, line: str, options: CkbOrthographyOptions | None = None) -> str:
        options = options or self._options(False)
        keep_harakat = not self.rules["strip-harakat"]
        keep_tatweel = not self.rules["strip-tatweel"]
        out = []
        for part in _SPACE.split(line):
            if not part or part.isspace():
                out.append(part)
                continue
            pieces = []
            pos = 0
            for m in _PROTECTED.finditer(part):  # URLs, e-mail addresses and emoji pass through
                pieces.append(_word(part[pos : m.start()], options, keep_harakat, keep_tatweel))
                pieces.append(m.group())
                pos = m.end()
            pieces.append(_word(part[pos:], options, keep_harakat, keep_tatweel))
            out.append("".join(pieces))
        return "".join(out)


def heh_spellings(word: str) -> list[str]:
    """Spellings of a legacy-encoded word with some ه after its first letter read as ە, more ە
    first (the commoner reading in legacy text). Empty past ``MAX_HEH`` such letters. Spellings
    with ەە are left out: Sorani does not write it, and word lists carry such runs from stretched
    or broken text."""
    spots = [i for i, ch in enumerate(word) if ch == HEH and i > 0]
    if len(spots) > MAX_HEH:
        return []
    out = []
    for n in range(len(spots), 0, -1):
        for chosen in combinations(spots, n):
            chars = list(word)
            for i in chosen:
                chars[i] = AE
            spelling = "".join(chars)
            if AE + AE not in spelling:
                out.append(spelling)
    return out


def _legacy(text: str) -> bool:
    """zimankit's legacy detection, which gives up at the first ە; a legacy page often carries a
    few (a heading set later, one font of the page), so many word-final ه also make it legacy."""
    if is_legacy_encoded(text):
        return True
    finals = len(_FINAL_HEH.findall(text))
    return finals >= 3 and finals > LEGACY_RATIO * text.count(AE)


def _legacy_by_words(text: str, lexicon: Lexicon) -> bool:
    """True when more of the words with a ه after their first letter are listed read with ە than
    as written (at least ``MIN_LEGACY_WORDS``)."""
    listed = fixed = 0
    for word in _LETTERS.findall(text):
        if HEH not in word[1:]:
            continue
        if lexicon.frequency(word) > 0:
            listed += 1
        elif any(lexicon.frequency(s) > 0 for s in heh_spellings(word)):
            fixed += 1
    return fixed >= MIN_LEGACY_WORDS and fixed > listed


def _commonest(langs: list[str]) -> str:
    counts: dict[str, int] = {}
    for lang in langs:
        if lang:
            counts[lang] = counts.get(lang, 0) + 1
    return max(counts, key=counts.get) if counts else ""


def _identify(text: str) -> str:
    """zimankit's language ID on the text after the shared Sorani letter mapping, "" when undecided.

    Legacy spellings (ه+ZWNJ for ە, Arabic ك and ي) look Persian or Hawrami to the identifier, so it
    sees the text after the orthography rules (FR-54: identification runs after the legacy fixes).
    URLs and e-mail addresses are left out; they are Latin in every language.
    """
    text = _PROTECTED.sub(" ", text)
    try:
        result = zimankit.identify(normalize(text, CkbOrthographyOptions(digits="keep")))
    except Exception:  # language ID is a gate, never a reason to fail a page
        return ""
    return "" if result.lang in ("und", "", None) else result.lang


def sorani_rank(text: str) -> tuple[bool, float]:
    """How Sorani the text reads as written: (identified as Sorani, zimankit's Sorani score).

    Unlike the gate of the orthography layer, the text is not normalized first: it compares
    readings that differ exactly in the letters normalization would fold (ە and ة, ی and ي).
    """
    try:
        result = zimankit.identify(_PROTECTED.sub(" ", text[:LID_SAMPLE]))
    except Exception:  # a choice between readings, never a reason to fail
        return False, 0.0
    return result.lang == "ckb", float((result.scores or {}).get("ckb", 0.0))


def _word(token: str, options: CkbOrthographyOptions, keep_harakat: bool, keep_tatweel: bool) -> str:
    if not token:
        return ""
    return _normalize_token(
        token,
        options.kurdish_punctuation,
        options.legacy,
        options.fix_initial_r,
        options.add_initial_hamza,
        keep_harakat,
        keep_tatweel,
    )


@lru_cache(maxsize=65536)
def _normalize_token(
    token: str, punct: bool, legacy: str, initial_r: bool, hamza: bool, keep_harakat: bool, keep_tatweel: bool
) -> str:
    options = CkbOrthographyOptions(
        digits="keep", kurdish_punctuation=punct, legacy=legacy, fix_initial_r=initial_r, add_initial_hamza=hamza
    )
    # zimankit trims; keep the token's own edges (a lone ZWNJ or mark must not vanish silently)
    result = normalize(token, options)
    keep = {ch for ch in token if (keep_harakat and ch in HARAKAT) or (keep_tatweel and ch == TATWEEL)}
    if keep:
        result = _restore(token, result, keep)
    return result


def _restore(original: str, normalized: str, keep: set[str]) -> str:
    """Put back the marks zimankit dropped, next to the letters they belonged to."""
    sm = SequenceMatcher(None, original, normalized, autojunk=False)
    out = []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        src = original[i1:i2]
        if op == "equal" or op == "insert":
            out.append(normalized[j1:j2])
        elif op == "replace":
            out.append(normalized[j1:j2])
            out.append("".join(ch for ch in src if ch in keep))
        else:  # delete
            out.append("".join(ch for ch in src if ch in keep))
    return "".join(out)
