"""Running a provider on a whole page or on single lines of a page (FR-60, FR-64).

Pages are rendered with PyMuPDF. A scanned page is rendered at the resolution of its largest image,
so the preprocessing chain sees the pixels the scan has; other pages are rendered at 300 dpi.
"""

from __future__ import annotations

import math
import unicodedata
from dataclasses import replace

import pymupdf
from PIL import Image

from ..model import OcrInfo
from . import OcrLine, OcrWord, Provider, fix_mirrored, to_lines
from .preprocess import apply

RENDER_DPI = 300
MIN_DPI, MAX_DPI = 100, 400  # scan resolutions outside this range are clamped
REGION_PAD = 2.0  # points added around a line before it is cropped
PAGE_PSM = 3  # automatic page segmentation
LINE_PSM = 7  # the image is one text line
LATIN_RETRY = 0.6  # lines read below this confidence are read again with the Latin model
LATIN_MARGIN = 0.1  # the Latin reading must be this much more confident to replace the line
LATIN_SHARE = 0.8  # and this share of its letters must be Latin
LATIN_MIN = 0.6  # and at least this confident (junk read from Kurdish text scored 0.3-0.4)
OVERLAP = 0.3  # share of the narrower word's span two readings' words must share to cover one region


def render(page: pymupdf.Page, dpi: float) -> Image.Image:
    pix = page.get_pixmap(dpi=round(dpi), colorspace=pymupdf.csRGB, alpha=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def scan_dpi(page: pymupdf.Page) -> float:
    """Resolution of the largest image on the page (rotation does not matter), or 300 when none."""
    best, dpi = 0.0, float(RENDER_DPI)
    for info in page.get_image_info():
        r = pymupdf.Rect(info["bbox"])
        area = abs(r)
        if area > best and info.get("width") and info.get("height"):
            best, dpi = area, 72 * math.sqrt(info["width"] * info["height"] / area)
    return max(MIN_DPI, min(MAX_DPI, dpi))


def info(provider: Provider, chain: tuple[str, ...], lines: list[OcrLine], regions: int) -> OcrInfo:
    chars = sum(len(ln.text) for ln in lines)
    conf = sum(ln.confidence * len(ln.text) for ln in lines) / chars if chars else 0.0
    raw = "\n".join(" ".join(w.text for w in ln.words) for ln in lines)
    tessdata, model_sha256 = getattr(provider, "data", ("", ""))
    return OcrInfo(
        provider=f"{provider.name} {provider.version}",
        model=provider.lang,
        confidence=round(conf, 4),
        lines=len(lines),
        regions=regions,
        preprocessing=",".join(chain) or "none",
        raw=raw,
        tessdata=tessdata,
        model_sha256=model_sha256,
    )


def read_page(
    provider: Provider, page: pymupdf.Page, chain: tuple[str, ...], latin: Provider | None = None
) -> tuple[list[OcrLine], OcrInfo]:
    """OCR of the whole page; lines in PDF points, top to bottom.

    With ``latin``, lines the page model read with low confidence are read again with it and take
    its reading when that is clearly more confident and Latin (:func:`retry_latin`).
    """
    dpi = scan_dpi(page)
    img, dpi, pad = apply(render(page, dpi), chain, dpi)
    lines = [ln for ln in to_lines(provider.recognize(img, PAGE_PSM), 72 / dpi, pad=pad) if ln.text]
    switched = retry_latin(latin, page, lines, chain) if latin is not None else 0
    record = info(provider, chain, lines, 0)
    if switched:
        record.latin_model, record.latin_lines = latin.lang, switched
        extra = getattr(latin, "data", ("", ""))[1]
        if record.model_sha256 and extra:
            record.model_sha256 += "+" + extra
    return lines, record


def _latin_share(text: str) -> float:
    letters = [c for c in text if c.isalpha()]
    return sum(unicodedata.name(c, "").startswith("LATIN") for c in letters) / len(letters) if letters else 0.0


def _spans(words: list[OcrWord]) -> list[tuple[float, float]]:
    """Each word's horizontal span as a share of its reading's extent: line crops and the page render
    differ in scale and offset, but both readings cover the same line."""
    x0 = min(w.bbox[0] for w in words)
    width = max(w.bbox[2] for w in words) - x0 or 1
    return [((w.bbox[0] - x0) / width, (w.bbox[2] - x0) / width) for w in words]


def _conf(words: list[OcrWord]) -> float:
    chars = sum(len(w.text) for w in words)
    return sum(w.confidence * len(w.text) for w in words) / chars if chars else 0.0


def _latin_wins(latin: list[OcrWord], page: list[OcrWord]) -> bool:
    text = " ".join(w.text for w in latin)
    if _latin_share(text) < LATIN_SHARE and any(c.isalpha() for c in text):
        return False
    conf = _conf(latin)
    return conf >= LATIN_MIN and (not page or conf >= _conf(page) + LATIN_MARGIN)


def merge_latin(line: OcrLine, alt: OcrLine) -> OcrLine | None:
    """The line with the regions where the Latin reading ``alt`` is clearly better taken from it, or
    None when the page model's reading stays whole.

    The words of both readings that overlap make a region; in each, the Latin words win when they are
    :data:`LATIN_MARGIN` more confident, at least :data:`LATIN_MIN`, and :data:`LATIN_SHARE` Latin
    letters. A line where every region goes Latin is the Latin line; a mixed line (an etymology with
    a Kurdish gloss) keeps its Kurdish words and reads right to left, each Latin run left to right.
    """
    ks, ls = [w for w in line.words if w.text], [w for w in alt.words if w.text]
    if not ls:
        return None
    if not ks:
        return replace(alt, rtl=False) if _latin_wins(ls, []) else None
    kspan, lspan = _spans(ks), _spans(ls)
    parent = list(range(len(ks) + len(ls)))  # union-find over page words, then Latin words

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, (a0, a1) in enumerate(kspan):
        for j, (b0, b1) in enumerate(lspan):
            shared = min(a1, b1) - max(a0, b0)
            if shared > 0 and shared >= OVERLAP * min(a1 - a0, b1 - b0):
                parent[find(i)] = find(len(ks) + j)
    regions: dict[int, tuple[list[int], list[int]]] = {}
    for i in range(len(ks)):
        regions.setdefault(find(i), ([], []))[0].append(i)
    for j in range(len(ls)):
        regions.setdefault(find(len(ks) + j), ([], []))[1].append(j)
    chosen = []  # (centre, latin?, words)
    for ki, li in regions.values():
        kw, lw = [ks[i] for i in ki], [ls[j] for j in li]
        if lw and _latin_wins(lw, kw):
            centre = sum(lspan[j][0] + lspan[j][1] for j in li) / (2 * len(li))
            chosen.append((centre, True, sorted(lw, key=lambda w: w.bbox[0])))
        elif kw:
            centre = sum(kspan[i][0] + kspan[i][1] for i in ki) / (2 * len(ki))
            chosen.append((centre, False, sorted(kw, key=lambda w: -w.bbox[0])))
    if not any(latin for _, latin, _ in chosen):
        return None
    if all(latin for _, latin, _ in chosen):
        return replace(alt, rtl=False)
    parts: list[str] = []
    run: list[tuple[float, list[OcrWord]]] = []  # Latin regions read left to right inside the line
    for centre, latin, words in sorted(chosen, key=lambda c: -c[0]):
        if latin:
            run.append((centre, words))
            continue
        if run:
            parts += [w.text for _, ws in sorted(run, key=lambda r: r[0]) for w in ws]
            run = []
        parts += [fix_mirrored(w.text) for w in words]
    parts += [w.text for _, ws in sorted(run, key=lambda r: r[0]) for w in ws]
    words = [w for _, _, ws in chosen for w in ws]
    return OcrLine(text=" ".join(parts), bbox=line.bbox, confidence=round(_conf(words), 4), rtl=True, words=words)


def retry_latin(latin: Provider, page: pymupdf.Page, lines: list[OcrLine], chain: tuple[str, ...]) -> int:
    """Reads lines under :data:`LATIN_RETRY` confidence again with the Latin model and takes the
    regions where its reading is clearly better (:func:`merge_latin`): a folio ``20`` the Kurdish model
    read ``٨ا١[``, an English line, the Latin words of a mixed line. One model for both scripts turned
    Kurdish words into Latin junk, and taking a whole mixed line lost its Kurdish words (ڕیشەی وشە
    p20's etymology line lost ئێش و ئازار). Returns the count of lines changed."""
    weak = [i for i, ln in enumerate(lines) if ln.confidence < LATIN_RETRY]
    if not weak:
        return 0
    switched = 0
    for i, alt in zip(weak, read_lines(latin, page, [lines[i].bbox for i in weak], chain), strict=True):
        if alt is not None and (merged := merge_latin(lines[i], alt)) is not None:
            lines[i] = merged
            switched += 1
    return switched


def read_lines(
    provider: Provider, page: pymupdf.Page, boxes: list[tuple[float, float, float, float]], chain: tuple[str, ...]
) -> list[OcrLine | None]:
    """OCR of single lines given by their boxes in PDF points; None where nothing was read."""
    out: list[OcrLine | None] = []
    area = page.rect
    full, s = None, RENDER_DPI / 72
    for x0, y0, x1, y1 in boxes:
        clip = pymupdf.Rect(x0 - REGION_PAD, y0 - REGION_PAD, x1 + REGION_PAD, y1 + REGION_PAD) & area
        if clip.is_empty:
            out.append(None)
            continue
        if full is None:  # one render per page; lines are cropped from it
            full = render(page, RENDER_DPI)
        crop = full.crop(
            (
                round((clip.x0 - area.x0) * s),
                round((clip.y0 - area.y0) * s),
                round((clip.x1 - area.x0) * s),
                round((clip.y1 - area.y0) * s),
            )
        )
        img, dpi, pad = apply(crop, chain, RENDER_DPI)
        found = to_lines(provider.recognize(img, LINE_PSM), 72 / dpi, offset=(clip.x0, clip.y0), pad=pad)
        found = [ln for ln in found if ln.text]
        if not found:
            out.append(None)
            continue
        words = [w for ln in found for w in ln.words]
        chars = sum(len(ln.text) for ln in found)
        out.append(
            OcrLine(
                text=" ".join(ln.text for ln in found),
                rtl=found[0].rtl,
                words=words,
                bbox=(
                    min(ln.bbox[0] for ln in found),
                    min(ln.bbox[1] for ln in found),
                    max(ln.bbox[2] for ln in found),
                    max(ln.bbox[3] for ln in found),
                ),
                confidence=round(sum(ln.confidence * len(ln.text) for ln in found) / chars, 4),
            )
        )
    return out
