# Install

KurdPDF needs Python 3.14 or newer. Every dependency (PyMuPDF, uharfbuzz, zimankit, python-docx,
rich, Pillow) installs from wheels; there is nothing to compile.

## From PyPI

```sh
pipx install kurdpdf          # or: uv tool install kurdpdf
kurdpdf --version
```

As a library: `pip install kurdpdf`. To import word lists in Parquet format, add the extra:
`pip install 'kurdpdf[lexicon]'`.

## From source

```sh
git clone https://github.com/0xdolan/kurdpdf.git && cd kurdpdf
uv sync                      # creates .venv with the locked versions
uv run kurdpdf --help
```

## After installing

KurdPDF ships no fonts, no glyph atlas, no word list and no OCR model. Each one is optional and
improves a different case:

| What | Needed for | Set up with |
|---|---|---|
| Glyph atlas | PDFs whose text layer is wrong (C2, and checking C1) | `kurdpdf atlas build --font DIR` with Unicode Kurdish fonts you have the right to use |
| Word list | look-alike letters (ک/ك, ی/ي, ە/ه) | `kurdpdf lexicon import FILE` |
| Tesseract and a `ckb` model | scanned pages, opaque fonts | see [ocr.md](ocr.md) |

Legacy fonts (Ali-K, Ali-A, Zanest) need none of these: their tables ship with the package.

User data goes in the platform's data folder (`~/.local/share/kurdpdf` on Linux,
`~/Library/Application Support/kurdpdf` on macOS, `%LOCALAPPDATA%\kurdpdf` on Windows):
`atlas.json.gz`, `lexicon-ckb.tsv.gz` and `tessdata/`. The environment variables
`KURDPDF_ATLAS`, `KURDPDF_LEXICON` and `KURDPDF_TESSDATA` point elsewhere.

Settings can go in a config file; see `kurdpdf manual`, section "Config file".

## License note

KurdPDF is GPL-3.0-or-later. PyMuPDF is AGPL-3.0: if you run KurdPDF as a network service, you
must also meet the AGPL terms for PyMuPDF.
