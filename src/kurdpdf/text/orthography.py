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
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from functools import lru_cache
from importlib.metadata import PackageNotFoundError, version

import zimankit
from zimankit.shared_utils.normalizer import EMAIL_RE, EMOJI_RE, URL_RE
from zimankit.skills_ckb.orthography import CkbOrthographyOptions, is_legacy_encoded, normalize

TATWEEL = "ـ"
HARAKAT = frozenset(chr(c) for c in range(0x064B, 0x0660)) | {"ٰ"}

# rule name -> (default, what it does). "legacy-heh" is the only rule with an "auto" setting in
# zimankit; here it is on (auto: only for texts zimankit detects as legacy encoded) or off.
RULES: dict[str, tuple[bool, str]] = {
    "punctuation": (True, "Latin , ; ? and the Arabic percent sign to Kurdish punctuation"),
    "legacy-heh": (True, "word-final ه to ە in texts detected as legacy encoded"),
    "initial-r": (True, "word-initial ر to ڕ"),
    "initial-hamza": (True, "ئ before a word-initial vowel"),
    "strip-harakat": (False, "remove Arabic short-vowel marks"),
    "strip-tatweel": (False, "remove tatweel (kashida)"),
}

_PROTECTED = re.compile(f"{URL_RE.pattern}|{EMAIL_RE.pattern}|{EMOJI_RE.pattern}", re.I)
_SPACE = re.compile(r"(\s+)")
MIN_LID_WORDS = 3  # shorter lines take the page language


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

    def _options(self, legacy: bool) -> CkbOrthographyOptions:
        return CkbOrthographyOptions(
            digits="keep",
            kurdish_punctuation=self.rules["punctuation"],
            legacy="yes" if legacy and self.rules["legacy-heh"] else "no",
            fix_initial_r=self.rules["initial-r"],
            add_initial_hamza=self.rules["initial-hamza"],
        )

    def page(self, text: str) -> tuple[str, dict[str, int]]:
        """Normalize the Central Kurdish lines of one page; other lines are kept as they are.

        Returns the text and the number of lines per language.
        """
        lines = text.split("\n")
        found = [_identify(line) if len(line.split()) >= MIN_LID_WORDS else "" for line in lines]
        page_lang = _commonest(found) or _identify(text)
        # legacy detection needs the whole text, not single words
        options = self._options(page_lang == "ckb" and is_legacy_encoded(text))
        langs: dict[str, int] = {}
        out = []
        for line, lang in zip(lines, found, strict=True):
            if not lang and any(ch.isalpha() for ch in line):
                lang = page_lang  # short or undecided lines take the page language
            if lang:
                langs[lang] = langs.get(lang, 0) + 1
            out.append(self.line(line, options) if lang == "ckb" else line)
        return "\n".join(out), langs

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
