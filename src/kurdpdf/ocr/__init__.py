"""OCR behind a provider interface (FR-60 to FR-65). Tesseract is the first provider.

A provider takes an image and returns words with pixel boxes and confidences. This package turns
them into lines in PDF coordinates; ``extract.py`` decides which pages and regions need OCR.
"""

from __future__ import annotations

import os
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from PIL import Image

from ..layout.order import MIRROR

# Model names tried in this order when the language is "auto". Arabic and Persian models do not
# know ڕ ڵ ۆ ێ ە; they are a fallback and say so in a warning.
KURDISH_MODELS = ("ckb", "ckbLayer", "kur_ara")
FALLBACK_MODELS = ("ara", "fas")
LATIN_MODELS = ("kmr", "eng")  # re-read weak lines of a page read with an Arabic-script model


class OcrError(RuntimeError):
    """Tesseract or its language data is missing or failed; the message says how to install it."""


@dataclass(slots=True)
class OcrWord:
    text: str
    bbox: tuple[int, int, int, int]  # pixels: left, top, right, bottom
    confidence: float  # 0 to 1
    line: tuple[int, ...] = ()  # provider's line id (block, paragraph, line)


@dataclass(slots=True)
class OcrLine:
    text: str  # logical order
    bbox: tuple[float, float, float, float]  # PDF points
    confidence: float
    rtl: bool
    words: list[OcrWord] = field(default_factory=list)


class Provider(Protocol):
    name: str
    version: str
    lang: str

    def recognize(self, image: Image.Image, psm: int = 3) -> list[OcrWord]: ...


def _rtl(text: str) -> bool:
    r = sum(unicodedata.bidirectional(c) in ("R", "AL") for c in text)
    return r > 0 and r >= sum(unicodedata.bidirectional(c) == "L" for c in text)


def fix_mirrored(text: str) -> str:
    """Tesseract writes the bracket it sees; in right-to-left text the logical bracket is the mirror."""
    return "".join(MIRROR.get(c, c) for c in text)


def to_lines(
    words: list[OcrWord], scale: float, offset: tuple[float, float] = (0.0, 0.0), pad: float = 0.0
) -> list[OcrLine]:
    """Group words by the provider's line ids. Pixel boxes become PDF points: ``pad`` pixels of added
    border are taken off, then ``scale`` (72 / dpi) is applied and ``offset`` (the region's corner) added."""
    groups: dict[tuple[int, ...], list[OcrWord]] = {}
    for w in words:
        groups.setdefault(w.line, []).append(w)
    lines = []
    for ws in groups.values():
        text = " ".join(w.text for w in ws)
        rtl = _rtl(text)
        if rtl:
            text = fix_mirrored(text)
        x0, y0 = min(w.bbox[0] for w in ws), min(w.bbox[1] for w in ws)
        x1, y1 = max(w.bbox[2] for w in ws), max(w.bbox[3] for w in ws)
        chars = sum(len(w.text) for w in ws)
        conf = sum(w.confidence * len(w.text) for w in ws) / chars if chars else 0.0
        ox, oy = offset
        box = (ox + (x0 - pad) * scale, oy + (y0 - pad) * scale, ox + (x1 - pad) * scale, oy + (y1 - pad) * scale)
        lines.append(
            OcrLine(text=text, bbox=tuple(round(v, 2) for v in box), confidence=round(conf, 4), rtl=rtl, words=ws)
        )
    lines.sort(key=lambda ln: (ln.bbox[1] + ln.bbox[3]) / 2)
    return lines


def default_tessdata() -> Path | None:
    """``$KURDPDF_TESSDATA``, else ``<user data>/tessdata`` when it exists, else Tesseract's own."""
    from ..config import user_data_dir

    env = os.environ.get("KURDPDF_TESSDATA")
    if env:
        return Path(env)
    mine = user_data_dir() / "tessdata"
    return mine if mine.is_dir() else None


def provider(lang: str = "auto", tessdata: str | Path | None = None) -> tuple[Provider, str | None]:
    """A Tesseract provider and, when no Kurdish model was found, a note saying a fallback is used."""
    from .tesseract import INSTALL, Tesseract, list_languages

    tessdata = tessdata or default_tessdata()
    if lang != "auto":
        return Tesseract(lang, tessdata), None
    langs = list_languages(tessdata)
    for name in KURDISH_MODELS:
        if name in langs:
            return Tesseract(name, tessdata), None
    for name in FALLBACK_MODELS:
        if name in langs:
            return Tesseract(name, tessdata), (
                f"no Central Kurdish OCR model found; the {name} model is used, so ڕ ڵ ۆ ێ ە and other "
                "Kurdish letters may come out wrong. Put ckb.traineddata in the tessdata folder"
            )
    raise OcrError(f"Tesseract has no Kurdish, Arabic or Persian model; {INSTALL}")


def latin_provider(tessdata: str | Path | None = None) -> Provider | None:
    """A Tesseract provider for Latin-script lines (Kurmanji, else English), None when there is none."""
    from .tesseract import Tesseract, list_languages

    tessdata = tessdata or default_tessdata()
    langs = list_languages(tessdata)
    for name in LATIN_MODELS:
        if name in langs:
            return Tesseract(name, tessdata)
    return None
