"""Image steps before OCR (FR-62). Each step is named; the default chain is the one S-6 measured best."""

from __future__ import annotations

from collections.abc import Callable

from PIL import Image, ImageFilter, ImageOps

TARGET_DPI = 300  # Tesseract's models are trained near this resolution
DARK = 110  # mean grey level below which a page is light text on a dark ground
BORDER = 40  # pixels of white added around the image


def gray(img: Image.Image, dpi: float) -> Image.Image:
    return img.convert("L")


def invert_dark(img: Image.Image, dpi: float) -> Image.Image:
    hist = img.convert("L").histogram()
    mean = sum(i * n for i, n in enumerate(hist)) / max(1, sum(hist))
    return ImageOps.invert(img.convert("L")) if mean < DARK else img


def upscale(img: Image.Image, dpi: float) -> Image.Image:
    """Scale low-resolution scans up to about 300 dpi; images at 250 dpi or more are left alone."""
    if dpi <= 0 or dpi >= 250:
        return img
    f = TARGET_DPI / dpi
    return img.resize((round(img.width * f), round(img.height * f)), Image.Resampling.LANCZOS)


def denoise(img: Image.Image, dpi: float) -> Image.Image:
    return img.filter(ImageFilter.MedianFilter(3))


def autocontrast(img: Image.Image, dpi: float) -> Image.Image:
    return ImageOps.autocontrast(img.convert("L"), cutoff=1)


def otsu_threshold(hist: list[int]) -> int:
    total = sum(hist)
    s_all = sum(i * h for i, h in enumerate(hist))
    w = s = 0
    best, t = -1.0, 128
    for i, h in enumerate(hist):
        w += h
        if not w or w == total:
            continue
        s += i * h
        m0, m1 = s / w, (s_all - s) / (total - w)
        var = w * (total - w) * (m0 - m1) ** 2
        if var > best:
            best, t = var, i
    return t


def binarize(img: Image.Image, dpi: float) -> Image.Image:
    """Black and white at Otsu's threshold."""
    img = img.convert("L")
    t = otsu_threshold(img.histogram()[:256])
    return img.point(lambda v: 255 if v > t else 0)


def border(img: Image.Image, dpi: float) -> Image.Image:
    return ImageOps.expand(img, BORDER, fill=255 if img.mode == "L" else (255,) * len(img.getbands()))


STEPS: dict[str, Callable[[Image.Image, float], Image.Image]] = {
    "gray": gray,
    "invert-dark": invert_dark,
    "upscale": upscale,
    "denoise": denoise,
    "autocontrast": autocontrast,
    "binarize": binarize,
    "border": border,
}
DEFAULT = ("gray", "invert-dark", "border")  # measured in S-6, see docs/ocr.md
# ``auto``: each page is read with these and the reading with most known words is kept (docs/ocr.md)
AUTO = (DEFAULT, ("gray", "denoise", "border"), ())


def parse_chain(spec: str | list[str] | tuple[str, ...] | None) -> tuple[str, ...]:
    """``"gray,upscale"`` or a list; ``"none"`` or an empty value gives no steps; ``None`` the default."""
    if spec is None:
        return DEFAULT
    names = [s.strip() for s in (spec.split(",") if isinstance(spec, str) else spec) if s.strip()]
    if names in ([], ["none"]):
        return ()
    unknown = [n for n in names if n not in STEPS]
    if unknown:
        raise ValueError(f"unknown preprocessing step(s): {', '.join(unknown)} (known: {', '.join(STEPS)})")
    return tuple(names)


def parse_chains(spec: str | list[str] | tuple[str, ...] | None) -> tuple[tuple[str, ...], ...]:
    """The chains to try on a page: :data:`AUTO` for ``"auto"``, else the one chain ``spec`` names."""
    if isinstance(spec, str) and spec.strip() == "auto":
        return AUTO
    return (parse_chain(spec),)


def apply(img: Image.Image, chain: tuple[str, ...], dpi: float) -> tuple[Image.Image, float, float]:
    """The processed image, its resolution (upscaling changes it) and the padding added on each side
    in its pixels (word boxes from OCR must be shifted back by it)."""
    pad = 0.0
    for name in chain:
        before = img.width
        img = STEPS[name](img, dpi)
        if name == "upscale" and img.width != before:
            f = img.width / before
            dpi, pad = dpi * f, pad * f
        elif name == "border":
            pad += BORDER
    return img, dpi, pad
