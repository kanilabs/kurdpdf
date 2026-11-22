"""Running a provider on a whole page or on single lines of a page (FR-60, FR-64).

Pages are rendered with PyMuPDF. A scanned page is rendered at the resolution of its largest image,
so the preprocessing chain sees the pixels the scan has; other pages are rendered at 300 dpi.
"""

from __future__ import annotations

import math

import pymupdf
from PIL import Image

from ..model import OcrInfo
from . import OcrLine, Provider, to_lines
from .preprocess import apply

RENDER_DPI = 300
MIN_DPI, MAX_DPI = 100, 400  # scan resolutions outside this range are clamped
REGION_PAD = 2.0  # points added around a line before it is cropped
PAGE_PSM = 3  # automatic page segmentation
LINE_PSM = 7  # the image is one text line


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
    return OcrInfo(
        provider=f"{provider.name} {provider.version}",
        model=provider.lang,
        confidence=round(conf, 4),
        lines=len(lines),
        regions=regions,
        preprocessing=",".join(chain) or "none",
        raw=raw,
    )


def read_page(provider: Provider, page: pymupdf.Page, chain: tuple[str, ...]) -> tuple[list[OcrLine], OcrInfo]:
    """OCR of the whole page; lines in PDF points, top to bottom."""
    dpi = scan_dpi(page)
    img, dpi, pad = apply(render(page, dpi), chain, dpi)
    lines = [ln for ln in to_lines(provider.recognize(img, PAGE_PSM), 72 / dpi, pad=pad) if ln.text]
    return lines, info(provider, chain, lines, 0)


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
