"""OpenDocument Text (ODT) export for LibreOffice, written with the standard library.

Right-to-left paragraphs and tables get ``style:writing-mode="rl-tb"``; the default style names the
Kurdish font as the complex-script font with language ``ckb-IQ``, and Manrope as the Latin font.
A PDF page starts a new page (``fo:break-before``). Lists use a bullet list style; numbered items
keep their own number in an unnumbered list.
"""

from __future__ import annotations

import io
import zipfile
from xml.sax.saxutils import escape, quoteattr

from .. import __version__
from ..model import Document
from ..text.language import RTL_TAGS, office_tag
from .flow import Item, items

DEFAULT_FONT = "Sahel"
LATIN_FONT = "Manrope"
MIME = "application/vnd.oasis.opendocument.text"

NS = (
    'xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" '
    'xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0" '
    'xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
    'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0" '
    'xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0" '
    'xmlns:svg="urn:oasis:names:tc:opendocument:xmlns:svg-compatible:1.0" '
    'xmlns:meta="urn:oasis:names:tc:opendocument:xmlns:meta:1.0" '
    'xmlns:dc="http://purl.org/dc/elements/1.1/" '
    'office:version="1.3"'
)
HEAD = '<?xml version="1.0" encoding="UTF-8"?>\n'


def _fonts(font: str) -> str:
    return (
        "<office:font-face-decls>"
        f"<style:font-face style:name={quoteattr(LATIN_FONT)} svg:font-family={quoteattr(LATIN_FONT)}/>"
        f"<style:font-face style:name={quoteattr(font)} svg:font-family={quoteattr(font)}/>"
        "</office:font-face-decls>"
    )


def _styles(font: str) -> str:
    text_props = (
        f'<style:text-properties style:font-name={quoteattr(LATIN_FONT)} fo:font-size="12pt" '
        f'fo:language="en" fo:country="US" style:font-name-complex={quoteattr(font)} '
        'style:font-size-complex="14pt" style:language-complex="ckb" style:country-complex="IQ"/>'
    )
    headings = "".join(
        f'<style:style style:name="Heading_20_{n}" style:display-name="Heading {n}" style:family="paragraph" '
        f'style:parent-style-name="Standard" style:next-style-name="Standard" style:default-outline-level="{n}">'
        '<style:paragraph-properties fo:margin-top="0.4cm" fo:margin-bottom="0.2cm" fo:keep-with-next="always"/>'
        f'<style:text-properties fo:font-size="{size}pt" fo:font-weight="bold" '
        f'style:font-size-complex="{size + 2}pt" style:font-weight-complex="bold"/></style:style>'
        for n, size in ((1, 18), (2, 15), (3, 13))
    )
    return (
        f"{HEAD}<office:document-styles {NS}>{_fonts(font)}<office:styles>"
        '<style:default-style style:family="paragraph">'
        '<style:paragraph-properties fo:margin-bottom="0.2cm" fo:line-height="140%"/>'
        f"{text_props}</style:default-style>"
        '<style:style style:name="Standard" style:family="paragraph"/>'
        f"{headings}"
        '<style:style style:name="Furniture" style:family="paragraph" style:parent-style-name="Standard">'
        '<style:text-properties fo:font-size="9pt" style:font-size-complex="10pt" fo:color="#5d6b62"/></style:style>'
        '<style:style style:name="Table_20_Contents" style:display-name="Table Contents" style:family="paragraph" '
        'style:parent-style-name="Standard"/>'
        "</office:styles></office:document-styles>"
    )


class _Auto:
    """Automatic paragraph styles made on demand: (parent, rtl, page break, language) -> name."""

    def __init__(self) -> None:
        self.names: dict[tuple[str, bool, bool, str], str] = {}

    def __call__(self, parent: str, rtl: bool, brk: bool, lang: str = "") -> str:
        key = (parent, rtl, brk, lang)
        if key not in self.names:
            self.names[key] = f"P{len(self.names) + 1}"
        return self.names[key]

    def xml(self) -> str:
        out = []
        for (parent, rtl, brk, lang), name in self.names.items():
            props = ' style:writing-mode="rl-tb" fo:text-align="start"' if rtl else ' style:writing-mode="lr-tb"'
            props += ' fo:break-before="page"' if brk else ""
            out.append(
                f'<style:style style:name="{name}" style:family="paragraph" style:parent-style-name="{parent}">'
                f"<style:paragraph-properties{props}/>{_language(lang)}</style:style>"
            )
        return "".join(out)


def _language(lang: str) -> str:
    """Text properties naming a block's language (BCP 47): the complex-script language for
    Arabic-script languages, the Western one for Latin; nothing for Kurdish or an unknown one,
    which the default style names."""
    if not lang or lang == "ckb":
        return ""
    language, _, country = office_tag(lang, lang in RTL_TAGS).partition("-")
    country = country.rpartition("-")[2]
    attrs = (
        f'style:language-complex="{language}" style:country-complex="{country or "none"}"'
        if lang in RTL_TAGS
        else f'fo:language="{language}" fo:country="{country or "none"}"'
    )
    return f"<style:text-properties {attrs}/>"


def _p(tag: str, style: str, text: str, extra: str = "") -> str:
    return f'<text:{tag} text:style-name="{style}"{extra}>{escape(text)}</text:{tag}>'


def _body(found: list[Item], auto: _Auto) -> tuple[str, int]:
    out: list[str] = []
    in_list = False
    tables = 0
    for n, item in enumerate(found):
        brk = item.first and n > 0
        if item.kind != "list" and in_list:
            out.append("</text:list>")
            in_list = False
        if item.kind == "table":
            tables += 1
            if brk:  # a page break needs a paragraph before the table
                out.append(f'<text:p text:style-name="{auto("Standard", item.rtl, True, item.lang)}"/>')
            name = f"T{'r' if item.rtl else 'l'}"
            cols = max(len(r) for r in item.rows)
            cells = "".join(
                "<table:table-row>"
                + "".join(
                    f'<table:table-cell table:style-name="Cell" office:value-type="string">'
                    f"{_p('p', auto('Table_20_Contents', item.rtl, False, item.lang), cell)}</table:table-cell>"
                    for cell in row + [""] * (cols - len(row))
                )
                + "</table:table-row>"
                for row in item.rows
            )
            out.append(
                f'<table:table table:name="Table{tables}" table:style-name="{name}">'
                f'<table:table-column table:number-columns-repeated="{cols}"/>{cells}</table:table>'
            )
            continue
        if item.kind == "heading":
            parent = f"Heading_20_{item.level}"
            out.append(
                _p("h", auto(parent, item.rtl, brk, item.lang), item.text, f' text:outline-level="{item.level}"')
            )
        elif item.kind == "list":
            style = auto("Standard", item.rtl, brk, item.lang)
            if not in_list or brk:
                if in_list:
                    out.append("</text:list>")
                out.append('<text:list text:style-name="L1">')
                in_list = True
            # a numbered item keeps its number: no bullet of the list style
            mark = "" if item.bullet else ' text:style-override="L2"'
            out.append(f"<text:list-item{mark}>{_p('p', style, item.text)}</text:list-item>")
        else:
            parent = "Furniture" if item.kind == "furniture" else "Standard"
            out.append(_p("p", auto(parent, item.rtl, brk, item.lang), item.text))
    if in_list:
        out.append("</text:list>")
    return "".join(out), tables


def _content(found: list[Item], font: str) -> str:
    auto = _Auto()
    body, _ = _body(found, auto)
    tables = (
        '<style:style style:name="Tr" style:family="table"><style:table-properties style:writing-mode="rl-tb" '
        'table:align="right"/></style:style>'
        '<style:style style:name="Tl" style:family="table"><style:table-properties style:writing-mode="lr-tb" '
        'table:align="left"/></style:style>'
        '<style:style style:name="Cell" style:family="table-cell"><style:table-cell-properties '
        'fo:border="0.5pt solid #000000" fo:padding="0.1cm"/></style:style>'
    )
    lists = (
        '<text:list-style style:name="L1"><text:list-level-style-bullet text:level="1" text:bullet-char="•">'
        '<style:list-level-properties text:list-level-position-and-space-mode="label-alignment">'
        '<style:list-level-label-alignment text:label-followed-by="listtab" fo:text-indent="-0.6cm" '
        'fo:margin-left="1.2cm"/></style:list-level-properties></text:list-level-style-bullet></text:list-style>'
        '<text:list-style style:name="L2"><text:list-level-style-number text:level="1" style:num-format="">'
        '<style:list-level-properties text:list-level-position-and-space-mode="label-alignment">'
        '<style:list-level-label-alignment text:label-followed-by="nothing" fo:text-indent="0cm" '
        'fo:margin-left="0.6cm"/></style:list-level-properties></text:list-level-style-number></text:list-style>'
    )
    return (
        f"{HEAD}<office:document-content {NS}>{_fonts(font)}<office:automatic-styles>"
        f"{auto.xml()}{tables}{lists}</office:automatic-styles>"
        f"<office:body><office:text>{body}</office:text></office:body></office:document-content>"
    )


def _meta(doc: Document) -> str:
    title = escape(doc.metadata.get("title", ""))
    author = escape(doc.metadata.get("author", ""))
    return (
        f"{HEAD}<office:document-meta {NS}><office:meta>"
        f"<meta:generator>KurdPDF/{__version__}</meta:generator>"
        + (f"<dc:title>{title}</dc:title>" if title else "")
        + (f"<meta:initial-creator>{author}</meta:initial-creator>" if author else "")
        + "</office:meta></office:document-meta>"
    )


MANIFEST = (
    HEAD + '<manifest:manifest xmlns:manifest="urn:oasis:names:tc:opendocument:xmlns:manifest:1.0" '
    'manifest:version="1.3">'
    f'<manifest:file-entry manifest:full-path="/" manifest:media-type="{MIME}"/>'
    '<manifest:file-entry manifest:full-path="content.xml" manifest:media-type="text/xml"/>'
    '<manifest:file-entry manifest:full-path="styles.xml" manifest:media-type="text/xml"/>'
    '<manifest:file-entry manifest:full-path="meta.xml" manifest:media-type="text/xml"/>'
    "</manifest:manifest>"
)


def to_odt(doc: Document, *, layer: str = "best", furniture: bool = True, font: str | None = None) -> bytes:
    font = font or DEFAULT_FONT
    found = items(doc, layer, furniture)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(zipfile.ZipInfo("mimetype"), MIME, compress_type=zipfile.ZIP_STORED)  # first and stored
        z.writestr("META-INF/manifest.xml", MANIFEST)
        z.writestr("content.xml", _content(found, font))
        z.writestr("styles.xml", _styles(font))
        z.writestr("meta.xml", _meta(doc))
    return buf.getvalue()
