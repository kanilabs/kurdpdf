"""DOCX export through python-docx, with right-to-left paragraphs (FR-82, S-7).

python-docx has no high-level switch for bidi text, so the WordprocessingML is set here:

* ``w:bidi`` on the paragraph makes it right to left (start is on the right, so no ``w:jc``);
* each run is split by script: Arabic-script runs get ``w:rtl``, ``w:cs`` and a complex-script
  font (``w:rFonts/@w:cs``) plus ``w:lang/@w:bidi``; Latin runs take the styles' Latin font;
* the styles and document defaults name Manrope for Latin text and the same complex-script font
  instead of the template's theme fonts (a theme attribute would win over the named font);
* ``w:bidi`` on the section when most paragraphs are right to left.
"""

from __future__ import annotations

import io

import docx
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from ..model import Document
from ..text.language import RTL_TAGS, bcp47, office_tag
from . import _bullet, join_lines, page_parts, table_grid
from .flow import direction as _direction
from .flow import script_runs

DEFAULT_FONT = "Sahel"
LATIN_FONT = "Manrope"
THEME_FONTS = ("w:asciiTheme", "w:hAnsiTheme", "w:eastAsiaTheme", "w:cstheme")
LANG = "ku-Arab-IQ"  # Central Kurdish (Iraq), as Office names it
PPR_AFTER_BIDI = (
    "w:adjustRightInd",
    "w:snapToGrid",
    "w:spacing",
    "w:ind",
    "w:contextualSpacing",
    "w:mirrorIndents",
    "w:suppressOverlap",
    "w:jc",
    "w:textDirection",
    "w:textAlignment",
    "w:textboxTightWrap",
    "w:outlineLvl",
    "w:divId",
    "w:cnfStyle",
    "w:rPr",
    "w:sectPr",
    "w:pPrChange",
)
SECT_AFTER_BIDI = ("w:rtlGutter", "w:docGrid", "w:printerSettings", "w:sectPrChange")
TBLPR_AFTER_BIDI = (
    "w:tblStyleRowBandSize",
    "w:tblStyleColBandSize",
    "w:tblW",
    "w:jc",
    "w:tblCellSpacing",
    "w:tblInd",
    "w:tblBorders",
    "w:shd",
    "w:tblLayout",
    "w:tblCellMar",
    "w:tblLook",
    "w:tblCaption",
    "w:tblDescription",
)
RPR_AFTER_LANG = ("w:eastAsianLayout", "w:specVanish", "w:oMath")


def _insert(parent, tag: str, successors: tuple[str, ...]):
    """Add (or return) child ``tag`` before the first child that must follow it in the schema."""
    found = parent.find(qn(tag))
    if found is not None:
        return found
    child = OxmlElement(tag)
    after = {qn(s) for s in successors}
    for i, existing in enumerate(parent):
        if existing.tag in after:
            parent.insert(i, child)
            return child
    parent.append(child)
    return child


def _complex(rpr, font: str, lang: str = LANG) -> None:
    """Complex-script font and language (Kurdish unless named) on a run or style ``w:rPr``."""
    fonts = rpr.get_or_add_rFonts()
    fonts.attrib.pop(qn("w:cstheme"), None)  # a theme font would win over the named one
    fonts.set(qn("w:cs"), font)
    _insert(rpr, "w:lang", RPR_AFTER_LANG).set(qn("w:bidi"), lang)


def _style_fonts(out, font: str) -> None:
    """Name the Latin font and the complex-script font in the document defaults and in every style
    that names a font, in place of the template's theme fonts (Calibri and Cambria headings)."""
    styles = out.styles.element
    for rfonts in styles.iter(qn("w:rFonts")):
        for theme in THEME_FONTS:
            rfonts.attrib.pop(qn(theme), None)
        for slot in ("w:ascii", "w:hAnsi"):
            rfonts.set(qn(slot), LATIN_FONT)
        rfonts.set(qn("w:cs"), font)
    normal = out.styles["Normal"].element.get_or_add_rPr()
    _complex(normal, font)
    for slot in ("w:ascii", "w:hAnsi"):
        normal.get_or_add_rFonts().set(qn(slot), LATIN_FONT)


def _fill(paragraph, text: str, rtl: bool, font: str, lang: str = "") -> None:
    """Runs split by script; ``lang`` (BCP 47, the block's language) tags the runs of its script:
    Arabic-script runs in ``w:lang/@w:bidi`` (Kurdish when unknown), Latin runs in ``@w:val``."""
    if rtl:
        _insert(paragraph._p.get_or_add_pPr(), "w:bidi", PPR_AFTER_BIDI)
    arabic = lang in RTL_TAGS
    for part, part_rtl in script_runs(text, rtl):
        run = paragraph.add_run(part)
        if part_rtl:
            run.font.rtl = True
            run.font.complex_script = True
            _complex(run._r.get_or_add_rPr(), font, office_tag(lang if arabic else "", True))
        elif lang and not arabic:
            _insert(run._r.get_or_add_rPr(), "w:lang", RPR_AFTER_LANG).set(qn("w:val"), office_tag(lang, False))


def _table(out, grid: list[list[str]], rtl: bool, font: str, lang: str = "") -> None:
    """A bordered table; right to left tables put the first column on the right (``w:bidiVisual``)."""
    table = out.add_table(rows=len(grid), cols=len(grid[0]))
    table.style = "Table Grid"
    if rtl:
        _insert(table._tbl.tblPr, "w:bidiVisual", TBLPR_AFTER_BIDI)
    for r, row in enumerate(grid):
        for c, text in enumerate(row):
            if text:
                cell_rtl = _direction(text)
                _fill(table.cell(r, c).paragraphs[0], text, rtl if cell_rtl is None else cell_rtl, font, lang)


def render(doc: Document, *, layer: str = "best", furniture: bool = True, font: str = DEFAULT_FONT) -> bytes:
    out = docx.Document()
    _style_fonts(out, font)
    props = out.core_properties
    props.title = doc.metadata.get("title", "")
    props.author = doc.metadata.get("author", "")
    props.subject = doc.metadata.get("subject", "")
    props.keywords = doc.metadata.get("keywords", "")
    props.comments = ""
    props.last_modified_by = ""
    rtl_count = total = 0
    break_before = False
    last_rtl = True
    for page in doc.pages:
        parts = page_parts(page, layer, furniture)
        langs = page.line_languages if layer != "raw" else []
        if not any(any(line.strip() for line in lines) for _, lines in parts):
            continue
        paragraphs = []
        placed = False  # a table counts as content for the next page's break
        for block, lines in parts:
            if block is not None and block.kind == "table":
                if not paragraphs and break_before:  # the page break needs a paragraph before the table
                    paragraphs.append(out.add_paragraph())
                rtl = block.direction == "rtl"
                _table(out, table_grid(block, lines), rtl, font, bcp47(block.lang))
                placed = True
                last_rtl = rtl
                rtl_count += rtl
                total += 1
                continue
            items = (
                [
                    (None, line.strip(), langs[i] if len(langs) == len(lines) else "")
                    for i, line in enumerate(lines)
                    if line.strip()
                ]
                if block is None
                else [(block, join_lines(lines), block.lang)]
            )
            for blk, text, lang in items:
                if not text:
                    continue
                rtl = _direction(text)
                if rtl is None:  # page numbers and digits follow the text around them
                    rtl = last_rtl
                elif blk is not None and blk.kind != "furniture":
                    rtl = blk.direction == "rtl"
                last_rtl = rtl
                if blk is not None and blk.kind == "heading":
                    p = out.add_heading(level=min(max(blk.level, 1), 3))
                elif blk is not None and blk.kind == "list":
                    bare = _bullet(text)
                    # a bullet becomes the list style's own; a numbered item keeps its number
                    p = out.add_paragraph(style="List Bullet" if bare != text.lstrip() else "List Paragraph")
                    text = bare
                else:
                    p = out.add_paragraph()
                _fill(p, text, rtl, font, bcp47(lang))
                paragraphs.append(p)
                rtl_count += rtl
                total += 1
        if paragraphs and break_before:
            paragraphs[0].paragraph_format.page_break_before = True  # one PDF page, one DOCX page
        break_before = break_before or bool(paragraphs) or placed
    if total and rtl_count * 2 >= total:
        for section in out.sections:
            _insert(section._sectPr, "w:bidi", SECT_AFTER_BIDI)
    buf = io.BytesIO()
    out.save(buf)
    return buf.getvalue()
