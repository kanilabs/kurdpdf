"""Phase 9 layout: ruled tables as cells, and prose columns that share baselines."""

from __future__ import annotations

import io
import json

import docx
import pymupdf
import pytest
from docx.oxml.ns import qn

from kurdpdf import KurdPDF
from kurdpdf.cli import main
from kurdpdf.converters import table_grid, to_docx, to_markdown, to_txt
from kurdpdf.layout.order import order_page
from kurdpdf.layout.tables import assign
from kurdpdf.model import Block

from .test_resolution import glyph

HEADER = ["ناو", "شار", "ژمارە"]  # reading order: the first one is on the right
BODY = [["هەولێر", "کوردستان", "یەک"], ["سلێمانی", "بەرزایی", "دوو"]]
X = [100.0, 220.0, 340.0, 460.0]  # column rules, left to right
Y = [300.0, 330.0, 360.0, 390.0]  # row rules, top to bottom


def _html(page, rect, text, font):
    css = f"@font-face{{font-family:k;src:url({font.name});}}*{{font-family:k;font-size:12px;}}"
    page.insert_htmlbox(
        pymupdf.Rect(*rect), f'<p dir="rtl">{text}</p>', css=css, archive=pymupdf.Archive(str(font.parent))
    )


def _table_pdf(path, font, *, frame=False, one_cell=False):
    doc = pymupdf.open()
    page = doc.new_page()
    _html(page, (100, 200, 460, 260), "ئەمە بڕگەیەکی سەرەوەی خشتەکەیە", font)
    _html(page, (100, 420, 460, 480), "ئەمە بڕگەی خوارەوەیە", font)
    if one_cell:
        page.draw_rect(pymupdf.Rect(X[0], Y[0], X[-1], Y[-1]))
        _html(page, (X[0] + 4, Y[0] + 4, X[-1] - 4, Y[-1] - 4), "تەنها یەک بڕگە لە چوارچێوەدا", font)
    else:
        for x in X:
            page.draw_line((x, Y[0]), (x, Y[-1]))
        for y in Y:
            page.draw_line((X[0], y), (X[-1], y))
        for r, row in enumerate([HEADER, *BODY]):
            for c, word in enumerate(row):
                x1 = X[3 - c]  # column c in reading order counts from the right
                _html(page, (x1 - 116, Y[r] + 4, x1 - 4, Y[r + 1] - 2), word, font)
    if frame:
        page.draw_rect(page.rect)  # a page frame that touches every edge
    doc.save(path)
    return path


@pytest.fixture
def table_pdf(tmp_path, sorani_font):
    return _table_pdf(tmp_path / "table.pdf", sorani_font)


def _table(page) -> Block:
    (block,) = [b for b in page.blocks if b.kind == "table"]
    return block


def test_ruled_table_becomes_cells_in_reading_order(table_pdf):
    doc = KurdPDF(table_pdf, ocr="never").extract()
    page = doc.pages[0]
    block = _table(page)
    assert (block.rows, block.cols, len(block.cells), block.direction) == (3, 3, 9, "rtl")
    lines = page.best_text().split("\n")
    grid = table_grid(block, lines[block.start : block.end])
    assert grid == [HEADER, *BODY]
    kinds = [b.kind for b in page.blocks]
    assert kinds.index("table") == 1 and kinds.count("paragraph") == 2  # between the paragraphs


def test_table_exports(table_pdf):
    doc = KurdPDF(table_pdf, ocr="never").extract()
    assert "\t".join(HEADER) + "\n" + "\t".join(BODY[0]) in to_txt(doc)
    md = to_markdown(doc)
    assert "| " + " | ".join(HEADER) + " |\n|---|---|---|\n| " + " | ".join(BODY[0]) + " |" in md
    data = to_docx(doc)
    tables = docx.Document(io.BytesIO(data)).tables
    assert len(tables) == 1 and [c.text for c in tables[0].rows[0].cells] == HEADER
    assert tables[0]._tbl.tblPr.find(qn("w:bidiVisual")) is not None  # first column on the right
    assert to_txt(doc, layer="raw").count("\t") == 0  # the raw layer has no structure


def test_json_cells_and_no_tables_flag(table_pdf, tmp_path):
    out = tmp_path / "out"
    assert main([str(table_pdf), "--format", "json", "--out", str(out), "--ocr", "never"]) == 0
    blocks = json.loads((out / "table.json").read_text())["document"]["pages"][0]["blocks"]
    (block,) = [b for b in blocks if b["kind"] == "table"]
    assert block["rows"] == 3 and block["cols"] == 3 and len(block["cells"]) == 9
    assert all(len(c) == 4 for c in block["cells"]) and [0, 0] == block["cells"][0][:2]
    args = [str(table_pdf), "--format", "json", "--out", str(out), "--ocr", "never"]
    assert main([*args, "--no-tables", "--overwrite"]) == 0
    blocks = json.loads((out / "table.json").read_text())["document"]["pages"][0]["blocks"]
    assert all(b["kind"] != "table" and not b["cells"] for b in blocks)


def test_page_frame_and_one_box_are_not_tables(tmp_path, sorani_font):
    framed = KurdPDF(_table_pdf(tmp_path / "f.pdf", sorani_font, frame=True), ocr="never").extract()
    assert sum(b.kind == "table" for b in framed.pages[0].blocks) == 1  # the frame is ignored, the table kept
    boxed = KurdPDF(_table_pdf(tmp_path / "b.pdf", sorani_font, one_cell=True), ocr="never").extract()
    assert all(b.kind != "table" for b in boxed.pages[0].blocks)
    assert "تەنها" in boxed.pages[0].best_text()


def test_double_rules_and_merged_header_share_columns():
    # header cells sit between thin border strips (indices 1, 4); body cells start at 0, 3
    rows = [
        [(0, 0, 5, 30), (5, 0, 95, 15), (95, 0, 100, 30), (100, 0, 105, 30), (105, 0, 195, 15), (195, 0, 200, 15)],
        [None, (5, 15, 95, 30), None, None, (105, 15, 195, 30), None],
        [(0, 30, 100, 50), None, None, (100, 30, 200, 50), None, None],
        [(0, 50, 100, 70), None, None, (100, 50, 200, 70), None, None],
    ]
    glyphs = [glyph("ا", x, y=y) for x, y in [(40, 12), (140, 12), (40, 45), (140, 45), (40, 65), (140, 65)]]
    rest, tables = assign(glyphs, [((0, 0, 200, 70), rows)])
    assert not rest and len(tables) == 1
    t = tables[0]
    assert (t.rows, t.cols) == (3, 2) and sorted(t.cells) == [(r, c) for r in range(3) for c in range(2)]


# -- prose columns on shared baselines -----------------------------------------------------------

RIGHT = "ابتپجچحخ"
LEFT = "دذرزژسشص"


def _side(letters, x0, x1, rows=10, step=20.0, rhyme=None):
    out = []
    for r in range(rows):
        xs = [x0 + 6 * i for i in range(int((x1 - x0) // 6))]
        for i, x in enumerate(xs):
            ch = letters[(r * 3 + i * 5) % len(letters)]
            if rhyme and i < 2:  # the two leftmost glyphs end an RTL half line
                ch = rhyme(r)[i]
            out.append(glyph(ch, x, y=100 + r * step, fp=f"{ch}{r}{x}"))
    return out


def test_justified_prose_columns_on_shared_baselines_are_split():
    glyphs = _side(LEFT, 50, 250) + _side(RIGHT, 290, 490)
    lines = order_page(glyphs)
    assert len(lines) == 20
    assert all(set(line.text) <= set(RIGHT) for line in lines[:10])  # right column first
    assert all(set(line.text) <= set(LEFT) for line in lines[10:])


def test_rhymed_halves_stay_whole():
    pairs = ["دا", "رز", "سش", "صژ", "ذد", "زر", "شس", "ژص", "دز", "رس"]
    glyphs = _side(LEFT, 50, 250, rhyme=lambda r: pairs[r]) + _side(LEFT, 290, 490, rhyme=lambda r: pairs[r])
    assert len(order_page(glyphs)) == 10  # each half line rhymes with its partner (masnavi)
    same = _side(LEFT, 50, 250, rhyme=lambda r: "دا") + _side(RIGHT, 290, 490)
    assert len(order_page(same)) == 10  # every second half ends alike (ghazal)


def test_narrow_aligned_columns_stay_whole():
    glyphs = _side(LEFT, 50, 110) + _side(RIGHT, 140, 200)  # an unruled two-column list
    assert len(order_page(glyphs)) == 10
