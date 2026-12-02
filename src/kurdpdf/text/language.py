"""Languages of lines: the codes KurdPDF uses, the user's choice, and the tags each export writes.

Lines are identified with zimankit (``orthography._identify``), which names languages with ISO 639-3
codes: ``ckb`` Central Kurdish, ``fas`` Persian, ``arb`` Arabic, ``eng`` English, ``kmr`` Kurmanji,
``hac`` Hawrami, ``tur`` Turkish, ``zza`` Zazaki. The JSON export keeps those codes; the document
formats take the BCP 47 tag (``fa``, ``ar``, ``en``), Word and RTF their Office names and LCIDs.

The user's choice (``--language``):

- ``auto`` (default): every line gets the language it is identified as; short lines take the page's.
- ``ckb``, ``fa``, ``ar``: every Arabic-script line is that language (the orthography normalizes
  Sorani lines only, Persian lines take ی ک, Arabic lines stay as written); Latin lines are still
  identified.
- ``off``: no line or block languages are recorded and exports tag the whole text as before
  (Kurdish for right-to-left, English for left-to-right). The orthography still identifies lines
  for itself; force ``ckb`` to normalize every Arabic-script line.
"""

from __future__ import annotations

import re

CHOICES = ("auto", "ckb", "fa", "ar", "off")
_ALIASES = {"ku": "ckb", "sorani": "ckb", "fas": "fa", "per": "fa", "persian": "fa", "farsi": "fa",
            "arb": "ar", "ara": "ar", "arabic": "ar", "kurdish": "ckb", "none": "off"}  # fmt: skip
_ISO3 = {"ckb": "ckb", "fa": "fas", "ar": "arb"}  # forced choice -> zimankit code
_BCP47 = {"fas": "fa", "arb": "ar", "eng": "en", "tur": "tr", "deu": "de", "fra": "fr", "urd": "ur", "pus": "ps"}
_OFFICE = {"ckb": "ku-Arab-IQ", "fa": "fa-IR", "ar": "ar-SA", "en": "en-US", "tr": "tr-TR", "kmr": "ku-Latn-TR"}
_LCID = {"ckb": 1170, "fa": 1065, "ar": 1025, "en": 1033, "tr": 1055}
RTL_TAGS = frozenset({"ckb", "fa", "ar", "hac", "ur", "ps"})  # tags of languages written in Arabic script
ARABIC_SCRIPT = re.compile("[؀-ۿݐ-ݿࢠ-ࣿﭐ-﷿ﹰ-﻿]")


def parse_language(value: str | None) -> str:
    """``"Farsi"`` -> ``"fa"``: one of :data:`CHOICES`. Raises ``ValueError`` for anything else."""
    name = (value or "auto").strip().lower()
    name = _ALIASES.get(name, name)
    if name not in CHOICES:
        raise ValueError(f"unknown language {value!r}; choose one of {', '.join(CHOICES)}")
    return name


def forced_code(choice: str) -> str:
    """The zimankit code every Arabic-script line takes, or "" for ``auto`` and ``off``."""
    return _ISO3.get(choice, "")


def bcp47(code: str) -> str:
    """A line language (zimankit code) as a BCP 47 tag: ``fas`` -> ``fa``; "" stays ""."""
    return _BCP47.get(code, code)


def office_tag(tag: str, rtl: bool) -> str:
    """The language name Word and LibreOffice expect (``fa`` -> ``fa-IR``); Kurdish when unknown."""
    return _OFFICE.get(tag) or (_OFFICE["ckb"] if rtl else tag)


def lcid(tag: str, rtl: bool) -> int:
    """The Windows language ID RTF writes for a tag; Central Kurdish for unknown right-to-left text."""
    return _LCID.get(tag) or (_LCID["ckb"] if rtl else 0)


def commonest(langs: list[str]) -> str:
    """The language most of ``langs`` name, "" when none does; ties go to the first named."""
    counts: dict[str, int] = {}
    for lang in langs:
        if lang:
            counts[lang] = counts.get(lang, 0) + 1
    return max(counts, key=counts.get) if counts else ""
