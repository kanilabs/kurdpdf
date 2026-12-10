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
from kurdpdf.layout.order import _frames, order_page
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


# -- drawn frames and book pages (phase 40) ------------------------------------------------------


def _ragged(letters, x0, x1, rows=10, step=20.0):
    """RTL prose of a book page: every line starts at the right edge, some end short."""
    out = []
    for r in range(rows):
        start = x0 + (6 * (r % 4) * 8 if r % 3 else 0)
        for x in range(int(start), int(x1) - 5, 6):
            ch = letters[(r * 3 + x * 5) % len(letters)]
            out.append(glyph(ch, x, y=100 + r * step, fp=f"{ch}{r}{x}"))
    return out


def test_two_book_pages_with_wide_margins_are_split():
    # an imposed sheet: two pages 25 font sizes wide, 100 points apart, lines ragged on the left
    glyphs = _ragged(LEFT, 50, 350) + _ragged(RIGHT, 450, 750)
    lines = order_page(glyphs)
    assert len(lines) == 20 and all(set(line.text) <= set(RIGHT) for line in lines[:10])
    narrow = _ragged(LEFT, 50, 200) + _ragged(RIGHT, 300, 450)  # 12 font sizes, as far apart
    assert len(order_page(narrow)) == 10


def _filler_row(y, x0, x1):
    """A Word tab run: blank glyphs that write nothing, laid edge to edge."""
    return [glyph("", x, y=y, source="blank", fp=f"blank{y}{x}") for x in range(int(x0), int(x1), 6)]


def test_filler_rows_across_the_gutter_do_not_join_book_pages():
    # binchinekanikurd: a running head with a leader and the folios with a tab run between them
    # cross the gutter of an imposed sheet as rows of blank glyphs
    pages = _ragged(LEFT, 50, 350) + _ragged(RIGHT, 450, 750)
    head = [glyph("د", 50, y=70), glyph("ا", 744, y=70), *_filler_row(70, 56, 744)]
    folios = [glyph("١", 50, y=310), glyph("٢", 744, y=310), *_filler_row(310, 56, 744)]
    lines = order_page(pages + head + folios)
    body = [line for line in lines if len(line.text) > 2]
    assert len(body) == 20
    assert all(set(line.text) <= set(RIGHT) for line in body[:10])  # the right page first, whole
    assert all(set(line.text) <= set(LEFT) for line in body[10:])


def test_glyph_reaching_into_the_gutter_stays_on_its_side():
    # a wide title letter of the right page reaches into the gutter; a picture label sits inside it
    pages = _ragged(LEFT, 50, 350) + _ragged(RIGHT, 450, 750)
    title = [glyph("ب", 420, w=36, y=50), glyph("ت", 456, y=50)]
    label = [glyph("ز", 352, y=290, fp="label")]
    lines = order_page(pages + title + label)
    right = [line for line in lines if set(line.text) <= set(RIGHT)]
    assert lines[0].text == "تب" and len(right) == 11  # the title opens the right page
    assert all(set(line.text) <= set(LEFT) for line in lines[11:])


def test_framed_halves_are_read_one_after_the_other():
    # an imposed sheet: the top half holds an unruled table (rows read across), the bottom half two
    # columns on their own baselines; one gutter runs through both halves
    top = _side(LEFT, 50, 110, rows=6) + _side(RIGHT, 300, 360, rows=6)
    bottom = [
        glyph(letters[(r + i) % 8], x0 + 6 * i, y=y0 + r * 24, fp=f"b{x0}{r}{i}")
        for letters, x0, y0 in ((RIGHT, 300, 320), (LEFT, 50, 332))
        for r in range(6)
        for i in range(10)
    ]
    across = [
        len(set(line.text) & set(LEFT)) > 0 and len(set(line.text) & set(RIGHT)) > 0
        for line in order_page(top + bottom)
    ]
    assert sum(across) < 6  # one page: the shared gutter splits the table too
    lines = order_page(top + bottom, frames=[(40, 80, 370, 220), (40, 280, 370, 480)])
    assert all(set(line.text) & set(LEFT) and set(line.text) & set(RIGHT) for line in lines[:6])


def test_framed_table_columns_are_no_regions():
    # corpus/028: a phrasebook draws each column of its table in a frame; rows go on across frames
    glyphs = _side(LEFT, 50, 110) + _side(RIGHT, 140, 200)
    framed = order_page(glyphs, frames=[(40, 80, 120, 300), (130, 80, 210, 300)])
    assert [line.text for line in framed] == [line.text for line in order_page(glyphs)]


def test_framed_sidebar_follows_the_text_beside_it():
    text = [glyph("ب", x, y=100 + r * 20) for r in range(10) for x in range(50 if r < 2 or r > 5 else 160, 350, 6)]
    box = [glyph("د", x, y=y) for y in (150, 170, 190) for x in range(60, 140, 6)]
    lines = order_page(text + box, frames=[(55, 135, 145, 195)])
    assert [set(line.text) for line in lines] == [{"ب"}] * 6 + [{"د"}] * 3 + [{"ب"}] * 4


def test_frame_whose_lines_go_on_outside_is_no_region():
    # corpus/028: a highlight box over two lines, the first of which goes on in a box beside it
    text = [glyph("ب", x, y=100 + r * 20) for r in range(6) for x in range(50, 350, 6)]
    first = [glyph("د", x, y=300) for x in range(200, 350, 6)] + [glyph("د", x, y=300) for x in range(50, 150, 6)]
    second = [glyph("د", x, y=320) for x in range(200, 350, 6)]
    assert _frames(text + first + second, [(190, 285, 355, 325)]) == []


def test_frame_behind_part_of_a_line_is_no_region():
    text = [glyph("ب", x, y=100 + r * 20) for r in range(4) for x in range(50, 350, 6)]
    plain = [line.text for line in order_page(text)]
    assert [line.text for line in order_page(text, frames=[(100, 80, 200, 130)])] == plain


def test_frame_with_one_line_and_spaces_is_no_region():
    # corpus/050: a running head boxed with a row of spaces under it; read alone, its two
    # drawings merged into one line
    text = [glyph("ب", x, y=100 + r * 20) for r in range(8) for x in range(50, 350, 6)]
    head = [glyph("د", x, y=40) for x in range(100, 200, 6)]
    assert _frames(text + head + [glyph(" ", 120, y=55)], [(90, 25, 210, 60)]) == []
    assert len(_frames(text + head + [glyph("د", 120, y=55)], [(90, 25, 210, 60)])) == 1


def _covered_pdf(path, *, cover_after: bool, group: bool = False):
    """A heading drawn twice, once under an opaque white box (050's running head), body text below."""
    doc = pymupdf.open()
    page = doc.new_page()
    if not cover_after:
        page.draw_rect(pymupdf.Rect(60, 40, 300, 80), color=None, fill=(1, 1, 1))
    page.insert_text((72, 62), "Hidden heading", fontname="helv", fontsize=12)
    if cover_after:
        if group:  # a box behind a transparency group (it may carry a soft mask): not trusted
            page.draw_rect(pymupdf.Rect(60, 40, 300, 80), color=None, fill=(1, 1, 1), fill_opacity=0.999)
        else:
            page.draw_rect(pymupdf.Rect(60, 40, 300, 80), color=None, fill=(1, 1, 1))
    page.insert_text((77, 120), "Shown heading", fontname="helv", fontsize=12)
    page.insert_text((72, 200), "Body text stays", fontname="helv", fontsize=12)
    doc.save(path)
    return path


def test_text_under_an_opaque_box_drawn_later_is_invisible(tmp_path):
    page = KurdPDF(_covered_pdf(tmp_path / "c.pdf", cover_after=True), ocr="never").extract().pages[0]
    assert "Hidden" not in page.resolved
    assert "Shown heading" in page.resolved and "Body text stays" in page.resolved


def test_text_drawn_over_a_box_stays_visible(tmp_path):
    page = KurdPDF(_covered_pdf(tmp_path / "v.pdf", cover_after=False), ocr="never").extract().pages[0]
    assert "Hidden heading" in page.resolved


def test_translucent_box_does_not_hide_text(tmp_path):
    page = KurdPDF(_covered_pdf(tmp_path / "t.pdf", cover_after=True, group=True), ocr="never").extract().pages[0]
    assert "Hidden heading" in page.resolved


def test_hidden_chars_needs_a_flat_render(tmp_path):
    """The drawing order says covered, but ink shows in the render: the glyph is kept."""
    from kurdpdf.pdf import runs

    doc = pymupdf.open(_covered_pdf(tmp_path / "c.pdf", cover_after=True))
    page = doc[0]
    spans = page.get_texttrace()
    assert runs.hidden_chars(page, spans)  # the heading under the box
    page.insert_text((72, 62), "INKDRAWNONTOPOFIT", fontname="helv", fontsize=12)  # after the box, no gaps
    spans = page.get_texttrace()
    hidden = runs.hidden_chars(page, spans)
    first = next(i for i, s in enumerate(spans) if "".join(chr(c[0]) for c in s["chars"]).startswith("Hidden"))
    assert not any(i == first and spans[i]["chars"][j][0] > 32 for i, j in hidden)


def _clipped_pdf(path):
    """A text box's overflow written below it and cut by its clip path (Word text boxes, ZK02 p12)."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 62), "Shown line", fontname="helv", fontsize=12)
    font = next(name for name in page.get_fonts() if name)[4]
    stream = (
        f"q 60 760 m 300 760 l 300 800 l 60 800 l h W n BT /{font} 12 Tf 72 700 Td (Clipped copy) Tj ET Q"
    ).encode()
    page.clean_contents()  # one content stream, every insert wrapped in q ... Q
    xref = page.get_contents()[0]
    doc.update_stream(xref, doc.xref_stream(xref) + b"\n" + stream)
    page.insert_text((72, 200), "Body text stays", fontname="helv", fontsize=12)
    doc.save(path)
    return path


def test_text_cut_away_by_a_clip_path_is_invisible(tmp_path):
    from kurdpdf.pdf import runs

    path = _clipped_pdf(tmp_path / "clip.pdf")
    page = pymupdf.open(path)[0]
    assert "Clipped copy" in "".join(chr(c[0]) for s in page.get_texttrace() for c in s["chars"])
    assert runs.clipped_chars(page, page.get_texttrace())
    resolved = KurdPDF(path, ocr="never").extract().pages[0].resolved
    assert "Clipped" not in resolved and "copy" not in resolved
    assert "Shown line" in resolved and "Body text stays" in resolved


def test_unclipped_page_has_no_clipped_chars(tmp_path):
    from kurdpdf.pdf import runs

    page = pymupdf.open(_covered_pdf(tmp_path / "c.pdf", cover_after=False))[0]
    assert runs.clipped_chars(page, page.get_texttrace()) == set()
