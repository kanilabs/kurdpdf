"""The orthography layer: zimankit's Sorani normalization behind a faithful wrapper (PRD FR-52, FR-53).

zimankit's ``normalize`` is written for corpora: it removes URLs, e-mail addresses and emoji, drops
harakat and tatweel, and can rewrite digits. Extraction must not lose text, so this wrapper

- keeps digits as written (``digits="keep"``),
- never passes URLs, e-mail addresses, emoji or Arabic word-ligature signs (ﷺ) to zimankit,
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

from .brackets import swap_brackets
from .language import ARABIC_SCRIPT, commonest, forced_code
from .lexicon import Lexicon

TATWEEL = "ـ"
HARAKAT = frozenset(chr(c) for c in range(0x064B, 0x0660)) | {"ٰ"}

# rule name -> (default, what it does). "legacy-heh" is the only rule with an "auto" setting in
# zimankit; here it is on (auto: only for texts zimankit detects as legacy encoded) or off.
RULES: dict[str, tuple[bool, str]] = {
    "punctuation": (True, "Latin , ; ? and the Arabic percent sign to Kurdish punctuation"),
    "legacy-heh": (True, "word-final ه to ە in texts detected as legacy encoded"),
    "legacy-heh-medial": (True, "ه inside a word to ە in legacy-encoded texts, where the word list knows it"),
    "legacy-arabic-letters": (
        True,
        "Arabic stand-ins of the Arabic keyboard (ة ث ض ط ذ ظ ؤ, يَ رِ لَ) to Kurdish letters in pages typed that way",
    ),
    "initial-r": (True, "word-initial ر to ڕ"),
    "initial-hamza": (True, "ئ before a word-initial vowel"),
    "attached-suffix": (
        True,
        "no ئ before a suffix joined to a bracket, quote, hyphen or slash ((ڕوانگە)ەوە, «کورد»ەکان, /-ەکە/)",
    ),
    "arabic-initial": (
        True,
        "words the word list does not know keep an initial ا أ إ آ (Arabic quoted in Kurdish lines)",
    ),
    "arabic-words": (
        True,
        "words with the Arabic article or an inner hamza seat and no Sorani-only letter keep ة, أ, إ and final ه",
    ),
    "final-hamza": (True, "a word-final ء stays ء (ضیاء, شیء, quoted Arabic), not ئ"),
    "persian-letters": (True, "Arabic ي ى ك to Persian ی ک in Persian lines (their ه and ZWNJ stay)"),
    "swap-brackets": (False, "turn ( ) [ ] { } « » round in right-to-left lines (books set them the other way)"),
    "strip-harakat": (False, "remove Arabic short-vowel marks"),
    "strip-tatweel": (False, "remove tatweel (kashida)"),
}

# Arabic word-ligature signs (ﷺ ﷲ ﷻ ﷽): zimankit spells them out, and wrongly (ﷺ as صلی ئالله ...)
_WORD_SIGNS = "[ﷰ-﷿]"
_PROTECTED = re.compile(f"{URL_RE.pattern}|{EMAIL_RE.pattern}|{EMOJI_RE.pattern}|{_WORD_SIGNS}", re.I)
_SPACE = re.compile(r"(\s+)")
_LETTERS = re.compile(r"[\u0621-\u064a\u0671-\u06d3\u06d5]+")
_LETTER = "[\u0621-\u063f\u0641-\u064a\u0671-\u06d3\u06d5]"  # letters without the kashida (U+0640)
_KASHIDA_WORD = re.compile(f"{_LETTER}(?:\u0640*{_LETTER})*")  # a word, stretched or not
HEH, AE = "ه", "ە"
_FINAL_HEH = re.compile(r"(?<=[\u0621-\u064a\u0671-\u06d3])ه(?![\u0621-\u064a\u0671-\u06d5\u200c])")
LEGACY_RATIO = 5  # word-final ه per ە above which a text is legacy encoded despite a few ە
MAX_HEH = 6  # ه letters inside one word that are tried (2**6 spellings)
MIN_LEGACY_WORDS = 3  # words the ە reading fixes before the word list calls a text legacy encoded
# Kurdish typed on an Arabic keyboard before Kurdish layouts: Arabic letters stand in for the
# Kurdish ones, and a mark after a letter for the small v (ێ ڕ ڵ).
STAND_IN_MARKS = {"يَ": "ێ", "ىَ": "ێ", "یَ": "ێ", "رِ": "ڕ", "لَ": "ڵ"}
STAND_IN_LETTERS = str.maketrans("ةثضطذظؤكيى", "ەپچگژڤۆکیی")
_STAND_IN_MARK = re.compile("|".join(STAND_IN_MARKS))
_STAND_IN_LETTER = re.compile("[ثضطذظؤ]")  # letters Sorani does not write
_STAND_IN = re.compile(_STAND_IN_LETTER.pattern + "|" + "|".join(STAND_IN_MARKS))
_STAND_IN_WORD = re.compile(r"[\u0621-\u064a\u0671-\u06d3\u06d5\u064b-\u0652]+")  # letters and their marks
_INNER_TEH = re.compile("ة(?=[\u064b-\u0652]*[\u0621-\u064a\u0671-\u06d3\u06d5])")  # Arabic writes it last
MIN_STAND_IN_WORDS = 3  # words that show the stand-ins before a page is read as typed with them
MIN_EVIDENCE_LETTERS = 3  # shorter words show the stand-ins only with a mark (ثى, ثن of Arabic show nothing)
_HARAKAT = re.compile("[\u064b-\u0652]")
_KURDISH_LETTER = re.compile("[ێۆڕڵەڤپچژگ]")  # letters Arabic does not write
_PERSIAN = str.maketrans("يىك", "ییک")  # Persian writes Farsi yeh and keheh
_SORANI_LETTER = re.compile("[ەێۆڕڵڤ]")  # letters neither Arabic nor Persian writes
_SEAT = re.compile(r"^[^\u0621-\u06ff]*([اأإآ])")  # a word that begins with an alef Kurdish writes as ئا ئە ئی
_SEAT_SPELLING = {"آ": "ئا", "أ": "ئە", "إ": "ئی"}  # zimankit's reading of the Arabic hamza seats
MIN_HAMZA_WORDS = 3  # words a page writes with ئ before its أ إ آ are read as Arabic
# a vowel-initial letter run joined by a hyphen or slash, by a kashida after no letter ((٨)ـەمین, ـێ),
# or by a bracket or quote that closes the word before it, is a suffix written apart from its word;
# a bracket or quote that opens the token cites one ((ەکە)): only ە ێ ۆ there, since Kurdish words
# written without their ئ begin with ا
_BRACKETS = re.escape("()[]{}«»\"'“”‹›")
_RUN = "[\u0621-\u064a\u0671-\u06d3\u06d5\u064b-\u0652\u200c]"  # letters, kashida, marks, ZWNJ
_SUFFIX = re.compile(
    rf"(?<!{_RUN})\u0640+[اەێۆ]{_RUN}*"
    rf"|(?:(?<=[-\u2010\u2011/])|(?<=[^\s{_BRACKETS}][{_BRACKETS}]))[اەێۆ]{_RUN}*"
    rf"|(?<=^[{_BRACKETS}])[ەێۆ]{_RUN}*"
)
_ARTICLE = re.compile(r"^[^\u0621-\u06ff]*ال")  # an Arabic article word keeps its bare alef
# Arabic quoted in Kurdish lines: the article (also after و, and لل before two more letters) or a
# hamza seat inside the word, which Kurdish writes as ئ. Not after ب ف ك (legacy باڵ, فاڵ, کاڵا
# without their v), not after ل ا آ (legacy لأ, لآأ for ڵا: بهلأم, بلأو), not ؤ (the Arabic keyboard's ۆ)
_ARABIC_SIGN = re.compile(r"[ةأإؤ]|(?<!\S)و?ال(?!له)")  # Arabic signs a Persian quote rarely shows
_ARABIC_WORD = re.compile(r"^(?:و?ال|لل..)|[^لاآ][أإ]")
_SHARED_SHAPES = str.maketrans("كيى", "کیی")  # one reading in Arabic and Sorani (``same_reading``)
_WORD_RUN = re.compile("[\u0621-\u065f\u0670-\u06d3\u06d5]+")  # letters, marks, kashida
HAMZA = "\u0621"
# a \u0621 that ends a word (only marks after it): Sorani never ends a word with \u0626, Arabic often with \u0621
_FINAL_HAMZA = re.compile("\u0621(?=[\u064b-\u0652\u0670]*(?![\u0621-\u064a\u0671-\u06d3\u06d5\u0640]))")
_HOLD = "\ue000"  # stands for a held \u0621 while zimankit reads the word; it passes through unchanged
MIN_LID_WORDS = 3  # shorter lines take the page language
ARABIC_LANGS = frozenset({"ckb", "fas", "arb", "hac", "urd", "pus"})  # languages zimankit names in Arabic script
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
    language: str = "auto"  # auto, off, or ckb / fa / ar for every Arabic-script line (``text.language``)
    _medial: dict[str, str] = field(default_factory=dict, repr=False, compare=False)
    _medial_lexicon: Lexicon | None = field(default=None, repr=False, compare=False)
    _known: dict[str, bool] = field(default_factory=dict, repr=False, compare=False)
    _known_lexicon: Lexicon | None = field(default=None, repr=False, compare=False)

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

        ``lexicon`` (or a function that loads it, called only for legacy-encoded pages and pages
        with words that begin with an alef) settles the ه letters inside words of legacy-encoded
        text (rule ``legacy-heh-medial``) and which alef words are Arabic (rule ``arabic-initial``).
        Returns the text and the number of lines per language.
        """
        text, found = self.page_lines(text, lexicon)
        langs: dict[str, int] = {}
        for lang in found:
            if lang:
                langs[lang] = langs.get(lang, 0) + 1
        return text, langs

    def page_lines(self, text: str, lexicon: Lexicon | Callable[[], Lexicon] | None = None) -> tuple[str, list[str]]:
        """Like :meth:`page`, but returns each line's language (zimankit code, "" without letters)."""
        text, found = self._detect(text, lexicon)
        lines = text.split("\n")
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
        arabic = self._arabic_words(kurdish, words if words is not None else lexicon)
        out = []
        for line, lang in zip(lines, found, strict=True):
            if lang == "ckb":
                line = self.line(line, options, arabic)
                if words is not None:
                    line = _KASHIDA_WORD.sub(lambda m: self._medial_kashida(m.group(), words), line)
            elif lang == "fas" and self.rules["persian-letters"]:
                line = line.translate(_PERSIAN)
            out.append(line)
        text = "\n".join(out)
        if self.rules["swap-brackets"]:
            text = swap_brackets(text)
        return text, found

    def languages(self, text: str, lexicon: Lexicon | Callable[[], Lexicon] | None = None) -> list[str]:
        """Each line's language as :meth:`page_lines` decides it, without normalizing anything."""
        return self._detect(text, lexicon)[1]

    def _detect(self, text: str, lexicon: Lexicon | Callable[[], Lexicon] | None) -> tuple[str, list[str]]:
        """The page with the Arabic-keyboard stand-ins read (when Kurdish may be on it) and its line
        languages. A forced language (``self.language``) is every Arabic-script line's; Latin lines
        and an ``auto`` page are identified, and short or undecided lines take the page language."""
        forced = forced_code(self.language)
        if self.rules["legacy-arabic-letters"] and forced in ("", "ckb"):
            text = self._stand_ins(text, lexicon)
        lines = text.split("\n")
        found = [
            forced
            if forced and ARABIC_SCRIPT.search(line)
            else _identify(line)
            if len(line.split()) >= MIN_LID_WORDS
            else ""
            for line in lines
        ]
        if not forced:
            found = _not_sorani(found, lines)
        # short or undecided lines take the page language of their script
        arabic = [bool(ARABIC_SCRIPT.search(line)) for line in lines]
        lettered = [any(ch.isalpha() for ch in line) for line in lines]
        page_lang = {}
        for script in (True, False):
            mine = [i for i, a in enumerate(arabic) if a == script and lettered[i]]
            lang = commonest([found[i] for i in mine if (found[i] in ARABIC_LANGS) == script])
            if not lang and any(not found[i] for i in mine):
                guess = _identify("\n".join(lines[i] for i in mine))
                lang = guess if (guess in ARABIC_LANGS) == script else ""
            page_lang[script] = forced if script and forced else lang
        found = [lang or (page_lang[a] if has else "") for lang, a, has in zip(found, arabic, lettered, strict=True)]
        return text, found

    def _stand_ins(self, text: str, lexicon: Lexicon | Callable[[], Lexicon] | None) -> str:
        """Kurdish letters for the Arabic stand-ins of a page typed on an Arabic keyboard.

        The same letters are Arabic in quoted Arabic, so a word changes only when the page shows
        the stand-ins (``MIN_STAND_IN_WORDS`` words with ة inside, or that the word list knows only
        with Kurdish letters, more than it knows as written) and the word itself does: an inner ة,
        which Arabic never writes, or a Kurdish spelling the word list knows where the written one
        is unknown (only words whose letters change count towards the page, and shorter words than
        ``MIN_EVIDENCE_LETTERS`` only with a mark sequence or a Kurdish letter). The word list ignores marks, so a word
        whose mark reads as the small v (کیَ for کێ) is known both ways; on such a page it changes
        when the Kurdish spelling is known.

        A word that already holds a letter only Sorani writes (ە ێ ۆ ڕ ڵ ڤ: پاریَزراوە in a footer)
        is Kurdish whatever the page, so it follows the same word rules on pages that do not show
        the stand-ins.
        """
        inner = {w for w in _STAND_IN_WORD.findall(text) if _INNER_TEH.search(w)}
        if not inner and not _STAND_IN.search(text):
            return text
        words = lexicon() if callable(lexicon) else lexicon
        fixed: set[str] = set()
        marks: set[str] = set()
        listed = 0
        if words is not None:
            for w in set(_STAND_IN_WORD.findall(text)) - inner:
                if not _STAND_IN.search(w):
                    continue
                written = self._recognises(w, words)
                kurdish = self._recognises(stand_in_spelling(w), words)
                if kurdish and not written:
                    fixed.add(w)
                elif kurdish and _STAND_IN_MARK.search(w):
                    marks.add(w)  # no evidence either way
                elif written and _STAND_IN_LETTER.search(w):
                    listed += 1
        change = inner | fixed | marks
        shown = len(inner) + sum(1 for w in fixed if _evidence(w))
        if shown < MIN_STAND_IN_WORDS or shown <= listed:
            change = {w for w in change if _SORANI_LETTER.search(w)}  # Kurdish on any page
            if not change:
                return text
        return _STAND_IN_WORD.sub(lambda m: stand_in_spelling(m.group()) if m.group() in change else m.group(), text)

    def _arabic_words(self, kurdish: str, lexicon: Lexicon | Callable[[], Lexicon] | None) -> frozenset[str]:
        """Words of the Kurdish lines that begin with an alef and read as Arabic (rule
        ``arabic-initial``): ابن, أبو, احمد of Arabic quoted in Kurdish text keep their alef instead
        of reading as ئابن, ئەبو, ئاحمد. A word is Arabic when the word list does not know it, or,
        for a hamza seat (أ إ آ), when the page writes ئ itself at the start of ``MIN_HAMZA_WORDS``
        words: its typist had ئ, so أو is Arabic, not ئەو. A word with a letter Arabic does not
        write (ە ێ ۆ ڕ ڵ ڤ پ چ ژ گ) is Kurdish. Without a word list nothing is kept."""
        if lexicon is None or not self.rules["arabic-initial"]:
            return frozenset()
        found = _STAND_IN_WORD.findall(kurdish)
        candidates = {w for w in found if w[0] in "اأإآ" and not _KURDISH_LETTER.search(w)}
        if not candidates:
            return frozenset()
        hamza = sum(1 for w in found if w[0] == "ئ") >= MIN_HAMZA_WORDS
        words = lexicon() if callable(lexicon) else lexicon
        return frozenset(
            w for w in candidates if (hamza and w[0] != "ا") or not self._recognises(_HARAKAT.sub("", w), words)
        )

    def _recognises(self, word: str, lexicon: Lexicon) -> bool:
        if self._known_lexicon is not lexicon:
            self._known, self._known_lexicon = {}, lexicon
        if word not in self._known:
            self._known[word] = lexicon.recognises(word)
        return self._known[word]

    def _medial_kashida(self, word: str, lexicon: Lexicon) -> str:
        """``_medial_heh`` for a word that may be stretched with kashida (دهکـهن): the word list is
        asked without it, and the kashida stays where it was."""
        bare = word.replace(TATWEEL, "")
        fixed = self._medial_heh(bare, lexicon)
        if bare == word or fixed == bare or len(fixed) != len(bare):
            return fixed if bare == word else word
        letters = iter(fixed)
        return "".join(ch if ch == TATWEEL else next(letters) for ch in word)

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
            spellings = heh_spellings(word)  # empty when every spelling has ەە, or past MAX_HEH
            best = max(spellings, key=lexicon.frequency, default=word)
            if lexicon.frequency(best) > 0:
                result = best
            else:
                result = next((s for s in spellings if lexicon.recognises(s)), word)
        self._medial[word] = result
        return result

    def line(
        self, line: str, options: CkbOrthographyOptions | None = None, arabic: frozenset[str] = frozenset()
    ) -> str:
        """Normalize one line; words in ``arabic`` keep their initial alef (``_arabic_words``)."""
        options = options or self._options(False)
        keep_harakat = not self.rules["strip-harakat"]
        keep_tatweel = not self.rules["strip-tatweel"]
        suffix = self.rules["attached-suffix"]
        quoted = self.rules["arabic-words"]
        hamza = self.rules["final-hamza"]
        out = []
        for part in _SPACE.split(line):
            if not part or part.isspace():
                out.append(part)
                continue
            if hamza and HAMZA in part and _HOLD not in part:
                # zimankit writes every ء as ئ; a word-final one is Arabic (ضیاء), so it is held out
                held = _FINAL_HAMZA.sub(_HOLD, part)
                if held != part:
                    out.append(self.line(held, options, arabic).replace(_HOLD, HAMZA))
                    continue
            if quoted and _arabic_word(part):
                out.append(_as_written(part, options, keep_harakat, keep_tatweel))
                continue
            if quoted and suffix and options.add_initial_hamza and (found := list(_SUFFIX.finditer(part))):
                head = part[: found[0].start()]
                if _arabic_word(head):  # (أساطیر الأولین)ە: an Arabic word before a Kurdish suffix
                    out.append(_as_written(head, options, keep_harakat, keep_tatweel))
                    out.append(_suffixed_token(part, found, options, keep_harakat, keep_tatweel, arabic, len(head)))
                    continue
            pieces = []
            pos = 0
            for m in _PROTECTED.finditer(part):  # URLs, e-mail addresses and emoji pass through
                pieces.append(_word(part[pos : m.start()], options, keep_harakat, keep_tatweel, arabic, suffix))
                pieces.append(m.group())
                pos = m.end()
            pieces.append(_word(part[pos:], options, keep_harakat, keep_tatweel, arabic, suffix))
            out.append("".join(pieces))
        return "".join(out)


def _evidence(word: str) -> bool:
    """A word the word list knows only in its Kurdish spelling shows the stand-ins when a letter
    changes (not only a mark: Arabic writes يَ, رِ, لَ) and it is long enough to tell, a mark
    changes too or it holds a letter only Kurdish writes (ذيَ or ذێ for ژێ; ثى and ثن of Arabic
    chains of narrators are none of these)."""
    if not (_STAND_IN_LETTER.search(word) or "ة" in word):
        return False
    if len(_HARAKAT.sub("", word)) >= MIN_EVIDENCE_LETTERS:
        return True
    return bool(_STAND_IN_MARK.search(word) or _KURDISH_LETTER.search(word))


def stand_in_spelling(word: str) -> str:
    """``word`` with the Arabic-keyboard stand-ins read as the Kurdish letters (بةرضاو -> بەرچاو)."""
    return _STAND_IN_MARK.sub(lambda m: STAND_IN_MARKS[m.group()], word).translate(STAND_IN_LETTERS)


@lru_cache(maxsize=1024)
def same_reading(options: tuple[str, ...]) -> bool:
    """zimankit spells every option alike (ك/ک, ي/ی, ۲/٢): choosing among them changes no reading."""
    plain = CkbOrthographyOptions(legacy="no", fix_initial_r=False, add_initial_hamza=False)
    return len({normalize(o, plain) for o in options}) == 1


def heh_spellings(word: str) -> list[str]:
    """Spellings of a legacy-encoded word with some ه after its first letter read as ە, more ە
    first (the commoner reading in legacy text). Empty past ``MAX_HEH`` such letters. Spellings
    with ەە are left out: Sorani does not write it, and word lists carry such runs from stretched
    or broken text. ة counts as ە there, since word lists fold it into ە."""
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
            if AE + AE not in spelling.replace("ة", AE):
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


def _not_sorani(found: list[str], lines: list[str]) -> list[str]:
    """Line languages with Persian lines that read as Sorani only after the letter mapping put back.

    Identification runs on normalized text, where Persian ه+ZWNJ+ی (نوشته‌ی) becomes Sorani ەی. A
    line identified as Sorani that holds no letter only Sorani writes and as written reads as Persian
    is Persian when the page's other lines are mostly Persian (KURDISH.pdf, a Persian book) or when
    its Sorani lines are not legacy encoded (they write ە, so a Sorani line without any Sorani-only
    letter is unlikely: a Persian quote in a Kurdish book) and it shows no Arabic sign (ة أ إ ؤ, an
    article word: zimankit scores Arabic quotes such as أبو داود في سننه Persian too); on a
    legacy-encoded page it stays Sorani.
    Lines that read as Arabic as written are left alone:
    Kurdish typed on an Arabic keyboard (ة ث for ە پ) does (032, 052). A line identified as Hawrami
    without those letters (Hawrami writes them too) is Persian on a page whose other lines are.
    """
    doubtful = set()
    for i, (line, lang) in enumerate(zip(lines, found, strict=True)):
        if lang in ("ckb", "hac") and not _SORANI_LETTER.search(line):
            if lang == "hac" or _identify_written(line) == "fas":
                doubtful.add(i)
    if not doubtful:
        return found
    others = [lang for i, lang in enumerate(found) if lang and i not in doubtful]
    if not others:
        return found
    if max(set(others), key=others.count) == "fas" and others.count("ckb") < others.count("fas"):
        return ["fas" if i in doubtful else lang for i, lang in enumerate(found)]
    sorani = [line for i, line in enumerate(lines) if found[i] == "ckb" and i not in doubtful]
    if not sorani or _legacy("\n".join(sorani)):
        return found
    # a Kurdish page that writes ە: Persian quotes, but not Arabic ones zimankit also scores Persian
    quote = {i for i in doubtful if found[i] == "ckb" and not _ARABIC_SIGN.search(lines[i])}
    return ["fas" if i in quote else lang for i, lang in enumerate(found)]


def _identify_written(text: str) -> str:
    """zimankit's language ID on the text as written, "" when undecided."""
    try:
        result = zimankit.identify(_PROTECTED.sub(" ", text))
    except Exception:  # a gate, never a reason to fail a page
        return ""
    return "" if result.lang in ("und", "", None) else result.lang


def _identify(text: str) -> str:
    """zimankit's language ID on the text after the shared Sorani letter mapping, "" when undecided.

    Legacy spellings (ه+ZWNJ for ە, Arabic ك and ي) look Persian or Hawrami to the identifier, so it
    sees the text after the orthography rules (FR-54: identification runs after the legacy fixes).
    URLs and e-mail addresses are left out; they are Latin in every language.
    """
    text = _PROTECTED.sub(" ", text)
    try:
        result = zimankit.identify(normalize(_INNER_TATWEEL.sub("", text), CkbOrthographyOptions(digits="keep")))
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


def _arabic_word(token: str) -> bool:
    """An Arabic word quoted in a Kurdish line (rule ``arabic-words``): it holds no letter Arabic does
    not write, and a letter run begins with the article (السنة, والجماعة, للأغنسطس) or has a hamza
    seat after a letter other than ل ا آ (رأس, فإذا, وأشهد), which Kurdish writes as ئ."""
    if _KURDISH_LETTER.search(token) or _PROTECTED.search(token):
        return False
    return any(_ARABIC_WORD.search(_HARAKAT.sub("", run)) for run in _WORD_RUN.findall(token))


def _as_written(token: str, options: CkbOrthographyOptions, keep_harakat: bool, keep_tatweel: bool) -> str:
    """An Arabic word keeps its letters (ة is not ە, إ not ئ, final ه not ە); ك ي ى take the Sorani
    shapes they share a reading with (ک ی), as everywhere in the text layer. Only the punctuation
    around them follows the rules, and harakat or kashida go when their strip rules are on."""
    out, pos = [], 0
    for m in _WORD_RUN.finditer(token):
        if m.start() > pos:
            out.append(_punctuation(token[pos : m.start()], options))
        run = m.group().translate(_SHARED_SHAPES)
        if not keep_harakat:
            run = "".join(ch for ch in run if ch not in HARAKAT)
        if not keep_tatweel:
            run = run.replace(TATWEEL, "")
        out.append(run)
        pos = m.end()
    if pos < len(token):
        out.append(_punctuation(token[pos:], options))
    return "".join(out)


def _punctuation(text: str, options: CkbOrthographyOptions) -> str:
    return _normalize_token(text, options.kurdish_punctuation, "no", False, False, True, True) or text


def _word(
    token: str,
    options: CkbOrthographyOptions,
    keep_harakat: bool,
    keep_tatweel: bool,
    arabic: frozenset[str] = frozenset(),
    suffix: bool = False,
) -> str:
    if not token:
        return ""
    letters = _STAND_IN_WORD.search(token.replace(_HOLD, HAMZA))  # a held final ء is part of the word
    if arabic and letters and letters.group() in arabic and _SEAT.match(token):
        return _arabic_token(token, options, keep_harakat, keep_tatweel)
    if suffix and options.add_initial_hamza and (found := list(_SUFFIX.finditer(token))):
        return _suffixed_token(token, found, options, keep_harakat, keep_tatweel, arabic)
    return _normalize_token(
        token,
        options.kurdish_punctuation,
        options.legacy,
        options.fix_initial_r,
        options.add_initial_hamza and not _ARTICLE.match(token),  # الله, القرآن in Kurdish text
        keep_harakat,
        keep_tatweel,
    )


def _suffixed_token(
    token: str,
    found: list[re.Match],
    options: CkbOrthographyOptions,
    keep_harakat: bool,
    keep_tatweel: bool,
    arabic: frozenset[str],
    start: int = 0,
) -> str:
    """A token holding suffixes written apart from their word ((ڕوانگە)ەوە): the suffixes are
    normalized without the initial ئ, the rest of the token as usual (from ``start`` on)."""
    out, pos = [], start
    for m in found:
        if m.start() > pos:
            out.append(_word(token[pos : m.start()], options, keep_harakat, keep_tatweel, arabic))
        out.append(
            _normalize_token(
                m.group(),
                options.kurdish_punctuation,
                options.legacy,
                options.fix_initial_r,
                False,
                keep_harakat,
                keep_tatweel,
            )
        )
        pos = m.end()
    if pos < len(token):
        out.append(_word(token[pos:], options, keep_harakat, keep_tatweel, arabic))
    return "".join(out)


def _arabic_token(token: str, options: CkbOrthographyOptions, keep_harakat: bool, keep_tatweel: bool) -> str:
    """A word the word list does not know that begins with an alef: no ئ is added, and an Arabic
    hamza seat (أ إ آ) zimankit spells ئە ئی ئا is put back as written."""
    seat = _SEAT.match(token)
    result = _normalize_token(
        token, options.kurdish_punctuation, options.legacy, options.fix_initial_r, False, keep_harakat, keep_tatweel
    )
    spelled = _SEAT_SPELLING.get(seat.group(1))
    lead = seat.start(1)  # leading punctuation is not changed by the letter rules
    if spelled and result[lead : lead + len(spelled)] == spelled:
        result = result[:lead] + seat.group(1) + result[lead + len(spelled) :]
    return result


@lru_cache(maxsize=65536)
def _normalize_token(
    token: str, punct: bool, legacy: str, initial_r: bool, hamza: bool, keep_harakat: bool, keep_tatweel: bool
) -> str:
    options = CkbOrthographyOptions(
        digits="keep", kurdish_punctuation=punct, legacy=legacy, fix_initial_r=initial_r, add_initial_hamza=hamza
    )
    # the v drawn on a لا ligature comes after its alef, which never carries one: it is ڵا
    token = token.replace("لا" + SMALL_V, "ل" + SMALL_V + "ا")
    # zimankit trims; keep the token's own edges (a lone ZWNJ or mark must not vanish silently)
    # zimankit drops a kashida but reads the letters on both sides of it as apart, so legacy بــه kept
    # its ه; the kashida is taken out first and put back by _restore
    result = normalize(_INNER_TATWEEL.sub("", token), options)
    keep = {ch for ch in token if (keep_harakat and ch in HARAKAT) or (keep_tatweel and ch == TATWEEL)}
    if keep:
        result = _restore(token, result, keep)
    return result


_INNER_TATWEEL = re.compile(f"(?<={_LETTER[:-1]}\u064b-\u0652])\u0640+(?={_LETTER})")  # between letters
SMALL_V = "\u065a"  # zimankit composes ل ی و ر with it into ڵ ێ ۆ ڕ
V_LETTERS = frozenset("ڵێۆڕ")


def _restore(original: str, normalized: str, keep: set[str]) -> str:
    """Put back the marks zimankit dropped, next to the letters they belonged to.

    A small v that zimankit composed into its letter (لٚ to ڵ) is in the letter, not dropped.
    """
    sm = SequenceMatcher(None, original, normalized, autojunk=False)
    out = []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        src = original[i1:i2]
        if op == "equal" or op == "insert":
            out.append(normalized[j1:j2])
        elif op == "replace":
            made = sum(ch in V_LETTERS for ch in normalized[j1:j2]) - sum(ch in V_LETTERS for ch in src)
            # marks before the span's first letter belong to the letter before it (مَّة to مَّە)
            first = next((i for i, ch in enumerate(src) if ch not in keep and ch != SMALL_V), len(src))
            lead, marks = [], []
            for i, ch in enumerate(src):
                if ch == SMALL_V and made > 0:
                    made -= 1
                elif ch in keep:
                    (lead if i < first else marks).append(ch)
            out.append("".join(lead))
            out.append(normalized[j1:j2])
            out.append("".join(marks))
        else:  # delete
            out.append("".join(ch for ch in src if ch in keep))
    return "".join(out)
