"""Installable web app for ``kurdpdf web``: the logo, manifest, service worker and icons.

The logo is a dark green page with the yellow Deq spike rising out of its open top: text lifted
out of a PDF, in the drawing style of the Deq icons. Browsers install the app and run
its service worker only on ``http://127.0.0.1``, ``localhost`` or over HTTPS. The manifest and the
worker are fetched with the token in their URL, so the installed app starts on the address with the
token (keep it between runs with ``kurdpdf web --keep-token``). Icons hold no data and need no token.
"""

from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources

from .. import __version__

NAME = "KurdPDF"
SHORT_NAME = "KurdPDF"
GREEN = "#1D4A2E"
SUN_YELLOW = "#FEBD11"
PAPER = "#F8F8F8"
INK = "#1E1E1E"
PNG_SIZES = (32, 180, 192, 512)

# The Deq spike (24-unit icon): a stem with three chevrons a side.
_SPIKE = (
    (12, 3, 12, 21),
    (12, 7.5, 9, 4.5),
    (12, 12, 9, 9),
    (12, 16.5, 9, 13.5),
    (12, 21, 9, 18),
    (12, 7.5, 15, 4.5),
    (12, 12, 15, 9),
    (12, 16.5, 15, 13.5),
    (12, 21, 15, 18),
)
SPIKE_STROKE = 1.9  # icon units; the page outline is 34 of 1024


def _mark() -> str:
    """A page open at the top with the yellow spike rising out of it, on a 1024 canvas."""
    page = (
        f'<g fill="none" stroke="{GREEN}" stroke-width="34" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M282 330 H420"/><path d="M604 330 H742 V820 Q742 860 702 860 H322 Q282 860 282 820 V330"/>'
        '<path d="M360 700 H664"/><path d="M360 780 H664"/></g>'
    )
    k = 460 / 24  # turned half round about (512, 420): the chevrons point up
    lines = "".join(f'<line x1="{a}" y1="{b}" x2="{c}" y2="{d}"/>' for a, b, c, d in _SPIKE)
    spike = (
        f'<g transform="rotate(180 512 420) translate({512 - 12 * k:.1f} {420 - 12 * k:.1f}) scale({k:.3f})" '
        f'fill="none" stroke="{SUN_YELLOW}" stroke-width="{SPIKE_STROKE}" stroke-linecap="round" '
        f'stroke-linejoin="round">{lines}</g>'
    )
    return page + spike


def logo_svg() -> str:
    """The round badge (the family style: light disc with a thin dark ring)."""
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="1024" height="1024" viewBox="0 0 1024 1024">'
        "<title>KurdPDF</title>"
        f'<circle cx="512" cy="512" r="490" fill="{PAPER}" stroke="{INK}" stroke-width="4"/>'
        f"{_mark()}</svg>"
    )


def maskable_svg() -> str:
    """The tiles on a full square, kept inside the middle 70 % that every mask shape shows."""
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="1024" height="1024" viewBox="0 0 1024 1024">'
        f'<rect width="1024" height="1024" fill="{PAPER}"/>'
        f'<g transform="translate(512 512) scale(0.82) translate(-512 -545)">{_mark()}</g></svg>'
    )


@lru_cache(maxsize=8)
def icon_png(size: int, maskable: bool = False) -> bytes:
    """An icon as a PNG of ``size`` pixels, rendered with PyMuPDF."""
    import pymupdf

    svg = maskable_svg() if maskable else logo_svg()
    with pymupdf.open(stream=svg.encode(), filetype="svg") as doc:
        page = doc[0]
        zoom = size / page.rect.width
        return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=not maskable).tobytes("png")


def manifest(token: str) -> bytes:
    icons = [{"src": "/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any"}]
    icons += [{"src": f"/icon-{n}.png", "sizes": f"{n}x{n}", "type": "image/png", "purpose": "any"} for n in (192, 512)]
    icons.append({"src": "/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"})
    data = {
        "id": "/",
        "name": NAME,
        "short_name": SHORT_NAME,
        "description": "Organize PDF pages and convert Kurdish (Sorani) PDFs to text.",
        "start_url": f"/?token={token}",
        "scope": "/",
        "display": "standalone",
        "display_override": ["window-controls-overlay", "standalone"],
        "orientation": "any",
        "theme_color": GREEN,
        "background_color": PAPER,
        "icons": icons,
        "file_handlers": [{"action": f"/?token={token}", "accept": {"application/pdf": [".pdf"]}}],
    }
    return json.dumps(data, ensure_ascii=False, indent=1).encode()


def service_worker() -> bytes:
    text = resources.files("kurdpdf.web").joinpath("sw.js").read_text(encoding="utf-8")
    return text.replace("__VERSION__", __version__).encode()


def static(path: str) -> tuple[bytes, str] | None:
    """Icons, served without the token (they hold no data). None for any other path."""
    if path in ("/icon.svg", "/logo.svg"):
        return logo_svg().encode(), "image/svg+xml"
    if path == "/favicon.ico":
        return icon_png(32), "image/png"
    if path == "/icon-maskable-512.png":
        return icon_png(512, True), "image/png"
    for n in PNG_SIZES:
        if path == f"/icon-{n}.png":
            return icon_png(n), "image/png"
    return None
