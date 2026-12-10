---
name: ckb-pdf-to-text
description: Convert Central Kurdish (Sorani, ckb) PDFs to text, Markdown, DOCX, ODT, RTF, HTML, LaTeX, EPUB or JSON with kurdpdf, cut or merge PDF pages, and diagnose why Kurdish text comes out broken (Latin gibberish from Ali-K/Ali-A/Zanest/Halabja fonts, reversed or disconnected letters, U+FFFD boxes, scanned pages). Use when the user wants text from a Kurdish/Arabic-script PDF or reports garbled Kurdish output.
license: GPL-3.0-or-later
compatibility: Needs Python 3.14+ and the kurdpdf package (uv tool install kurdpdf). Tesseract with a ckb model is optional, for scanned pages. Works offline.
metadata:
  homepage: https://kanilabs.github.io/kurdpdf/
  source: https://github.com/kanilabs/kurdpdf
---

# Converting Central Kurdish PDFs to text

## 0. Install

```sh
uv tool install kurdpdf            # or: pipx install kurdpdf / pip install kurdpdf
kurdpdf --version
kurdpdf lexicon import zimankit-lexicon-*.tar.zst   # optional word list, settles look-alike letters
```

From a source checkout: `uv sync`, then prefix commands with `uv run`. Full documentation: https://kanilabs.github.io/kurdpdf/ (an index for agents at https://kanilabs.github.io/kurdpdf/llms.txt).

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
| `font-c4` warning: Latin letters such as `ÆÉÊ` where Kurdish should be (Ali-K, Ali-A, Zanest, Dilan/K-Dylan, KXt, Halabja, Mewlewi, Nali, Kerkuk, Mettin) | C4 | Convert normally. These families are read through shipped legacy tables: `inspect` evidence says e.g. `legacy table ali-k v1 (by fingerprint)`, `by glyph order` or `by name`. Evidence `no legacy table matched` means an unknown design (such as KXt…): its pages get `low-coverage` and are read by OCR with `--ocr auto` and Tesseract, else their text is left out (`text-withheld`; `--layer raw` gives the mojibake); report the font name and `kurdpdf inspect --json`, not the book. |
| `font-c2` warning: U+FFFD, private-use characters, or "ToUnicode disagrees with the font's own joining forms" | C2 | Needs an atlas (`kurdpdf atlas build --font <unicode fonts>`). Check page coverage and verification in `inspect`. Word PDFs with glyph-order ToUnicode are settled with the imported word list (`wordlist-needed` warning without one). |
| `font-c5` warning: MSTT31 or Type 3 font, or a Quran page font (QCF…) that draws whole words | C5 | MSTT31 fonts a Windows printer driver downloaded are often still read through a legacy table's glyph order (they then show as C4). The rest: lines with many unresolved glyphs are read by OCR (method `mixed`, or `ocr` when most lines need it). Needs Tesseract and a Central Kurdish model. |
| `font-c6` warning: font not embedded or not loadable | C6 | Pages under `--min-coverage` (0.6) are read by OCR when Tesseract is installed (`ocr.reason` says why); otherwise their text is left out with `text-withheld` (`--layer raw` keeps the PDF's text). |
| method `no-text` with warning `scanned` | C7 | Scanned page. Install Tesseract and a ckb model (`--tessdata DIR` or `~/.local/share/kurdpdf/tessdata`); the page then gets method `ocr`. `ocr-unavailable` means Tesseract or the model is missing; `ocr-model` means an Arabic/Persian fallback was used and ڕ ڵ ۆ ێ ە will be wrong. |
| method `no-text` with warning `invisible-text` | — | Only an invisible (OCR) layer; its quality is unknown. `--ocr always` reads the page again. |
| warning `low-ocr-confidence` | — | Tesseract's mean confidence is under 60%; check the page image. `Page.ocr.raw` has the OCR output as read. |

A PDF often mixes classes: body text C4, headings C1, page numbers latin. Judge by the fonts that carry the body text (highest `used`).

## 3. Convert

```sh
kurdpdf book.pdf                                   # book.txt next to the PDF
kurdpdf convert a.pdf b.pdf library/ --recursive --format all --out out/   # txt md docx odt rtf html tex epub json
kurdpdf convert book.pdf --format md,docx --no-furniture   # without page numbers and running heads
kurdpdf convert book.pdf --pages 1,3,5-7 --page-separators
kurdpdf convert locked.pdf --password ...          # or KURDPDF_PASSWORD=...
kurdpdf convert scans/ --ocr always --tessdata ~/tessdata   # OCR every page; --ocr never turns it off
```

Languages: each line is identified (Sorani, Persian, Arabic, English…); `--language ckb|fa|ar|off` forces one for Arabic-script lines. Quoted Arabic keeps its spelling.

Fonts: Kurdish text is named Sahel and Latin text Manrope by default; `--font Vazirmatn` changes the Kurdish one. For a Word `.doc`, write RTF and save it from Word.

## 3a. Cut, merge and turn pages (with or without converting)

```sh
kurdpdf pages info book.pdf                              # page sizes, turns, text layer or scan
kurdpdf pages extract book.pdf --pages 5-20              # book-pages-5-20.pdf
kurdpdf pages extract book.pdf --pages 5-20 --format txt,docx   # and convert those pages
kurdpdf pages split book.pdf --every 10 --out parts/     # a PDF per 10 pages
kurdpdf pages split book.pdf --at 30,90 --format md      # cut before pages 30 and 90, convert each part
kurdpdf pages merge a.pdf b.pdf:1-3 -o all.pdf
kurdpdf pages rotate scan.pdf --pages 2,4 --angle 90
kurdpdf pages delete book.pdf --pages 1,2
kurdpdf pages images book.pdf --pages 1 --dpi 200        # PNG per page
```

The input PDF is never changed. `kurdpdf web` does the same in a browser page, with the page images beside the text.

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
| 6 | `--strict`: a page scored below `--min-verification`, or has `latin-mismatch` or `low-known-words` |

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
- Glyphs that stay unread can be labelled by a person: `kurdpdf review scan book.pdf`, then `kurdpdf review serve` (a local page); convert again with `--review-labels temp/review`.
- An `ambiguous` warning means look-alike letters were left on the Sorani default. Importing a word list (`kurdpdf lexicon import`) usually settles them.
