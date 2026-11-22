# KurdPDF

Get correct Central Kurdish (Sorani, `ckb`) text out of PDFs.

Copying text from many Kurdish PDFs gives Latin gibberish, reversed or disconnected letters, or empty boxes. The cause is the fonts: legacy Latin-mapped fonts (Ali-K, Ali-A and others), presentation-form text, broken ToUnicode maps, opaque Type 3 fonts, and scanned pages. KurdPDF inspects every font in the PDF, identifies glyphs by their outlines with HarfBuzz, and picks the right way to recover each one.

## Status

Phase 6 (OCR). What works now:

- Validation of the input PDF.
- A font census that assigns each font a class (C1–C6, latin). It also catches ToUnicode maps that disagree with the font's own joining forms.
- A glyph atlas built from Unicode reference fonts you supply (`kurdpdf atlas build`). Glyphs are matched by outline. ToUnicode values are checked against the atlas and corrected when they name a different letter.
- Reading order rebuilt from glyph positions: lines, word spaces, ZWNJ, mixed right-to-left and left-to-right text, numbers and brackets.
- Shape-back verification: the recovered text is shaped again with HarfBuzz and compared with the glyphs drawn on the page. Each page gets a score.
- Look-alike letters (ک/ك, ی/ي, ە/ه) settled with a Sorani word list you import (`kurdpdf lexicon import`). No word list is shipped.
- A separate orthography layer made with zimankit's Sorani rules, only on lines identified as Central Kurdish. Digits, URLs, e-mail addresses, emoji, harakat, tatweel and ZWNJ are kept. Each rule can be turned off.
- Warnings for lines that fail shape-back verification, and `--strict` to fail the run (exit code 6).
- Legacy Kurdish fonts (Ali-K, Ali-A, Zanest) read through shipped glyph tables. The font is identified by its glyph outlines, not its name. Separate accent marks (ڕ ڵ ۆ ێ) are joined to their letters. Glyphs the tables do not cover are left unresolved and reported, never guessed.
- Pages turned with `/Rotate` (landscape books) are read in the right order.
- Page structure: paragraphs, headings, list items, and furniture (page numbers, running headers and footers, repeated lines), which `--no-furniture` leaves out. Two book pages on one sheet are read right page first.
- Export to TXT, Markdown, DOCX (right-to-left paragraphs, complex-script font, Kurdish language tag) and JSON (with a shipped JSON Schema). Every format carries the raw, resolved or orthography layer you choose.

- OCR with Tesseract, when it is installed: scanned pages, pages where too few glyphs could be identified, and single lines with many unidentified glyphs (opaque C5 fonts). The OCR text goes through the same orthography layer and page structure; the PDF's own text layer is kept. Accuracy is measured in [docs/ocr.md](docs/ocr.md). Without Tesseract you get a warning with install steps.

Other legacy families (Mewlewi, Halabja) come in later phases.

## Install

```sh
uv sync            # Python 3.14+
uv sync --extra lexicon   # optional: pyarrow, to import Parquet word lists
uv run kurdpdf --help
```

For OCR, install Tesseract 5 (`apt install tesseract-ocr`, `brew install tesseract`) and put a Central Kurdish model (`ckb.traineddata`) in `~/.local/share/kurdpdf/tessdata` or a folder named with `--tessdata`. See [docs/ocr.md](docs/ocr.md).

## Use

```sh
kurdpdf atlas build --font ~/fonts/kurdish   # once: reference fonts for glyph recovery
kurdpdf lexicon import words.tsv         # optional: a Sorani word list for look-alike letters
kurdpdf inspect book.pdf                 # which fonts, which classes, which pages are scanned
kurdpdf book.pdf                         # writes book.txt next to the PDF
kurdpdf convert books/ --recursive --format all --out out/   # txt, md, docx, json
kurdpdf scan.pdf --ocr always --tessdata ~/tessdata   # OCR every page
kurdpdf manual                           # full manual
```

```python
from kurdpdf import KurdPDF

doc = KurdPDF("book.pdf").extract()
for font in doc.fonts:
    print(font.name, font.font_class)
print(doc.pages[0].best_text())
```

## Font classes

| Class | Meaning |
|---|---|
| C1 | Unicode text, usable as is |
| C2 | Broken map (U+FFFD or private-use characters) |
| C3 | Presentation forms, often in visual order |
| C4 | Legacy Latin-mapped Kurdish font |
| C5 | Opaque font program (MSTT31, Type 3) |
| C6 | Font not embedded or not loadable |

Scanned pages are reported as page method `no-text`.

## Development

```sh
uv run pytest
uv run ruff check
```

Test PDFs are generated at test time. Real sample PDFs and fonts are kept locally and never committed. See [AGENTS.md](AGENTS.md).

## License

GPL-3.0-or-later.
