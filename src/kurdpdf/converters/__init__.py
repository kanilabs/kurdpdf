"""Exporters. Every converter reads the same :class:`~kurdpdf.model.Document` (PRD FR-72)."""

from __future__ import annotations

import json
import re
from dataclasses import asdict
from enum import Enum
from pathlib import Path

from .. import __version__
from ..layout.blocks import BULLETS
from ..model import Block, Document, Page

SCHEMA_VERSION = 1
SCHEMA = Path(__file__).resolve().parent.parent / "data" / "kurdpdf.schema.json"  # JSON Schema of to_json
FORMATS = ("txt", "md", "docx", "odt", "rtf", "html", "tex", "epub", "json")
BINARY = {"docx", "odt", "epub"}
FONT_NAME = re.compile(r"[\w][\w .+-]{0,63}")  # a font family name written into DOCX, ODT, RTF, HTML, LaTeX
MEDIA_TYPES = {
    "txt": "text/plain; charset=utf-8",
    "md": "text/markdown; charset=utf-8",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "odt": "application/vnd.oasis.opendocument.text",
    "rtf": "application/rtf",
    "html": "text/html; charset=utf-8",
    "tex": "application/x-tex; charset=utf-8",
    "epub": "application/epub+zip",
    "json": "application/json; charset=utf-8",
}
DESCRIPTIONS = {
    "txt": "plain UTF-8 text, lines as on the page",
    "md": "Markdown: headings, paragraphs, lists, pipe tables",
    "docx": "Microsoft Word, right-to-left paragraphs and tables",
    "odt": "OpenDocument Text for LibreOffice Writer",
    "rtf": "Rich Text Format; Word opens it and can save it as .doc",
    "html": "one web page, a section per PDF page",
    "tex": "LaTeX for LuaLaTeX or XeLaTeX with polyglossia",
    "epub": "EPUB 3 e-book, a chapter per PDF page",
    "json": "everything: pages, lines, blocks, fonts, warnings",
}


def page_parts(page: Page, layer: str = "best", furniture: bool = True) -> list[tuple[Block | None, list[str]]]:
    """The page's text as (block, lines). Without blocks (raw layer, raw pages) one part holds all lines."""
    text = page.best_text(layer)
    lines = text.split("\n") if text else []
    if layer == "raw" or not page.blocks or page.blocks[-1].end != len(lines):
        return [(None, lines)] if lines else []
    return [(b, lines[b.start : b.end]) for b in page.blocks if furniture or b.kind != "furniture"]


def table_grid(block: Block, lines: list[str]) -> list[list[str]]:
    """A table block's text as rows of cells, columns in reading order; ``lines`` are the block's own."""
    grid = [[""] * block.cols for _ in range(block.rows)]
    for row, col, start, end in block.cells:
        text = join_lines(lines[start - block.start : end - block.start])
        grid[row][col] = f"{grid[row][col]} {text}".strip()
    return grid


def to_txt(doc: Document, *, page_separators: bool = False, layer: str = "best", furniture: bool = True) -> str:
    """UTF-8 text, no BOM. Lines as on the page, a blank line between paragraphs and pages (FR-80).

    ``page_separators`` adds a ``--- page N ---`` line; ``furniture=False`` drops page numbers,
    running headers and footers, and repeated lines (FR-49). A table is one line per row with
    the cells, in reading order, separated by tabs.
    """
    parts = []
    for page in doc.pages:
        text = "\n\n".join(
            "\n".join("\t".join(row) for row in table_grid(b, lines)) if b and b.kind == "table" else "\n".join(lines)
            for b, lines in page_parts(page, layer, furniture)
        ).strip("\n")
        parts.append(f"--- page {page.number} ---\n{text}" if page_separators else text)
    return "\n\n".join(p for p in parts if p).rstrip("\n") + "\n"


_MD_INLINE = re.compile(r"([\\`*_\[\]<>|])")
_MD_START = re.compile(r"^(\s*)([#>+=~-]|\d+[.)])")


def _md_escape(text: str) -> str:
    return _MD_START.sub(lambda m: m.group(1) + "\\" + m.group(2), _MD_INLINE.sub(r"\\\1", text))


def _bullet(text: str) -> str:
    """List text without a bullet character (the Markdown marker replaces it); numbers are kept."""
    stripped = text.lstrip()
    if stripped[:1] in BULLETS and stripped[1:2].isspace():
        return stripped[2:].lstrip()
    return stripped


def join_lines(lines: list[str]) -> str:
    return " ".join(line.strip() for line in lines if line.strip())


def to_markdown(doc: Document, *, page_separators: bool = False, layer: str = "best", furniture: bool = True) -> str:
    """Markdown: headings, paragraphs, list items and tables from the page blocks (FR-81).

    A paragraph's lines are joined into one line. A table becomes a pipe table whose first row is
    the header, columns in reading order. Text is escaped, never changed. Page starts
    are marked with an HTML comment when ``page_separators`` is set.
    """
    out = []
    for page in doc.pages:
        if page_separators:
            out.append(f"<!-- page {page.number} -->")
        for block, lines in page_parts(page, layer, furniture):
            if block is None:  # no structure: keep the lines, one paragraph each
                out.extend(_md_escape(line.strip()) for line in lines if line.strip())
                continue
            if block.kind == "table":
                rows = [[_md_escape(cell) or " " for cell in row] for row in table_grid(block, lines)]
                head = "| " + " | ".join(rows[0]) + " |"
                rule = "|" + "|".join("---" for _ in rows[0]) + "|"
                out.append("\n".join([head, rule] + ["| " + " | ".join(row) + " |" for row in rows[1:]]))
                continue
            text = join_lines(lines)
            if not text:
                continue
            if block.kind == "heading":
                out.append("#" * max(block.level, 1) + " " + _md_escape(text))
            elif block.kind == "list":
                item = "- " + _md_escape(_bullet(text))
                if out and out[-1].startswith("- "):  # one tight list, not a paragraph per item
                    out[-1] += "\n" + item
                else:
                    out.append(item)
            else:
                out.append(_md_escape(text))
    return "\n\n".join(out).rstrip("\n") + "\n" if out else ""


def to_docx(doc: Document, *, layer: str = "best", furniture: bool = True, font: str | None = None) -> bytes:
    """DOCX bytes with right-to-left paragraphs and a complex-script font (FR-82); see ``docx.py``."""
    from .docx import DEFAULT_FONT, render

    return render(doc, layer=layer, furniture=furniture, font=font or DEFAULT_FONT)


def to_odt(doc: Document, *, layer: str = "best", furniture: bool = True, font: str | None = None) -> bytes:
    from .odt import to_odt as render

    return render(doc, layer=layer, furniture=furniture, font=font)


def to_rtf(doc: Document, *, layer: str = "best", furniture: bool = True, font: str | None = None) -> str:
    from .rtf import to_rtf as render

    return render(doc, layer=layer, furniture=furniture, font=font)


def to_html(
    doc: Document,
    *,
    page_separators: bool = False,
    layer: str = "best",
    furniture: bool = True,
    font: str | None = None,
) -> str:
    from .html import to_html as render

    return render(doc, page_separators=page_separators, layer=layer, furniture=furniture, font=font)


def to_tex(
    doc: Document,
    *,
    page_separators: bool = False,
    layer: str = "best",
    furniture: bool = True,
    font: str | None = None,
) -> str:
    from .tex import to_tex as render

    return render(doc, page_separators=page_separators, layer=layer, furniture=furniture, font=font)


def to_epub(
    doc: Document,
    *,
    page_separators: bool = False,
    layer: str = "best",
    furniture: bool = True,
    font: str | None = None,
) -> bytes:
    from .epub import to_epub as render

    return render(doc, page_separators=page_separators, layer=layer, furniture=furniture, font=font)


def export(
    doc: Document,
    fmt: str,
    *,
    page_separators: bool = False,
    layer: str = "best",
    furniture: bool = True,
    font: str | None = None,
    glyphs: bool = False,
    compact: bool = False,
) -> str | bytes:
    """``doc`` in one of :data:`FORMATS`: bytes for :data:`BINARY` formats, else text.

    ``font`` names the Kurdish font of DOCX, ODT, RTF, HTML, LaTeX and EPUB (each has its default).
    """
    if font is not None and not FONT_NAME.fullmatch(font):
        raise ValueError(f"bad font name {font!r}: use letters, digits, spaces, '.', '+' or '-'")
    flow = {"layer": layer, "furniture": furniture}
    if fmt == "txt":
        return to_txt(doc, page_separators=page_separators, **flow)
    if fmt == "md":
        return to_markdown(doc, page_separators=page_separators, **flow)
    if fmt == "docx":
        return to_docx(doc, font=font, **flow)
    if fmt == "odt":
        return to_odt(doc, font=font, **flow)
    if fmt == "rtf":
        return to_rtf(doc, font=font, **flow)
    if fmt == "html":
        return to_html(doc, page_separators=page_separators, font=font, **flow)
    if fmt == "tex":
        return to_tex(doc, page_separators=page_separators, font=font, **flow)
    if fmt == "epub":
        return to_epub(doc, page_separators=page_separators, font=font, **flow)
    if fmt == "json":
        return to_json(doc, glyphs=glyphs, compact=compact)
    raise ValueError(f"unknown format {fmt!r}; available: {', '.join(FORMATS)}")


def _plain(obj):
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, dict):
        return {k: _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_plain(v) for v in obj]
    return obj


def to_dict(doc: Document, *, glyphs: bool = False) -> dict:
    data = _plain(asdict(doc))
    if not glyphs:
        for page in data["pages"]:
            page.pop("glyphs", None)
    return {"schema_version": SCHEMA_VERSION, "kurdpdf_version": __version__, "document": data}


def to_json(doc: Document, *, glyphs: bool = False, compact: bool = False) -> str:
    """JSON with all text layers, census and warnings; ``ensure_ascii=False`` (FR-84)."""
    data = to_dict(doc, glyphs=glyphs)
    if compact:
        return json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"
