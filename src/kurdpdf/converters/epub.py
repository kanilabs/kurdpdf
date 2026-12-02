"""EPUB 3 export: one XHTML chapter per PDF page, right-to-left page progression for Kurdish books.

The markup is the HTML export's; the reading system's own fonts apply, with the same named font
stack as a hint. Written with the standard library (``zipfile``), ``mimetype`` first and stored.
"""

from __future__ import annotations

import hashlib
import io
import zipfile
from datetime import UTC, datetime
from html import escape

from .. import __version__
from ..model import Document
from .flow import items, main_lang, rtl_share
from .html import DEFAULT_FONT, page_sections, stylesheet

CONTAINER = (
    '<?xml version="1.0" encoding="UTF-8"?>\n'
    '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
    '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
    "</rootfiles></container>"
)


def _xhtml(title: str, body: str, lang: str, rtl: bool, extra: str = "") -> str:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE html>\n'
        f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops" '
        f'xml:lang="{lang}" lang="{lang}" dir="{"rtl" if rtl else "ltr"}">'
        f'<head><meta charset="utf-8"/><title>{title}</title>'
        f'<link rel="stylesheet" type="text/css" href="style.css"/></head><body{extra}>{body}</body></html>'
    )


def to_epub(
    doc: Document,
    *,
    page_separators: bool = False,
    layer: str = "best",
    furniture: bool = True,
    font: str | None = None,
) -> bytes:
    found = items(doc, layer, furniture)
    rtl = rtl_share(found) >= 0.5
    lang = main_lang(found, rtl)
    title = escape(doc.metadata.get("title") or doc.path.rsplit("/", 1)[-1].rsplit(".", 1)[0] or "KurdPDF", quote=False)
    author = escape(doc.metadata.get("author", ""), quote=False)
    sections = page_sections(found, page_separators) or [(1, '<section class="page"></section>')]
    ident = "urn:kurdpdf:" + hashlib.sha256(f"{doc.path}|{doc.page_count}|{title}".encode()).hexdigest()[:32]
    modified = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    chapters = [(f"page-{n}.xhtml", n, body) for n, body in sections]
    manifest = "".join(f'<item id="p{n}" href="{name}" media-type="application/xhtml+xml"/>' for name, n, _ in chapters)
    spine = "".join(f'<itemref idref="p{n}"/>' for _, n, _ in chapters)
    opf = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id" '
        f'xml:lang="{lang}" dir="{"rtl" if rtl else "ltr"}">'
        '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
        f'<dc:identifier id="id">{ident}</dc:identifier><dc:title>{title}</dc:title>'
        f"<dc:language>{lang}</dc:language>"
        + (f"<dc:creator>{author}</dc:creator>" if author else "")
        + f'<meta property="dcterms:modified">{modified}</meta>'
        f'<meta name="generator" content="KurdPDF {__version__}"/></metadata>'
        '<manifest><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
        f'<item id="css" href="style.css" media-type="text/css"/>{manifest}</manifest>'
        f'<spine page-progression-direction="{"rtl" if rtl else "ltr"}">{spine}</spine></package>'
    )
    links = "".join(f'<li><a href="{name}">{n}</a></li>' for name, n, _ in chapters)
    nav = _xhtml(title, f'<nav epub:type="toc" id="toc"><h1>{title}</h1><ol>{links}</ol></nav>', lang, rtl)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", CONTAINER)
        z.writestr("OEBPS/content.opf", opf)
        z.writestr("OEBPS/nav.xhtml", nav)
        z.writestr("OEBPS/style.css", stylesheet(font or DEFAULT_FONT))
        for name, n, body in chapters:
            z.writestr(f"OEBPS/{name}", _xhtml(f"{title} — {n}", body, lang, rtl))
    return buf.getvalue()
