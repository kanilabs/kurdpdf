"""Installable web app for the review dashboard: manifest, service worker and icons.

Browsers install a web app and run its service worker only in a secure context: on
``http://127.0.0.1`` or ``localhost``, or over HTTPS (``review serve --tls-cert``). The manifest and
the service worker are fetched with the token in their URL, so the installed app starts on the
address with the token (keep it with ``--keep-token``). Icons hold no data and need no token. The
icons are the KurdPDF logo of the web page (``web/pwa.py``).
"""

from __future__ import annotations

import json
from importlib import resources

from .. import __version__
from ..web import pwa as web_pwa

NAME = "KurdPDF Glyph Review"
SHORT_NAME = "Glyph review"
THEME = web_pwa.GREEN
BACKGROUND = web_pwa.PAPER
PNG_SIZES = (180, 192, 512)


def icon_svg(maskable: bool = False) -> str:
    """The app icon; ``maskable`` fills the square and keeps the drawing in the middle."""
    return web_pwa.maskable_svg() if maskable else web_pwa.logo_svg()


def icon_png(size: int, maskable: bool = False) -> bytes:
    """The icon as a PNG of ``size`` pixels."""
    return web_pwa.icon_png(size, maskable)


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
