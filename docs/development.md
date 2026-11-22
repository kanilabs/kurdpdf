# Development

```sh
uv sync                      # Python 3.14, locked dependencies
uv run pytest                # tests
uv run ruff check .          # lint
uv run ruff format --check . # formatting
```

All three must pass before a change is merged.

## Tests

Test PDFs are generated at test time with PyMuPDF (`tests/conftest.py`); no PDF or font is
committed. Some tests need local material and skip without it:

| Tests | Need | Where it is looked for |
|---|---|---|
| Sorani text in a real font | a Unicode Sorani font | `KURDPDF_TEST_FONT` or `temp/fonts/` |
| Tesseract OCR | `tesseract` and a `ckb*.traineddata` model | `KURDPDF_TEST_TESSDATA` or `temp/ocr/tessdata_best/` |
| real PDFs (`-m realpdf`) | sample PDFs | `temp-different-pdf-files/` |

Tests never use your own atlas, word list or Tesseract models: autouse fixtures point
`KURDPDF_ATLAS` and `KURDPDF_TESSDATA` at empty temporary paths.

Every bug fix and every new font case gets a test. Accuracy tests compare CER and WER
(`kurdpdf.metrics`) with a recorded threshold.

## Local workspace

`temp/` and `temp-different-pdf-files/` are gitignored. They hold reference fonts, OCR models,
spike scripts (`temp/spikes/`) and real PDFs for trying the code on different fonts and producers.
Never commit them, and never commit `*.pdf` or font files.

## Adding support for a new kind of PDF

1. Put the PDF in `temp-different-pdf-files/`.
2. Run `uv run kurdpdf inspect file.pdf --fonts --page-table` and look at the classes, coverage
   and warnings.
3. Fix the step that goes wrong (see [architecture.md](architecture.md)).
4. Write the expected classes and a text check into `tests/test_realpdf.py`, and a synthetic test
   that does not need the PDF.

New legacy fonts are covered in [fonts-and-atlas.md](fonts-and-atlas.md).

## Rules

- HarfBuzz (`uharfbuzz`) is the only font engine. Do not add other font parsers.
- Kurdish normalization, orthography and word lists go through zimankit.
- `raw` and `resolved` text is never normalized; see [architecture.md](architecture.md).
- New dependencies must be GPL-compatible and capped below the next major version; `uv.lock` is
  committed.

## Releasing

1. Update `version` in `pyproject.toml` and the `CHANGELOG.md` entry.
2. Run the checks above, then `uv build`.
3. Check the wheel: `unzip -l dist/kurdpdf-*.whl` should list `kurdpdf/data/` (schema and legacy
   tables) and `kurdpdf/manual.md`, and no fonts, PDFs or atlas.
4. Install it in a clean environment and run `kurdpdf --version` and a conversion.
5. Tag the release and publish with `uv publish`.
