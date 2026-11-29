"""Installable web app for the review dashboard: manifest, service worker and icons.

Browsers install a web app and run its service worker only in a secure context: on
``http://127.0.0.1`` or ``localhost``, or over HTTPS (``review serve --tls-cert``). The manifest and
the service worker are fetched with the token in their URL, so the installed app starts on the
address with the token (keep it with ``--keep-token``). Icons hold no data and need no token.
"""

from __future__ import annotations

import json
from functools import lru_cache
from importlib import resources

from .. import __version__

NAME = "KurdPDF Glyph Review"
SHORT_NAME = "Glyph review"
THEME = "#2459c9"
BACKGROUND = "#f6f7f9"
PNG_SIZES = (180, 192, 512)

# A magnifier over the small v that Kurdish letters carry (ڕ ڵ ۆ ێ), white on the accent colour.
_ICON = """<svg xmlns="http://www.w3.org/2000/svg" width="512" height="512" viewBox="0 0 512 512">
<rect width="512" height="512" rx="{rx}" fill="{theme}"/>
<g transform="translate(256 256) scale({scale}) translate(-256 -256)" fill="none" stroke="#ffffff"
 stroke-linecap="round" stroke-linejoin="round">
<circle cx="226" cy="226" r="118" stroke-width="40"/>
<line x1="312" y1="312" x2="404" y2="404" stroke-width="52"/>
<polyline points="176,196 226,262 276,196" stroke-width="34"/>
</g>
</svg>
"""


def icon_svg(maskable: bool = False) -> str:
    """The app icon; ``maskable`` fills the square and keeps the drawing in the middle 80 %."""
    return _ICON.format(rx=0 if maskable else 112, theme=THEME, scale=0.72 if maskable else 0.9)


@lru_cache(maxsize=8)
def icon_png(size: int, maskable: bool = False) -> bytes:
    """The icon as a PNG of ``size`` pixels, rendered with PyMuPDF."""
    import pymupdf

    with pymupdf.open(stream=icon_svg(maskable).encode(), filetype="svg") as doc:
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
        "description": "Give each glyph KurdPDF could not read its character.",
        "start_url": f"/?token={token}",
        "scope": "/",
        "display": "standalone",
        "orientation": "any",
        "theme_color": THEME,
        "background_color": BACKGROUND,
        "icons": icons,
    }
    return json.dumps(data, ensure_ascii=False, indent=1).encode()


def service_worker() -> bytes:
    text = resources.files("kurdpdf.review").joinpath("sw.js").read_text(encoding="utf-8")
    return text.replace("__VERSION__", __version__).encode()


def static(path: str) -> tuple[bytes, str] | None:
    """Icons, served without the token (they hold no data). None for any other path."""
    if path == "/icon.svg":
        return icon_svg().encode(), "image/svg+xml"
    if path == "/icon-maskable-512.png":
        return icon_png(512, True), "image/png"
    for n in PNG_SIZES:
        if path == f"/icon-{n}.png":
            return icon_png(n), "image/png"
    return None
