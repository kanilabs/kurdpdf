---
name: ckb-pdf-to-text
description: Convert Central Kurdish (Sorani, ckb) PDFs to text, Markdown, DOCX or JSON with kurdpdf, and diagnose why Kurdish text comes out broken (Latin gibberish from Ali-K/Ali-A fonts, reversed or disconnected letters, U+FFFD boxes, scanned pages). Use when the user wants text from a Kurdish/Arabic-script PDF or reports garbled Kurdish output.
---

# Converting Central Kurdish PDFs to text

## 1. Diagnose first

```sh
kurdpdf inspect book.pdf              # fonts table + pages table
kurdpdf inspect book.pdf --json       # machine-readable, for scripts
kurdpdf --raw inspect book.pdf        # plain TSV, no colors
```

Read the **class** column of the fonts table and the **method** and **warnings** columns of the pages table. Look only at fonts that have visible glyphs (`used` > 0).

## 2. Act by class

| What you see | Class | What to do now |
|---|---|---|
| Unicode Kurdish text | C1 | `kurdpdf book.pdf --format txt,json`. The output is usable. Check for ZWNJ (U+200C) and the letters ڵ ڕ ێ ۆ ە. |
| `font-c3` warning: presentation forms (U+FB50–U+FEFF), often reversed | C3 | Convert normally; base letters and logical order are rebuilt from glyph positions. Do not "fix" it by reversing strings by hand. |
| `font-c4` warning: Latin letters such as `ÆÉÊ` where Kurdish should be (Ali-K, Ali-A, Mewlewi, Halabja, Zanest) | C4 | Convert normally. Ali-K, Ali-A and Zanest are read through shipped legacy tables: `inspect` evidence says `legacy table ali-k v1 (by fingerprint)`. Evidence `no legacy table matched` (Mewlewi, Halabja) means the text stays unresolved with an `unresolved` warning; report the font names. |
| `font-c2` warning: U+FFFD, private-use characters, or "ToUnicode disagrees with the font's own joining forms" | C2 | Needs an atlas (`kurdpdf atlas build --font <unicode fonts>`). Check page coverage and verification in `inspect`. Word PDFs with glyph-order ToUnicode (rezman.pdf) still stay partial: the document-wide word-list choice for those glyphs is not done yet. |
| `font-c5` warning: MSTT31 or Type 3 font | C5 | Lines with many unresolved glyphs are read by OCR (method `mixed`, or `ocr` when most lines need it). Needs Tesseract and a Central Kurdish model. |
| `font-c6` warning: font not embedded or not loadable | C6 | Low coverage pages are read by OCR when Tesseract is installed; otherwise the raw layer is kept. |
| method `no-text` with warning `scanned` | C7 | Scanned page. Install Tesseract and a ckb model (`--tessdata DIR` or `~/.local/share/kurdpdf/tessdata`); the page then gets method `ocr`. `ocr-unavailable` means Tesseract or the model is missing; `ocr-model` means an Arabic/Persian fallback was used and ڕ ڵ ۆ ێ ە will be wrong. |
| method `no-text` with warning `invisible-text` | — | Only an invisible (OCR) layer; its quality is unknown. `--ocr always` reads the page again. |
| warning `low-ocr-confidence` | — | Tesseract's mean confidence is under 60%; check the page image. `Page.ocr.raw` has the OCR output as read. |

A PDF often mixes classes: body text C4, headings C1, page numbers latin. Judge by the fonts that carry the body text (highest `used`).

## 3. Convert

```sh
kurdpdf book.pdf                                   # book.txt next to the PDF
kurdpdf convert a.pdf b.pdf library/ --recursive --format all --out out/   # txt, md, docx, json
kurdpdf convert book.pdf --format md,docx --no-furniture   # without page numbers and running heads
kurdpdf convert book.pdf --pages 1,3,5-7 --page-separators
kurdpdf convert locked.pdf --password ...          # or KURDPDF_PASSWORD=...
kurdpdf convert scans/ --ocr always --tessdata ~/tessdata   # OCR every page; --ocr never turns it off
```

Existing files are not replaced unless you pass `--overwrite`. Batches continue past failed files and exit with code 1.

Exit codes:

| Code | Meaning |
|---|---|
| 0 | ok |
| 1 | partial batch failure |
| 2 | usage error |
| 3 | input error (not a PDF, corrupt, password, limits, page range) |
| 4 | config error |
| 5 | output error |
| 6 | `--strict`: a page scored below `--min-verification` |

From Python:

```python
from kurdpdf import KurdPDF

doc = KurdPDF("book.pdf").extract(pages=[1, 2])
for page in doc.pages:
    print(page.number, page.method, page.best_text()[:200])
for f in doc.fonts:
    print(f.name, f.font_class, f.glyphs_used)
```

## 4. Verify the output

- Arabic-script share: most letters should be in U+0600–U+06FF. Many U+FB50–U+FEFF characters mean C3, and Latin letters mean C4.
- Sorani letters should be present: ڵ ڕ ێ ۆ ە ڤ پ چ ژ گ.
- There should be no U+FFFD.
- Read a few lines against the rendered page (`pymupdf` → `page.get_pixmap()`) before you trust it.

## 5. Rules

- Never commit or upload the user's PDFs. They are private test material.
- Report the classes found and what is not recoverable yet. Do not present broken text as a result.
- The `text` layer (zimankit orthography) is a separate layer. `raw` and `resolved` are never normalized. Use `--layer resolved` or `--no-orthography` for the untouched recovered text, and `--rules=-name` to turn off a single rule.
- An `ambiguous` warning means look-alike letters were left on the Sorani default. Importing a word list (`kurdpdf lexicon import`) usually settles them.
