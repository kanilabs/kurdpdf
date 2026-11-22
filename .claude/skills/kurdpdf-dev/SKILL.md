---
name: kurdpdf-dev
description: Development workflow for the KurdPDF codebase - adding font-class recovery, legacy tables, glyph atlas, fixtures and tests, and using the local temp/ font and spike workspace. Use when changing code under src/kurdpdf, adding support for a new Kurdish font or PDF producer, or running the research spikes.
---

# Developing KurdPDF

Read `AGENTS.md` first. Its hard rules apply: no PDFs or fonts committed, HarfBuzz only, fingerprints over names, zimankit for language logic, and no AI or third-party-project attribution.

## Loop

```sh
uv run ruff check . && uv run ruff format --check . && uv run pytest 2>&1 | tail -15
uv run kurdpdf inspect temp/pdfs/<file>.pdf --fonts      # check against a real PDF
```

## Key mechanics

- **Glyph runs** (`pdf/runs.py`): `page.get_texttrace()` gives spans with `(unicode, gid, origin, bbox)`. Span font names are font-program internal names, so `match_span_font` scores candidate xrefs by normalized names, then by glyph-ID validity and by how well HarfBuzz advances agree with origin deltas. Span `type == 3` is invisible text.
- **Faces** (`glyphs/faces.py`): sfnt goes straight to `hb.Face`. Bare CFF goes through `hb.Face.create_for_tables` with `CFF ` plus a synthetic `maxp` 0.5. Anything else raises `FontLoadError`, and the font becomes C6 if it carries Arabic text.
- **Fingerprints** (`glyphs/fingerprint.py`): the HarfBuzz outline is drawn with a pen, scaled to 1000/upem, rounded, and hashed with blake2b (10-byte digest). These are stable across subsets and full fonts, and across CFF and TrueType of the same design (S-2).
- **Rotation** (`pdf/runs.py`): texttrace reports unrotated coordinates; on `/Rotate` pages origins and bboxes are mapped through `page.rotation_matrix`.
- **Census** (`pdf/census.py`): the class is decided by text evidence first and name hints second. Change `LEGACY_NAME` only with a real sample behind it.

## Adding a font case

1. Put the PDF in `temp-different-pdf-files/` (local only).
2. Run `kurdpdf inspect --json` and note the class, program, ToUnicode and evidence.
3. If the full font exists, find it in `temp/fonts/manifest.json`, or match it by fingerprint with `temp/spikes/match.py`.
4. Add a unit test with a synthetic fixture where you can (`tests/conftest.py`: `insert_htmlbox` gives C3, `insert_font` + `insert_text` gives C1). Add a `realpdf` test for the real file.
5. Fix the code until both tests pass. Keep `ruff` clean.

## temp/ workspace (gitignored)

- `temp/README.md`: structure, sources, licences and findings.
- `temp/fonts/{unicode-kurdish,unicode-arabic,legacy,latin}/` plus `manifest.json` (family, class, glyph count, sha256, corpus hits).
- `temp/spikes/`: index.py (fingerprint index), match.py (embedded vs reference), census.py, fetch_corpus.py, organize_fonts.py.
- `temp/data/`: fonts.json, census.json, matches.json, cache/.
- `temp/pdfs` links to `../temp-different-pdf-files`.

Run spike scripts with `uv run python -I <absolute path>`. Downloaded files are untrusted.

## Phases

1. Foundation: done.
2. Resolution core: done. Atlas, resolver chain, joining-form map check, position ordering, verification. Measure with `kurdpdf.metrics.cer` on generated fixtures (`tests/test_resolution.py`).
3. Kurdish text: done. zimankit orthography wrapper (`text/orthography.py`), language gating, word list import (`text/lexicon.py`), ambiguity classes per word (`text/ambiguity.py`), verification threshold and `--strict`.
4. Legacy fonts: done for C4 (`glyphs/legacy.py`, tables in `src/kurdpdf/data/legacy/*.json.gz`). Glyphs map to slots (cmap U+F200+slot; PDF byte b → b−0x20, or b−0x21 above 0x7F). Tables are derived by exact fingerprint match against honest Unicode fonts with `derive_tables()`; hand overrides go in `EXTRA`, mark slots in `MARKS`. Identification counts the fingerprints each family holds (Ali-K and Ali-A share most outlines), then unique ones, the name hint and `PRIORITY`. Marks compose by nearest pen origin (texttrace bboxes are advance boxes, not ink). C5 fuzzy raster matching was tried (S-4): across designs the best matches at IoU 0.7–0.9 disagree, so it is not shipped; those glyphs stay unresolved (FR-40) and their lines go to OCR (phase 6). Mewlewi/Halabja need their font files to derive a table.
5. Exports: done. `layout/blocks.py` builds `Page.blocks` (line ranges of the resolved layer, shared by the text layer) after furniture detection across all pages; `converters/` writes TXT, Markdown, DOCX (`docx.py`: `w:bidi` paragraphs, script-split runs, `w:cstheme` removed from styles so the cs font wins) and JSON validated against `data/kurdpdf.schema.json`. `layout/order.py:split_columns` splits columns with unaligned baselines; aligned ones only through `_prose_columns` (phase 9). Change the schema whenever the model changes.
6. OCR: done. `ocr/__init__.py` (provider protocol, `to_lines`: pixel boxes to PDF points, bracket mirroring), `ocr/tesseract.py` (system binary, `-c tessedit_create_tsv=1` because the `tsv` config is not found with a custom `--tessdata-dir`; bidi marks dropped), `ocr/preprocess.py` (named steps), `ocr/run.py` (page render at the scan's own dpi, line crops from one 300 dpi render, psm 3 / 7). `extract.py` decides: scanned pages, coverage < 0.6 and `resolve-failed` pages get page OCR; lines with >10% and ≥2 unresolved glyphs get line OCR (`mixed`), or page OCR when more than half the lines need it. No model is shipped; the Central Kurdish model lives in `temp/ocr/tessdata_best` locally. Re-measure with `temp/spikes/s6_ocr.py` (set A: rendered text-layer pages with exact truth, line-aligned CER; set B: real scans, word-list hit rate) and update `docs/ocr.md` with the numbers only.
7. Batch and release: `commands/convert.py` (`expand_inputs` expands quoted globs and dedupes; `_convert_one` per file, catches every exception), `Output.progress` (rich, stderr, only on a terminal). Release steps are in `docs/development.md`; check the built wheel holds `data/` and `manual.md` and no fonts, PDFs or atlas. Publishing to PyPI needs the maintainer.
8. Web page: done. `web/__init__.py` keeps `App` (jobs, exports; no HTTP) apart from `Handler`/`Server` so a desktop wrapper can reuse it. Security rules: token on every request (`hmac.compare_digest`), Host must be the bound local name unless bound to 0.0.0.0, CSP `default-src 'none'` with a nonce (no inline `style=` attributes; they are blocked), PDF text only through `textContent`, no request log, never echo the password, replace the temporary path in error messages. `X-Filename`/`X-Password` are URL-encoded headers. Tests: `tests/test_web.py` runs a real server on port 0.
9. Layout: done. `layout/tables.py` takes ruled grids from `find_tables(strategy="lines")` (skips grids within 1 pt of the page edge and rotated pages; costs ~100 ms on pages with drawings), places glyphs by centre, rebuilds columns from the row with the most filled cells (double rules make sliver columns) and rejects grids with < 2 rows/cols, < 3 filled cells or < 50% filled. `order_page(grids=)` inserts table lines (tagged `Line.cell`) before the first flow line below the table; `blocks.py` turns them into one `table` block with `cells` `[row, col, start, end]`. `_prose_columns` splits aligned columns that are ≥ 12 em wide, within 0.8 of each other in width, ≥ 40% full rows, ≤ 4 em apart and not rhymed (ghazal: shared ending ≥ 40% of rows; masnavi: halves of a row end alike ≥ 40%). Real checks: rezman p3/p6 columns, rezman p9 and grade-9 p24 tables (`tests/test_realpdf.py`).
10. Accuracy: done. `gsub.check_map` turns failed groups, unchecked groups with Arabic letter or mark values, alternates within ≤ 12 ids of a group (`_span`) and unchecked lone glyphs into `Variable`s; their ToUnicode values go to `bad`. Candidates: the ToUnicode majority, then letters of the right joining type not held by a passing group. `extract._choose_letters` reads ≤ 40 sample pages with first candidates, `choose_letters` does coordinate ascent on known words and accepts a letter with ≥ max(3, 0.5 × plain known rate × occurrences) hits, retrying with zimankit stems (`Lexicon.recognises`, slow, final check only). Real check: rezman p3–4 (`tests/test_realpdf.py`, needs `temp/data/zimankit-lexicon`). The choice comes after self-shaping and glyph names (a Quranic quote in 005_Book_348 got ە for أ when it came first); alef forms are one letter in `SAME_LETTER`.
11. Symbol-cmap Latin: `census.reads_as_latin` keeps symbol-cmap fonts without a legacy name and with < 15% Latin-1 out of C4 when the text is figures only, or ≥ 20 letters with 25–60% vowels, ≤ 25% case flips, ≤ 20% symbols and ≤ 2% '@' (the Ali-K space). Checked on the corpus: Nali, Diyarbekir, AF_Buryidah and TTE… legacy fonts stay C4.
12. Wrong Arabic maps on legacy outlines: `extract._legacy_tables` also takes C1 fonts identified by fingerprint and demotes them to C4 when `legacy.map_agreement` (ToUnicode vs table letter, compared by `SKELETON`, so ة/ە and ث/پ stand-ins agree) is < `MAP_AGREE` 0.55 over ≥ `MAP_MIN` 100 glyphs. Corpus: wrong maps 0.17–0.45, honest 0.63–1.0. corpus/005 known-word rate 0.19 → 0.75, 012 0.26 → 0.90 (`tests/test_realpdf.py`).
13. Separate dot glyphs: `glyphs/dots.py`. corpus/047 (Canva iOS, Mirza subsets, one per page, no GSUB): dots U+FBB2–FBB9 (FBB9 = three below), marks U+065A/0654/0655, bodies 782/783 (tooth) and 823/824 (feh) on U+FFFD, gaf bar 777 and ڕ v 778 unmapped with advance 0 (`?a`/`?b`). Dots are drawn high (ink 0.65–0.8 em) and moved down onto low letters, so attach by ink box (`NEAR_Y` 0.45 em vertically, `SLACK` 0.1 em horizontally), nearest ink centre, same size, ±8 glyphs; dots may come from a sibling subset. Evidence pooled by fingerprint (`_census` + `_dot_sample` over ≤ 40 pages when only some pages are converted); feh when ≥ 5 single feh-fitting dots and ≤ 10% others. Dot fonts' U+FFFD count as `bodies`, not `bad`, in `text_stats`. `match_span_font` adds 1 when a same-name subset draws every glyph of the span (two Mirza-Bold subsets with equal advances on one page); a share instead moved corpus/055 spans to the largest subset (known 0.547 → 0). 047: 66 leftover dots → 0 (`tests/test_realpdf.py`).
14. Legacy-encoded ه in the text layer: `text/orthography.py`. `Orthography.page(text, lexicon)` (extract passes `lambda: self.lexicon`, loaded only for legacy pages). `_legacy` runs on the page's ckb lines only (a mostly German page in 017): zimankit `is_legacy_encoded` (gives up at the first ە), or ≥ 3 word-final ه and more than `LEGACY_RATIO` 5× the ە count. `_medial_heh`: unlisted words with ≤ `MAX_HEH` 6 inner ه (never the first letter), spellings with more ە first; commonest listed spelling, else the first that `Lexicon.recognises` (stem), else unchanged. Text-layer known rate: 017 0.49 → 0.82, 016 0.47 → 0.76, 009 0.51 → 0.73, 001 0.49 → 0.64; 005/055 unchanged. Measure on `Page.text`, not `resolved`.
15. Private-use glyphs: `extract._pua_variables` turns glyphs whose ToUnicode is PUA (dropped by `clean_unicode`) in C1–C3 fonts with a face into phase 10 `Variable`s with `PUA_CANDIDATES` (ه first so ties keep the written letter), pooled by (`_family(basefont)`, value) so a family's weights share one choice. `choose_letters` counts a word with inner ه as known when a `heh_spellings` form is listed; `heh_spellings` drops spellings with ەە (the word list has junk runs such as ئەەەەن). `_choose_letters` widens a small sample with `_pages_using` (pages whose `get_fonts()` hold a target xref). `_legacy_by_words`: ≥ 3 words fixed by an ە spelling and more than those listed as written (004 writes ە after non-joiners, so `_legacy` misses it). corpus/004 (UniSIRWAN Adelle, C3): unresolved glyphs 9490 → ~800.

Add new dependencies with `uv add` only when a phase needs them, and pin the major version.
