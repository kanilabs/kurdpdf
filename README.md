# KurdPDF

Get correct Central Kurdish (Sorani, `ckb`) text out of PDFs.

Copying text from many Kurdish PDFs gives Latin gibberish, reversed or disconnected letters, or empty boxes. The cause is the fonts: legacy Latin-mapped fonts (Ali-K, Ali-A and others), presentation-form text, broken ToUnicode maps, opaque Type 3 fonts, and scanned pages. KurdPDF inspects every font in the PDF, identifies glyphs by their outlines with HarfBuzz, and picks the right way to recover each one.

## Status

Phase 1 of 4. What works now:

- Validation of the input PDF.
- A font census that assigns each font a class (C1–C6, latin).
- Page diagnosis: text layer, scanned, or invisible OCR layer.
- Raw text export to TXT and JSON.

Fonts that need recovery are reported with warnings. Recovery itself (presentation forms, legacy fonts, glyph atlas), OCR, Markdown and DOCX come in later phases.

## Install

```sh
uv sync            # Python 3.14+
uv run kurdpdf --help
```

## Use

```sh
kurdpdf inspect book.pdf                 # which fonts, which classes, which pages are scanned
kurdpdf book.pdf                         # writes book.txt next to the PDF
kurdpdf convert books/ --recursive --format txt,json --out out/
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
