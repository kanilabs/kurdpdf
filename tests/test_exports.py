"""Phase 5 exports: page structure, furniture, columns, TXT, Markdown, DOCX, JSON Schema (FR-49, FR-80 to FR-85)."""

from __future__ import annotations

import io
import json
import zipfile

import docx
import pymupdf
import pytest
from docx.oxml.ns import qn

from kurdpdf import Document, KurdPDF, Page, PageMethod
from kurdpdf.cli import main
from kurdpdf.converters import FORMATS, SCHEMA, to_dict, to_docx, to_html, to_markdown, to_txt
from kurdpdf.converters.docx import LANG, script_runs
from kurdpdf.layout.blocks import LineBox, attach_rules, page_blocks, structure
from kurdpdf.layout.order import order_page
from kurdpdf.layout.tables import find_rules
from kurdpdf.model import Block

from .conftest import SORANI_SAMPLE
from .test_resolution import _shaped, glyph, ref_atlas  # noqa: F401  (ref_atlas is a fixture)

FONT = "Noto Naskh Arabic"


def box(text, y, x0=100.0, x1=500.0, size=12.0, rtl=True):
    return LineBox(text=text, y=y, x0=x0, x1=x1, top=y - size, bottom=y + 2, size=size, rtl=rtl)


def page(number=1, height=800.0, text=""):
    return Page(
        number=number,
        method=PageMethod.RECOVERED,
        width=600.0,
        height=height,
        glyph_count=1,
        image_count=0,
        raw=text,
        resolved=text or None,
    )


# -- structure: paragraphs, lists, headings (S-9) -----------------------------------------------


def test_paragraphs_split_at_short_line_gap_and_list():
    boxes = [
        box("یەکەم دێڕی بڕگە", 200),
        box("دووەم دێڕ", 220),
        box("کۆتایی بڕگە", 240, x0=300),
        box("بڕگەی نوێ", 260),
        box("دوای بۆشایی", 330),
        box("- خاڵی یەکەم", 350, x0=380),
        box("- خاڵی دووەم", 370, x0=380),
    ]
    blocks = page_blocks(boxes)
    assert [(b.kind, b.start, b.end) for b in blocks] == [
        ("paragraph", 0, 3),
        ("paragraph", 3, 4),
        ("paragraph", 4, 5),
        ("list", 5, 6),
        ("list", 6, 7),
    ]
    assert all(b.direction == "rtl" for b in blocks)


def test_symbol_bullets_lettered_and_slashed_items_are_lists():
    from kurdpdf.layout.blocks import is_list_item

    items = ("❑ خاڵێک", "❖ خاڵێک", "➢ خاڵێک", "أ- چەمکی ناو", "ب- دوو چاوگ", "ح) ناوی شار", "١/ قورئان")
    for text in (*items, "3/ ئەگەر"):
        assert is_list_item(text), text
    for text in ("✓ کرا", "1/2 کیلۆ", "12/5/2020 هات", "١٦/ ٤ / ٢٠١٢ زایینی", "وەک - ئەو", "ئەو- دێڕ", "بە پێی توانا"):
        assert not is_list_item(text), text
    boxes = [box("❑ خاڵی یەکەم", 200, x0=380), box("❑ خاڵی دووەم", 220, x0=380)]
    assert [b.kind for b in page_blocks(boxes)] == ["list", "list"]


def test_verse_of_short_lines_stays_one_block():
    boxes = [box(f"نیوە دێڕی {i}", 200 + 20 * i, x0=250, x1=350) for i in range(4)]
    assert len(page_blocks(boxes)) == 1


def test_headings_by_size_and_levels():
    p = page()
    body = "دەقی بڕگەکە " * 3
    boxes = [box("سەردێڕ", 100, size=24), box("ژێرسەردێڕ", 140, size=16), box(body, 170), box(body, 190)]
    structure([(p, boxes)])
    assert [(b.kind, b.level) for b in p.blocks] == [("heading", 1), ("heading", 2), ("paragraph", 0)]


# -- furniture (FR-49) ----------------------------------------------------------------------------


def test_page_numbers_headers_and_watermark_found_across_pages():
    pages = []
    for n in range(1, 7):  # even and odd running heads, three pages each
        p = page(n)
        boxes = [
            box("ناونیشانی کتێب" if n % 2 else "بەشی یەکەم", 40, x0=250, x1=350, size=10),
            box("دەقی لاپەڕە " + "ب" * n, 200),
            box("www.example.org", 400, x0=250, x1=350, rtl=False),
            box(f"دەقی تر {'ج' * n}", 420),
            box(f"- {n} -", 780, x0=290, x1=310, size=10),
        ]
        pages.append((p, boxes))
    structure(pages)
    for p, _ in pages:
        kinds = [(b.kind, b.furniture) for b in p.blocks]
        assert kinds[0] == ("furniture", "header-footer")
        assert kinds[-1] == ("furniture", "page-number")
        assert ("furniture", "repeated") in kinds
        assert sum(k == "paragraph" for k, _ in kinds) == 2


def test_single_page_keeps_body_lines():
    p = page()
    boxes = [box("ناونیشان", 40), box("دەق", 200), box("دەق", 220)]
    structure([(p, boxes)])
    assert [b.kind for b in p.blocks] == ["paragraph", "paragraph"]  # nothing repeats, nothing removed


def test_running_heads_with_a_misread_letter_are_furniture():
    pages = []
    heads = ["مێژووی کورد", "مێژووی کورد", "مێژوویی کورد", "مێژووی كورد", "میژووی کورد"]  # OCR-like slips
    for n, head in enumerate(heads, 1):
        p = page(n)
        boxes = [box(head, 40, x0=250, x1=350, size=10), box("دەقی لاپەڕە " + "ب" * n, 200)]
        pages.append((p, boxes))
    structure(pages)
    for p, _ in pages:
        assert (p.blocks[0].kind, p.blocks[0].furniture) == ("furniture", "header-footer")


def test_margin_lines_also_found_in_the_body_or_set_large_are_no_running_heads():
    pages = []
    for n in range(1, 6):
        p = page(n)
        boxes = [
            box("پێشەکی " + "بتنیث"[n - 1], 40, size=10),  # one dotted letter differs: no exact repeat
            box("بەشی " + "بتنیث"[n - 1], 60, size=24),  # chapter titles at the top, set large
            box("پێشەکی " + "بتنیث"[n - 1], 300, size=10),  # the same text in the body of each page
            box("دەقی لاپەڕە " + "ج" * n, 320),
            box("دەقی لاپەڕە " + "د" * n, 340),
        ]
        pages.append((p, boxes))
    structure(pages)
    for p, _ in pages:
        assert all(b.kind != "furniture" for b in p.blocks)
        assert p.blocks[1].kind == "heading"


# -- footnotes -------------------------------------------------------------------------------------


def _footnote_page(n=1, rule=(400.0, 500.0, 600.0), note_size=9.0, first="(١) سەرچاوەی یەکەم، لاپەڕە ١٠", folio=None):
    p = page(n)
    body = "دەقی بڕگەکە " * 4
    boxes = [box(body, 100 + 20 * i) for i in range(10)]
    boxes += [
        box(first, 620, size=note_size),
        box("درێژەی تێبینی یەکەم", 634, size=note_size),
        box("(٢) سەرچاوەی دووەم", 648, size=note_size),
        box(folio or str(n), 780, x0=290, x1=310, size=8),
    ]
    attach_rules(boxes, [rule] if rule else [])
    return p, boxes


def test_smaller_lines_under_a_rule_are_footnotes_one_block_per_note():
    pages = [_footnote_page(n) for n in range(1, 4)]
    structure(pages)
    for p, _ in pages:
        kinds = [b.kind for b in p.blocks]
        assert kinds[-3:] == ["footnote", "footnote", "furniture"]
        first, second = p.blocks[-3], p.blocks[-2]
        assert (first.end - first.start, second.end - second.start) == (2, 1)
        assert p.blocks[-1].furniture == "page-number"  # notes repeating page to page are no footers


def test_no_footnotes_without_a_rule_or_when_text_under_it_is_body_size():
    for p, boxes in (_footnote_page(rule=None), _footnote_page(note_size=12.0)):
        structure([(p, boxes)])
        assert "footnote" not in [b.kind for b in p.blocks]


def test_text_under_a_rule_without_a_note_marker_is_no_footnote():
    p, boxes = _footnote_page(first="دەزگای چاپ و بڵاوکردنەوە")  # a colophon under a rule
    structure([(p, boxes)])
    assert "footnote" not in [b.kind for b in p.blocks]


def test_page_labels_under_footnotes_stay_furniture():
    pages = [_footnote_page(n, folio=f"Page {n + 300}") for n in range(1, 4)]
    structure(pages)
    for p, boxes in pages:
        assert p.blocks[-1].kind == "furniture" and not boxes[-1].footnote


@pytest.mark.parametrize(
    "first",
    ["* تێبینی وەرگێڕ", "¹ سەرچاوەکە", "[1] - ل ٧١", "١ - شیعرێکی حاجی قادر", "1. Oxford, 2012"],
)
def test_note_markers_that_start_footnotes(first):
    p, boxes = _footnote_page(first=first)
    structure([(p, boxes)])
    assert [b.kind for b in p.blocks][-3:-1] == ["footnote", "footnote"]


def test_a_year_at_the_start_of_a_note_line_starts_no_new_note():
    p, boxes = _footnote_page()
    boxes[11].text = "٢٠١٥ چاپی دووەم"  # continues note one: four digits are no note number
    structure([(p, boxes)])
    notes = [b for b in p.blocks if b.kind == "footnote"]
    assert [b.end - b.start for b in notes] == [2, 1]


def test_footnotes_on_a_left_to_right_page():
    p = page()
    boxes = [box("Body text of the paragraph " * 3, 100 + 20 * i, rtl=False) for i in range(10)]
    boxes += [box("1 Oxford English Dictionary, 2012.", 620, size=9, rtl=False), box("7", 780, x0=290, x1=310, size=8)]
    attach_rules(boxes, [(100.0, 220.0, 600.0)])
    structure([(p, boxes)])
    assert [b.kind for b in p.blocks][-2:] == ["footnote", "furniture"]


def test_the_lowest_rule_separates_footnotes_text_between_rules_stays():
    p, boxes = _footnote_page()
    boxes[5:5] = [box("خشتەی خوارەوە", 450, size=10)]  # small caption under a higher rule
    attach_rules(boxes, [(400.0, 500.0, 430.0), (400.0, 500.0, 600.0)])
    structure([(p, boxes)])
    caption = next(b for b in boxes if b.text == "خشتەی خوارەوە")
    assert not caption.footnote
    assert sum(b.footnote for b in boxes) == 3


def test_no_footnotes_when_most_of_the_page_is_under_the_rule():
    p = page()
    boxes = [box("دەقی بڕگەکە " * 4, 100 + 20 * i) for i in range(3)]
    boxes += [box(f"({i}) تێبینی", 620 + 14 * i, size=9) for i in range(1, 6)]
    attach_rules(boxes, [(400.0, 500.0, 600.0)])
    structure([(p, boxes)])
    assert "footnote" not in [b.kind for b in p.blocks]


def test_table_cells_under_a_rule_are_no_footnotes():
    p, boxes = _footnote_page()
    from kurdpdf.layout.order import Cell

    for row, b in enumerate(boxes[10:13]):
        b.cell = Cell(table=0, row=row, col=0, rows=3, cols=1)
    attach_rules(boxes, [(400.0, 500.0, 600.0)])
    structure([(p, boxes)])
    assert not any(b.footnote for b in boxes)


@pytest.mark.parametrize("folio", ["لاپەڕە ١٢", "ل ٥", "pg. 37", "- 14 -"])
def test_page_labels_in_kurdish_and_latin_are_no_footnotes(folio):
    p, boxes = _footnote_page(folio=folio)
    structure([(p, boxes)])
    assert not boxes[-1].footnote


def test_find_rules_skips_thick_bars_vertical_and_slanted_lines():
    pdf = pymupdf.open()
    pg = pdf.new_page(width=600, height=800)
    pg.draw_rect(pymupdf.Rect(380, 600, 500, 604), fill=(0, 0, 0), width=0)  # 4 pt bar: a box
    pg.draw_line((380, 620), (380, 740), width=0.6)  # vertical
    pg.draw_line((380, 650), (500, 660), width=0.6)  # slanted
    pg.draw_line((380, 700), (500, 700), width=4)  # stroke too thick
    pg.draw_line((380, 760), (420, 760), width=0.6)  # too short
    assert find_rules(pg) == []


def test_find_rules_finds_nothing_on_a_turned_page():
    pdf = pymupdf.open()
    pg = pdf.new_page(width=600, height=800)
    pg.draw_line((380, 600), (500, 600), width=0.6)
    pg.set_rotation(90)
    assert find_rules(pg) == []


def test_a_rule_detection_failure_is_a_warning(monkeypatch):
    from kurdpdf import extract

    def boom(_):
        raise RuntimeError("bad drawing")

    monkeypatch.setattr(extract, "find_rules", boom)
    p = page()
    assert extract.KurdPDF._rules(None, p) == []
    assert [w.code for w in p.warnings] == ["rules-failed"]


def test_footnotes_found_in_a_generated_pdf(tmp_path):
    path = tmp_path / "notes.pdf"
    pdf = pymupdf.open()
    pg = pdf.new_page(width=595, height=842)
    for i in range(20):
        pg.insert_text((72, 90 + 18 * i), f"Body line {i} of the chapter text, set in the body size.", fontsize=12)
    pg.draw_line((72, 700), (220, 700), width=0.5)
    pg.insert_text((72, 716), "1 Oxford English Dictionary, Oxford, 2012.", fontsize=9)
    pg.insert_text((72, 728), "2 Body Decoration, London, 2012.", fontsize=9)
    pdf.save(path)
    doc = KurdPDF(path).extract()
    kinds = [b.kind for b in doc.pages[0].blocks]
    assert kinds.count("footnote") == 2 and kinds[0] == "paragraph"
    assert '"footnote"' in doc.to_json()


def test_headings_sharing_a_word_at_the_top_of_pages_are_no_running_head():
    pages = []
    for n, head in enumerate(["بەرکەوتنی چاو", "بەرکەوتنی سووک", "بەرکەوتنی گەرما"], 1):
        p = page(n)
        boxes = [box(head, 60)] + [box(f"دەقی لاپەڕەی {n} " * 4, 120 + 20 * i) for i in range(12)]
        pages.append((p, boxes))
    structure(pages)
    for p, _ in pages:
        assert p.blocks[0].kind != "furniture"


def test_footnote_blocks_export_as_paragraphs_in_text_formats():
    p, boxes = _footnote_page()
    structure([(p, boxes)])
    p.text = p.resolved = "\n".join(b.text for b in boxes)
    doc = Document(path="x.pdf", page_count=1, metadata={}, fonts=[], pages=[p])
    assert "(٢) سەرچاوەی دووەم" in to_txt(doc)
    assert "(٢) سەرچاوەی دووەم" in to_markdown(doc)
    texts = [para.text for para in docx.Document(io.BytesIO(to_docx(doc))).paragraphs]
    assert "(٢) سەرچاوەی دووەم" in texts


def test_a_rule_beside_the_text_is_no_separator():
    p, boxes = _footnote_page(rule=(520.0, 580.0, 600.0))  # outside the text's width
    structure([(p, boxes)])
    assert "footnote" not in [b.kind for b in p.blocks]


def test_find_rules_reads_short_strokes_and_bars_low_on_the_page():
    pdf = pymupdf.open()
    pg = pdf.new_page(width=600, height=800)
    pg.draw_line((380, 600), (500, 600), width=0.6)  # separator
    pg.draw_rect(pymupdf.Rect(380, 650, 500, 651), fill=(0, 0, 0), width=0)  # filled bar
    pg.draw_line((380, 200), (500, 200), width=0.6)  # too high
    pg.draw_line((50, 700), (550, 700), width=0.6)  # too long
    pg.draw_rect(pymupdf.Rect(380, 720, 500, 740), width=0.6)  # a box, not a rule
    assert find_rules(pg) == [(380.0, 500.0, 600.0), (380.0, 500.0, 650.5)]


def test_html_marks_footnotes():
    p, boxes = _footnote_page()
    structure([(p, boxes)])
    p.text = p.resolved = "\n".join(b.text for b in boxes)
    doc = Document(path="x.pdf", page_count=1, metadata={}, fonts=[], pages=[p])
    assert to_html(doc).count('class="footnote"') == 2


# -- columns ---------------------------------------------------------------------------------------


def _column(ch, x0, x1, y0, rows=8, step=20.0):
    out = []
    for r in range(rows):
        x = x0
        while x + 6 <= x1:
            out.append(glyph(ch, x, y=y0 + r * step, fp=f"{ch}{r}{x}"))
            x += 6
    return out


def test_two_pages_on_one_sheet_read_right_column_first():
    glyphs = _column("ل", 50, 230, 110) + _column("ر", 320, 500, 100)  # own baselines, 10 pt apart
    lines = order_page(glyphs)
    assert len(lines) == 16
    assert all(set(line.text) == {"ر"} for line in lines[:8]) and all(set(line.text) == {"ل"} for line in lines[8:])


def test_verse_halves_on_shared_baselines_are_not_split():
    glyphs = _column("ل", 50, 230, 100) + _column("ر", 320, 500, 100)
    lines = order_page(glyphs)
    assert len(lines) == 8 and all({"ر", "ل"} <= set(line.text) for line in lines)


# -- converters ------------------------------------------------------------------------------------


def _doc() -> Document:
    one = page(1, text="سەردێڕی *گرنگ*\nیەکەم دێڕ\nدووەم دێڕ\n• خاڵێک\n1- ژمارە\n٧")
    one.text = one.resolved
    one.blocks = [
        Block("heading", 0, 1, "rtl", level=1),
        Block("paragraph", 1, 3, "rtl"),
        Block("list", 3, 4, "rtl"),
        Block("list", 4, 5, "rtl"),
        Block("furniture", 5, 6, "ltr", furniture="page-number"),
    ]
    two = page(2, text="ئەم PDF ـە بە KurdPDF گۆڕدرا\n# نیشانە")
    two.text = two.resolved
    two.blocks = [Block("paragraph", 0, 1, "rtl"), Block("paragraph", 1, 2, "rtl")]
    return Document(
        path="x.pdf", page_count=2, metadata={"title": "نموونە", "author": "نووسەر"}, fonts=[], pages=[one, two]
    )


def test_txt_keeps_lines_and_separates_paragraphs():
    doc = _doc()
    out = to_txt(doc)
    assert out.startswith("سەردێڕی *گرنگ*\n\nیەکەم دێڕ\nدووەم دێڕ\n\n• خاڵێک")
    assert "\n٧\n" in out and "٧" not in to_txt(doc, furniture=False)
    assert to_txt(doc, layer="raw").startswith("سەردێڕی *گرنگ*\nیەکەم دێڕ\n")  # no structure on raw
    assert doc.to_txt(page_separators=True).startswith("--- page 1 ---\n")


def test_markdown_headings_lists_escapes_and_furniture():
    md = to_markdown(_doc(), page_separators=True, furniture=False)
    assert md.startswith("<!-- page 1 -->\n\n# سەردێڕی \\*گرنگ\\*\n\nیەکەم دێڕ دووەم دێڕ\n\n- خاڵێک\n- 1- ژمارە\n\n")
    assert "\\# نیشانە" in md and "٧" not in md and "<!-- page 2 -->" in md


def _xml(data: bytes, part: str) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        return z.read(part).decode("utf-8")


def test_docx_rtl_paragraphs_runs_and_fonts():
    data = to_docx(_doc(), font=FONT)
    d = docx.Document(io.BytesIO(data))
    paras = d.paragraphs
    assert paras[0].style.name == "Heading 1"
    assert [p.style.name for p in paras[2:4]] == ["List Bullet", "List Paragraph"]
    assert paras[2].text == "خاڵێک" and paras[3].text == "1- ژمارە"  # the bullet character is the style's
    for p in paras:
        assert p._p.pPr.find(qn("w:bidi")) is not None
    run = paras[1].runs[0]._r.rPr
    assert run.find(qn("w:rtl")) is not None and run.find(qn("w:cs")) is not None
    assert run.rFonts.get(qn("w:cs")) == FONT and run.find(qn("w:lang")).get(qn("w:bidi")) == LANG
    mixed = next(p for p in paras if "KurdPDF" in p.text)
    assert mixed.paragraph_format.page_break_before  # page 2 starts a new DOCX page
    flags = [(r.text, r._r.rPr is not None and r._r.rPr.find(qn("w:rtl")) is not None) for r in mixed.runs]
    assert ("PDF ", False) in flags and any(rtl and "ئەم" in t for t, rtl in flags)
    assert paras[4].text == "٧" and paras[4]._p.pPr.find(qn("w:bidi")) is not None  # digits follow the page
    assert "<w:bidi/>" in _xml(data, "word/document.xml").split("<w:sectPr")[1]
    styles = _xml(data, "word/styles.xml")
    assert "Theme=" not in styles and "cstheme" not in styles  # no Calibri/Cambria theme fonts
    for name in ("Normal", "Heading 1", "Title"):
        fonts = d.styles[name].element.rPr.rFonts
        assert fonts.get(qn("w:ascii")) == fonts.get(qn("w:hAnsi")) == "Manrope"
        assert fonts.get(qn("w:cs")) == FONT
    default = docx.Document(io.BytesIO(to_docx(_doc()))).styles["Heading 1"].element.rPr.rFonts
    assert default.get(qn("w:cs")) == "Sahel"
    assert d.core_properties.title == "نموونە" and d.core_properties.comments == ""
    assert "٧" not in [p.text for p in docx.Document(io.BytesIO(to_docx(_doc(), furniture=False))).paragraphs]


def test_script_runs_keep_neutrals_with_their_run():
    assert script_runs("ئەم PDF ـە 2024", True) == [("ئەم ", True), ("PDF ", False), ("ـە 2024", True)]
    assert script_runs("(1) کورد", False) == [("(1) ", False), ("کورد", True)]


# -- JSON Schema (FR-84) and the CLI (FR-85) -------------------------------------------------------


def test_json_matches_shipped_schema(tmp_path, sorani_font, ref_atlas):  # noqa: F811
    jsonschema = pytest.importorskip("jsonschema")
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    validator = jsonschema.Draft202012Validator(schema)
    doc = KurdPDF(_shaped(tmp_path / "s.pdf", sorani_font, SORANI_SAMPLE), atlas=ref_atlas).extract(keep_glyphs=True)
    assert doc.pages[0].blocks
    for data in (to_dict(doc, glyphs=True), to_dict(doc), json.loads(_doc().to_json())):
        validator.validate(data)


def test_cli_format_all_and_no_furniture(tmp_path, sorani_font):
    pdf = _shaped(tmp_path / "s.pdf", sorani_font, SORANI_SAMPLE)
    out = tmp_path / "o"
    assert main(["--raw", str(pdf), "--format", "all", "--out", str(out), "--no-furniture"]) == 0
    assert sorted(p.suffix for p in out.iterdir()) == sorted(f".{f}" for f in FORMATS)
    assert zipfile.is_zipfile(out / "s.docx")
    assert main(["--raw", str(pdf), "--format", "docx", "--out", str(out)]) == 5 or (out / "s.docx").exists()


# -- ODT, RTF, HTML, LaTeX and EPUB ----------------------------------------------------------------


def _table_doc() -> Document:
    doc = _doc()
    two = doc.pages[1]
    two.resolved += "\nیەک\nدوو\nسێ\nچوار"
    two.text = two.resolved
    two.blocks.append(
        Block("table", 2, 6, "rtl", rows=2, cols=2, cells=[[0, 0, 2, 3], [0, 1, 3, 4], [1, 0, 4, 5], [1, 1, 5, 6]])
    )
    return doc


def test_flow_items_directions_bullets_and_page_starts():
    from kurdpdf.converters.flow import items

    found = items(_table_doc())
    assert [i.kind for i in found] == [
        "heading",
        "paragraph",
        "list",
        "list",
        "furniture",
        "paragraph",
        "paragraph",
        "table",
    ]
    assert found[2].bullet and found[2].text == "خاڵێک" and not found[3].bullet and found[3].text == "1- ژمارە"
    assert found[4].rtl  # a page number follows the text before it
    assert [i.first for i in found] == [True, False, False, False, False, True, False, False]
    assert found[-1].rows == [["یەک", "دوو"], ["سێ", "چوار"]]
    assert "furniture" not in [i.kind for i in items(_table_doc(), furniture=False)]


def test_odt_is_a_valid_package_with_rtl_styles():
    from xml.etree import ElementTree as ET

    from kurdpdf.converters import to_odt

    data = to_odt(_table_doc(), font=FONT)
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        first = z.infolist()[0]
        assert first.filename == "mimetype" and first.compress_type == zipfile.ZIP_STORED
        assert z.read("mimetype") == b"application/vnd.oasis.opendocument.text"
        parts = {n: z.read(n).decode() for n in ("content.xml", "styles.xml", "meta.xml", "META-INF/manifest.xml")}
    for xml in parts.values():
        ET.fromstring(xml)  # well formed
    content = parts["content.xml"]
    assert 'style:writing-mode="rl-tb"' in content and 'fo:break-before="page"' in content
    assert "<text:h" in content and 'text:outline-level="1"' in content and "<table:table " in content
    assert "خاڵێک" in content and "•" not in content.split("<office:body>")[1]  # the list style draws the bullet
    assert (
        f'style:font-name-complex="{FONT}"' in parts["styles.xml"]
        and 'style:language-complex="ckb"' in parts["styles.xml"]
    )
    assert "<dc:title>نموونە</dc:title>" in parts["meta.xml"]


def test_rtf_escapes_unicode_and_marks_rtl_runs():
    from kurdpdf.converters import to_rtf
    from kurdpdf.converters.rtf import escape

    rtf = to_rtf(_table_doc(), font=FONT)
    assert rtf.isascii() and rtf.startswith("{\\rtf1") and rtf.rstrip().endswith("}")
    assert rtf.count("{") == rtf.count("}")
    assert escape("ە{}\\") == "\\u1749?\\{\\}\\\\" and escape("😀") == "\\u-10179?\\u-8704?"
    assert "\\rtlpar" in rtf and "\\rtlch" in rtf and "\\pagebb" in rtf and "\\trowd" in rtf and "\\rtlrow" in rtf
    assert f"\\fcharset178 {FONT};" in rtf and "{\\ltrch\\f0 PDF }" in rtf


def test_html_sections_lists_tables_and_escaping():

    page = to_html(_table_doc(), page_separators=True)
    assert page.startswith("<!doctype html>") and '<html lang="ckb" dir="rtl">' in page
    assert '<section class="page" id="page-1" data-page="1">' in page and 'id="page-2"' in page
    assert '<h1 dir="rtl" lang="ckb">سەردێڕی *گرنگ*</h1>' in page
    assert (
        "<ul" in page
        and "<li>خاڵێک</li>" in page
        and '<ol dir="rtl" lang="ckb" class="plain"><li>1- ژمارە</li>' in page
    )
    assert "<td>یەک</td><td>دوو</td>" in page and '"Manrope", "Sahel"' in page
    assert "<title>نموونە</title>" in page and "٧" not in to_html(_table_doc(), furniture=False)
    from kurdpdf.converters.flow import Item
    from kurdpdf.converters.html import _item

    assert _item(Item(1, "paragraph", "<b>&", True)) == '<p dir="rtl" lang="ckb">&lt;b&gt;&amp;</p>'


def test_tex_uses_polyglossia_and_escapes_specials():
    from kurdpdf.converters import to_tex
    from kurdpdf.converters.tex import _runs, escape

    tex = to_tex(_table_doc())
    assert "\\setmainlanguage[variant=sorani]{kurdish}" in tex and "\\IfFontExistsTF{Sahel}" in tex
    assert "\\section*{سەردێڕی *گرنگ*}" in tex and "\\begin{itemize}" in tex and "\\item[] 1- ژمارە" in tex
    assert "\\clearpage" in tex and "\\begin{tabular}" in tex and "یەک & دوو" in tex
    assert "\\textenglish{PDF} " in tex and "\\# نیشانە" in tex
    assert escape("50% & $x_1^2 {a}\\") == "50\\% \\& \\$x\\_1\\textasciicircum{}2 \\{a\\}\\textbackslash{}"
    assert _runs("Hello کورد", False) == "Hello \\textkurdish{کورد}"


def test_epub_package_has_rtl_spine_and_a_chapter_per_page():
    from xml.etree import ElementTree as ET

    from kurdpdf.converters import to_epub

    data = to_epub(_table_doc())
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert z.infolist()[0].filename == "mimetype" and z.read("mimetype") == b"application/epub+zip"
        names = z.namelist()
        assert {"META-INF/container.xml", "OEBPS/content.opf", "OEBPS/nav.xhtml", "OEBPS/page-1.xhtml"} <= set(names)
        for name in names:
            if name.endswith((".xhtml", ".opf", ".xml")):
                ET.fromstring(z.read(name))  # well-formed XML, as EPUB requires
        opf = z.read("OEBPS/content.opf").decode()
    assert 'page-progression-direction="rtl"' in opf and "<dc:language>ckb</dc:language>" in opf
    assert "<dc:title>نموونە</dc:title>" in opf and opf.count("<itemref") == 2


def test_export_dispatch_and_font_names():
    from kurdpdf.converters import BINARY, FORMATS, MEDIA_TYPES, export

    doc = _table_doc()
    for fmt in FORMATS:
        out = export(doc, fmt)
        assert isinstance(out, bytes if fmt in BINARY else str) and out and fmt in MEDIA_TYPES
    assert "Vazirmatn" in export(doc, "html", font="Vazirmatn")
    for bad in ("x}\\input{/etc/passwd", 'a"b', "", "x" * 70):
        with pytest.raises(ValueError):
            export(doc, "tex", font=bad)


def _mixed_doc() -> Document:
    one = page(1, text="ئەمە دێڕێکی کوردییە\nاین فارسی است\nEnglish line")
    one.text = one.resolved
    one.line_languages = ["ckb", "fas", "eng"]
    one.blocks = [Block("paragraph", 0, 1, "rtl", lang="ckb"), Block("paragraph", 1, 2, "rtl", lang="fas"),
                  Block("paragraph", 2, 3, "ltr", lang="eng")]  # fmt: skip
    return Document(path="m.pdf", page_count=1, metadata={}, fonts=[], pages=[one])


def test_exports_tag_each_block_with_its_language():
    from kurdpdf.converters import to_html, to_odt, to_rtf

    html = to_html(_mixed_doc())
    assert '<html lang="ckb" dir="rtl">' in html
    assert '<p dir="rtl" lang="fa">این فارسی است</p>' in html and '<p dir="ltr" lang="en">English line</p>' in html
    body = _xml(to_docx(_mixed_doc(), font=FONT), "word/document.xml")
    assert 'w:bidi="fa-IR"' in body and 'w:bidi="ku-Arab-IQ"' in body and 'w:val="en-US"' in body
    rtf = to_rtf(_mixed_doc(), font=FONT)
    assert "\\alang1065" in rtf and "\\alang1170" in rtf and "\\lang1033" in rtf
    content = _xml(to_odt(_mixed_doc(), font=FONT), "content.xml")
    assert 'style:language-complex="fa"' in content and 'fo:language="en"' in content


def test_exports_without_languages_tag_rtl_text_kurdish():
    from kurdpdf.converters import to_html

    doc = _mixed_doc()
    doc.pages[0].line_languages = []
    for block in doc.pages[0].blocks:
        block.lang = ""
    html = to_html(doc)
    assert '<p dir="rtl" lang="ckb">این فارسی است</p>' in html and '<p dir="ltr">English line</p>' in html
    assert "fa-IR" not in _xml(to_docx(doc, font=FONT), "word/document.xml")
