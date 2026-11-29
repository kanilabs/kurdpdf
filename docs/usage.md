# Usage

Common tasks. Every option is listed in the manual (`kurdpdf manual`) and in `kurdpdf convert -h`.

## Look before converting

```sh
kurdpdf inspect book.pdf
```

The font table shows each font's class (see [fonts-and-atlas.md](fonts-and-atlas.md)). The page
table shows the method each page will use, the share of glyphs identified (coverage) and the
shape-back verification score. `inspect` never runs OCR and writes nothing.

## Convert

```sh
kurdpdf book.pdf                               # book.txt next to the PDF
kurdpdf book.pdf --format md,docx --out out/   # Markdown and Word
kurdpdf book.pdf --format all --pages 1-20     # txt, md, docx and json for pages 1 to 20
kurdpdf book.pdf --layer resolved              # without the orthography rules
kurdpdf book.pdf --no-furniture                # without page numbers and running headers
kurdpdf book.pdf --no-tables                   # ruled tables as plain lines, not cells
```

Existing files are not replaced unless you pass `--overwrite` (exit code 5 otherwise).

## Many files

```sh
kurdpdf convert library/ --recursive --format txt,json --out out/
kurdpdf convert "scans/**/*.pdf" --out out/     # a quoted glob, expanded by KurdPDF
```

A file that fails does not stop the others. The summary lists done, warned and failed files, and
the exit code is 1 when any failed. Use `--max-pages` and `--max-file-mb` to skip huge inputs.

## In the browser

```sh
kurdpdf web                 # opens a local page; Ctrl-C stops it
kurdpdf web --port 0 --no-browser
```

Drop a PDF on the page, press Convert, and look at the Pages, Fonts and Warnings tabs before
downloading. Nothing leaves your computer. See `kurdpdf manual` for the options and the `[web]`
config section.

## Reviewing glyphs KurdPDF cannot read

```sh
kurdpdf review scan books/ --recursive     # record unread and guessed glyphs in temp/review/
kurdpdf review serve                       # give each outline its character in the browser
kurdpdf book.pdf --review-labels temp/review/labels.json
kurdpdf review check                       # does the engine alone agree with each decision?
```

One decision covers every occurrence of an outline in every scanned file. See `kurdpdf manual`.

## Scanned books

```sh
kurdpdf scan.pdf                      # OCR runs by itself on scanned pages (needs Tesseract)
kurdpdf mixed.pdf --ocr always        # OCR every page, even ones with a text layer
kurdpdf book.pdf --ocr never          # never OCR
```

See [ocr.md](ocr.md) for setup and measured accuracy.

## Check the result

- Warnings name the page and the cause: `low-coverage`, `low-verification`, `ambiguous`,
  `scanned`, `low-ocr-confidence`, and so on.
- `--strict` makes a run fail (exit code 6) when a page scores below `--min-verification`. The
  files are still written.
- The JSON export (`--format json`, add `--glyphs` for every glyph) records for each page the
  method, coverage, the source of each resolved character, the verification score and OCR details.

## From Python

```python
from kurdpdf import KurdPDF

doc = KurdPDF("book.pdf", ocr="never").extract(pages=[1, 2, 3])
for page in doc.pages:
    print(page.number, page.method, page.coverage, page.verification)
    print(page.best_text())

from kurdpdf.converters import to_docx, to_json

open("book.docx", "wb").write(to_docx(doc))
```

`KurdPDF(...)` takes the same settings as the command line: `atlas`, `lexicon`, `orthography`,
`min_verification`, `ocr`, `ocr_lang`, `tessdata`, `ocr_preprocess`, `max_pages`, `max_file_mb`.
`extract(progress=callback)` calls `callback(done, total)` after each page.
