# KurdPDF manual

KurdPDF extracts Central Kurdish (Sorani, `ckb`) text from PDFs. Kurdish PDFs often carry a
broken text layer: wrong letters, Arabic presentation forms, legacy Latin-mapped fonts, or no text
at all. KurdPDF does not trust that layer. It reads the font programs embedded in the PDF with
HarfBuzz and identifies glyphs by their outlines.

Status: version 0.1 (phase 1). It writes the raw text layer, the font census and glyph runs with
outline fingerprints. Glyph recovery (atlas), reading order, Kurdish orthography, Markdown, DOCX
and OCR come in later releases. The census already tells you which pages need them.

## Commands

    kurdpdf FILE.pdf [options]           shortcut for `kurdpdf convert`
    kurdpdf convert INPUT... [options]   extract and write files
    kurdpdf inspect FILE.pdf [options]   show fonts, classes, pages, warnings; writes nothing
    kurdpdf manual                       this text

Global options (before the command): `--raw`, `--verbose`, `--view table|console|pprint`,
`--config FILE`, `--version`.

### convert

| Option | Meaning |
|---|---|
| `--format txt,json` or `all` | output formats (default `txt`) |
| `--out DIR` | output folder (default: next to each PDF) |
| `--overwrite` | replace existing files (otherwise exit code 5) |
| `--recursive` | with a folder input, include subfolders |
| `--page-separators` | `--- page N ---` lines in text output |
| `--glyphs` | every glyph in JSON: gid, ToUnicode, font xref, origin, bbox, size, fingerprint |
| `--pages 1,3,5-7` | only these pages |
| `--password PW` | password; also `KURDPDF_PASSWORD`, or a prompt on a terminal |
| `--max-pages N`, `--max-file-mb MB` | refuse larger inputs |
| `--compact` | one-line JSON |

A failed file does not stop a batch. The summary lists done, warned and failed files.

### inspect

`--fonts` shows only the census, `--page-table` only pages, `--json` prints the full result.

## Font classes

| Class | Meaning | What the text layer looks like |
|---|---|---|
| C1 | Unicode font, good ToUnicode map | correct letters (phase 2 verifies them against outlines) |
| C2 | Unicode font, bad map | U+FFFD, private-use characters, wrong letters |
| C3 | presentation forms | `ﮐﻮﺭﺩ` instead of `کورد`, often in visual (reversed) order |
| C4 | legacy Latin/symbol-mapped fonts (Ali-K, Ali-A, Zanest, Mewlewi, Halabja) | Latin-1 gibberish such as `ÆÉÊ` |
| C5 | custom or opaque encodings (MSTT31…, Type 3) | unmapped or arbitrary codes |
| C6 | no usable font program (not embedded, Type 1, damaged) | whatever the map says; cannot be checked |
| latin | Latin-script text | normal |
| unused | listed but draws nothing | – |

Pages without any visible text have method `no-text`; image-covered ones get a `scanned`
warning and need OCR.

## JSON

    {"schema_version": 1, "kurdpdf_version": "...", "document": {
       "path", "page_count", "metadata",
       "fonts": [{xref, name, subset_tag, internal_name, type, encoding, program, embedded,
                  to_unicode, loadable, glyph_count, upem, tables, font_class, evidence,
                  pages, glyphs_used, distinct_fingerprints}],
       "pages": [{number, method, width, height, glyph_count, image_count,
                  raw, resolved, text, warnings, glyphs?}],
       "warnings": [{code, message, page}]}}

`raw` is the PDF text layer. `resolved` (glyph recovery) and `text` (orthography) are `null`
until those phases exist. Text output uses the most processed layer available.

## Config file

TOML at `$KURDPDF_CONFIG`, else `$XDG_CONFIG_HOME/kurdpdf/config.toml`
(`%APPDATA%\kurdpdf\config.toml` on Windows). Flags beat the file; the file beats defaults.
Unknown keys are an error.

    [output]
    formats = ["txt", "json"]
    dir = "out"
    overwrite = false
    page_separators = false
    compact = false

    [console]
    view = "table"      # table | console | pprint
    color = true

    [limits]
    max_pages = 5000
    max_file_mb = 1000

    [atlas]
    font_dirs = ["/path/to/reference/fonts"]   # used by `atlas build` (coming in phase 2)

## Exit codes

| Code | Meaning |
|---|---|
| 0 | success |
| 1 | some files in a batch failed, or an unexpected error |
| 2 | wrong command-line usage |
| 3 | input problem: not a PDF, damaged, password, empty, over a limit |
| 4 | config file problem |
| 5 | output file exists (use `--overwrite`) |

## Privacy and safety

No network access. PDF JavaScript, actions and attachments are never run or opened. Passwords
never appear in output, logs or JSON.
