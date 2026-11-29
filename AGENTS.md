# AGENTS.md

Instructions for AI coding agents working in this repository (Claude Code, Codex, Cursor, Copilot, Gemini and others).

## What this project is

KurdPDF converts Central Kurdish (Sorani, `ckb`) PDF text to TXT, Markdown, DOCX and JSON. It is a Python CLI (`kurdpdf`) and a library (`from kurdpdf import KurdPDF`). License: GPL-3.0-or-later.

Kurdish PDFs break in many ways: legacy Latin-mapped fonts (Ali-K, Ali-A, Mewlewi, Halabja, Zanest), presentation forms in visual order, missing or wrong ToUnicode maps, opaque Type 3 / MSTT31 fonts, and scanned pages. KurdPDF finds out which case each font is in and picks the right recovery for it.

## Status

Phases 1 (foundation), 2 (resolution core), 3 (Kurdish text), 4 (legacy fonts, C4), 5 (exports), 6 (OCR), 7 (batch and release preparation), 8 (local web page), 9 (layout: tables and prose columns) 10 (accuracy: word-list letters for glyph-order maps), 11 (symbol-cmap Latin fonts), 12 (Ali-K fonts with wrong Arabic maps), 13 (separate dot glyphs), 14 (legacy-encoded ه in the text layer), 15 (private-use glyphs) 16 (quotation-mark fonts, choice tie-breaks) and 17 (regular and bold of one family, presentation forms in good maps) 18 (near outline matches for re-encoded fonts) 19 (Halabja-family legacy table) and 20 (glyph orders of legacy fonts) and 21 (unknown legacy designs by glyph order, dot leaders) and 22 (empty glyphs, Latin footers, الله ligatures) and 23 (vowel marks: shadda pairs, Ali harakat) and 24 (Arabic-keyboard stand-ins in the text layer) and 25 (marks placed by their ink) and 26 (stand-ins in words with Sorani letters) and 27 (marks between two letters) and 28 (marks on legacy ligatures) and 29 (raised marks and marks mapped to letters) and 30 (single values confirmed by the document's words) and 31 (fake-bold marks, Ali تر ligature) and 32 (marks of text drawn twice in place, U+FFFD glyphs the atlas misses) and 33 (unread spacing v marks) and 34 (text drawn twice in two fonts) and 35 (Arabic words keep their alef) and 36 (suffixes after brackets take no hamza) and 37 (marks and kashida stay on their letter) and 38 (untrusted maps settle shared punctuation outlines) and 39 (symbol-font bullets and boxes) and 40 (framed regions, imposed book pages) and 41 (text hidden under opaque boxes) and 42 (more list markers) and 43 (shadda pairs read from the font's own marks) are implemented. That covers:

- the font census and classes, HarfBuzz faces and fingerprints
- the glyph atlas (`kurdpdf atlas build`)
- the resolver chain: ToUnicode checked against the atlas, the joining-form map check, labels, self-shaping, glyph names
- position-based reading order and shape-back verification
- page blocks (`layout/blocks.py`): paragraphs, headings, lists, tables, furniture (FR-49); two-column split when baselines differ, and for justified prose columns on shared baselines (not for rhymed verse halves or narrow unruled tables)
- ruled tables (`layout/tables.py`): grids from PyMuPDF `find_tables(strategy="lines")` (structure only, its text is never used), glyphs placed by centre, columns rebuilt from positions; table blocks with `cells` in JSON, pipe tables in Markdown, DOCX tables, tab-separated TXT rows; `--no-tables`
- TXT, Markdown, DOCX (`w:bidi`, `w:rtl`, `w:cs` font, `ku-Arab-IQ`) and JSON export; JSON Schema in `data/kurdpdf.schema.json`
- the word list (`kurdpdf lexicon import`, user data folder only, never shipped) and ambiguity classes settled by it
- glyph-order ToUnicode maps (phase 10): failed joining groups become `MapCheck.variables`; a probe pass over up to 40 sample pages picks one letter per group with the word list (`text/ambiguity.py:choose_letters`, source `wordlist`); `wordlist-needed` without an imported list
- the zimankit orthography layer (`Page.text`), gated by language ID per line, with named rules; on legacy-encoded pages (zimankit's check, or word-final ه more than 5× the ە) inner ه become ە where the word list knows the spelling (`legacy-heh-medial`); with a word list, also pages where more words are known with ە than as written (`_legacy_by_words`)
- phase 24: Kurdish typed on an Arabic keyboard (ة ث ض ط ذ ظ ؤ for ە پ چ گ ژ ڤ ۆ, يَ رِ لَ for ێ ڕ ڵ) is read in the text layer (rule `legacy-arabic-letters`, `orthography.stand_in_spelling`), before language ID: a page needs 3 words with an inner ة or that the word list knows only with Kurdish letters, more than words it knows with ث ض ط ذ ظ ؤ as written; then words with an inner ة, words known only in the Kurdish spelling, and mark words known in the Kurdish spelling change. Quoted Arabic stays. Arabic article words (ال…) get no initial hamza
- phase 25: a mark glyph whose font gives extents goes to the letter whose ink overlaps its ink most, and its box becomes its ink over that letter's advance (`dots.place_marks`), so `layout/order.py` hangs it there: Ali-K v-marks drawn with no advance at the pen between two letters, marks with a full advance, and the v of ڕ under the tail of ر go to the letter they are drawn on; a mark on no Arabic letter keeps its box. The stand-in page gate counts only words whose letters (not only marks) change, and of 3 letters or more unless a v-mark changes too or the word holds a Kurdish-only letter
- phase 26: a word that already holds a letter only Sorani writes (ە ێ ۆ ڕ ڵ ڤ) reads its Arabic-keyboard stand-ins on any page, with the same word rules, even when the page does not pass the stand-in gate (پاریَزراوە in a footer of a Unicode book)
- phase 27: when a mark's ink lies only partly over each candidate letter, the vertical gap between the inks counts against a letter (`dots.MARK_GAP`, overlap share lost per font size), so the Ali-K v of ڵ drawn on the edge between ل and the letter before it goes to ل, whose stem reaches it; a letter covering `MARK_FULL` (0.9) of the mark ignores the gap (a sukun over ب beside a tall ع, a wide mark over ي and ط)
- phase 28: a legacy mark composed onto a ligature with more than one letter it could change goes to the letter under its ink (`legacy.compose_marks` with an `ink` lookup, `_letter_under`; a ligature draws its letters right to left): Ali-K's لي ligature with the v at its left end is لێ, not ڵي; without ink boxes the first letter takes it
- phase 29: a placed mark takes its letter's baseline (`dots.place_marks` sets `origin` y), so marks whose origin a font raises to where they are drawn (KFGQPC KSA, nearly a line up) join their line instead of making one; in a trusted map, a glyph with no advance that the font's own cmap draws for a mark but the map gives a spacing letter reads as that mark (`resolve.mark_for_letter`, source `self`: KFGQPC's fatha written as ا, shadda+fatha as ه); the text layer keeps a word with more than `MAX_HEH` inner ه as written (it used to fail the whole page), does not put back a small v (U+065A) that zimankit composed into ڵ ێ ۆ ڕ (`orthography._restore`), and reads a v after the alef of لا as ڵا
- phase 30: a single-value variable (a glyph whose letter the joining-form check could not reach, such as a contextual alternate) that the word list does not confirm is kept when enough of its words are known or, through the glyph and to at least `PREFIX_MIN` (4) letters, begin a word the document writes with trusted glyphs (`ambiguity._prefixes`, `_begins`; glyphs resolved by the atlas, labels or the font, and variables already chosen): SakkalMajalla's م before ی in مۆرفیمی beside مۆرفیمە. `heh_spellings` counts ة as ە for the ەە rule, since word lists fold ة into ە
- phase 31: `legacy.compose_marks` measures a mark's distance to a letter on both axes (`math.hypot`), so text drawn several times a fraction of a point apart (fake bold, 021's Ali_K_Alwand drawn 4×) pairs each mark with the letter of its own copy; before, the copies tied on x and one letter took every mark (ی for ێ in داهێنەری). Ali-K and Ali-A slot 0x16 is the تر ligature (`ALI_SHARED`; the votes gave نز, every design draws ت with ر) and Ali-A 0x03 is تم (`EXTRA`); the shipped tables were patched in those slots only
- phase 32: when text is drawn twice at the same place, `legacy.compose_marks` breaks distance ties by the letter nearest the mark in the content stream and skips a letter another mark of this call already composed with nothing left to change (028's Ali_K_Sharif: both v marks went to one ی). In C2 fonts whose map gives U+FFFD and whose glyphs the atlas reads at least `UNKNOWN_FOUND` (10) times, glyphs that the atlas, labels, cmap and glyph names all miss and that have an advance become one word-list variable each (`extract._unknown_variables`, candidates `PUA_CANDIDATES`): 002's ۆ پ چ گ ک drawn from a design no reference font has. The word list can still pick a wrong letter where its words are ambiguous (002's final ک read ت in لینک, missing from the list)
- phase 33: fonts that pass `_unknown_variables` get `FontContext.unread_marks`; there `dots.compose_unread_marks` folds a glyph nothing read whose ink is small (`UNREAD_SIZE`, 0.35 em both ways) and wholly above or below the baseline (`dots.unread_side`, advance ignored) into the letter it is drawn on when that letter takes one Kurdish mark on that side (`UNREAD`: و ل ی above, ر below). Two marks on one letter, or a glyph that lands on a letter taking no v anywhere on the page (a vowel sign), stay unread; such glyphs are no word-list variables. 002 draws the v of ێ ڵ ۆ ڕ as spacing glyphs (advance 583) pulled back over the letter; with ێ back, the word list also reads its final ک (لینک)
- phase 34: `layout/order.py` `_dedupe` also drops a glyph whose resolved text, size (to half a point) and advance (within `DUPLICATE_WIDTH`, 0.1) match a kept glyph at the same position in any font: 030 writes its title line twice, once in a subset whose glyphs have no outlines (no fingerprint, read by its map), which doubled every letter. The advance check keeps Traditional Arabic's narrow ا and the wider ا piece drawn just after it (005)
- phase 35: text-layer rule `arabic-initial` (`Orthography._arabic_words`, `_arabic_token`): with a word list, a word of a Kurdish line that begins with ا أ إ آ, holds no letter Arabic does not write (ە ێ ۆ ڕ ڵ ڤ پ چ ژ گ) and that the list does not recognise keeps its alef: no ئ is added, and the hamza seat zimankit spells ئە ئی ئا is put back (037/004's ابن, احمد, أهل). On a page whose Kurdish lines write ئ at the start of `MIN_HAMZA_WORDS` (3) words, words with أ إ آ are Arabic even when the list knows the Kurdish spelling (أو is not ئەو, إبن not ئیبن). Without a word list nothing changes. Unknown foreign names written without ئ (ایتماتوف) now stay so too
- phase 36: text-layer rule `attached-suffix` (`orthography._SUFFIX`, `_suffixed_token`): inside a token, a letter run beginning with ا ە ێ ۆ right after a hyphen or slash, or after a bracket or quote that itself follows a non-space (the bracket closes the word before), is a suffix written apart from its word and is normalized without the initial ئ: (ڕوانگە)ەوە, «کورد»ەکان, rezman's /-ەکە/ /-ان/. A bracket or quote that starts the token cites a suffix only before ە ێ ۆ ((ێ), (ەوە)); (اسمان) still reads (ئاسمان). Arabic article words after an opening bracket with no space before it (لە“التلخیص) keep their alef too
- phase 37: `orthography._restore` puts the harakat and kashida zimankit dropped from a replaced span (ة to ە, ه to ە, ي to ی) before the replacement when they came before the span's first letter, since they belong to the letter before it: رَحْمَةُ reads ڕَحْمَەُ (was ڕَحْمەَُ), legacy ئــهو reads ئــەو (was ئەــو, about 1800 words in کارامازۆف). `attached-suffix` also takes a vowel-initial run after a kashida that follows no letter ((٨)ـەمین, ـێ); the run takes in a ZWNJ so ـێ‌و still reads ـێ و
- phase 38: when an atlas entry has several readings and a font's untrusted map gives one of them that is not a letter (punctuation, figures), `Resolver._resolve` takes that value as the hint (`Entry.choose`), so no word-list alternatives are left: 002's Word subset draws its period with the outline a reference font gives both . and ', and the word list picked ' (بکە''''). Letters of untrusted maps are never used this way (glyph-order maps give wrong letters)
- phase 39: glyphs of symbol fonts (bullets, boxes, checks) are read by outline from the hand-labelled `data/symbols.json` (fingerprint -> character; `glyphs/symbols.py`, `symbol_for`, source `symbol`), first on the untrusted path of `Resolver._resolve`, and are never word-list variables (`extract._pua_variables`, `_unknown_variables`): Symbol's bullet at U+F0B7 was pooled with the private-use letters and the word list read it as ە (016: 69, 032), Wingdings' ❖ too, and Wingdings' ❑ under a U+FFFD map stayed unresolved (055: 74). Entries hold Symbol's • and 22 Wingdings bullets, boxes and checks; to add one, fingerprint the glyph with `symbols.fingerprints` and label it from a render
- phase 40: drawn rectangles of at least `FRAME_MIN` (24 pt) each way (`tables.find_frames`, PyMuPDF `get_drawings`, `re`/`qu` items; warning `frames-failed`, independent of `--no-tables`) are reading regions when they hold `FRAME_ROWS` (2) lines that draw more than spaces, no glyph outside reaches into them, no text outside continues their lines within `FRAME_GAP` (0.5 font size) and fewer than `ALIGNED` (half) of their rows have a baseline outside within `FRAME_ROW` (0.25 font size) (`order._frames`): a box behind part of a paragraph, a running head boxed with a row of spaces (050) and the framed columns of a table (028's phrasebook) are no regions. The outermost such frames are taken out, the rest of the region is split into columns, and each frame is ordered the same way (frames inside it too) and put before the first line below it in its column (`_order_region`, `_insert_at`): 055's sheets frame two halves of two book pages each, and book page 7 wraps its text round a framed sidebar; before, all four pages interleaved. Columns at least `PAGE_WIDTH` (20) font sizes wide on shared baselines are book pages when `PROSE_FULL` of each side's lines start at its edge, at any gap (`_prose_columns`; text wrapped round a box fills no line)
- phase 41: glyphs under an opaque filled rectangle drawn after them are invisible, like render mode 3 (`runs.hidden_chars`, `opaque_fills`): the rectangle must cover the glyph's box (`COVER_EDGE`, 1 pt), is cut to its clip paths, and is skipped inside a transparency group (it may carry a soft mask: a school book draws gradient headings through page-wide fills in groups). The trace's drawing order is checked in a render (`COVER_ZOOM` 2): the glyph's box without visible glyph boxes (at least `COVER_SEEN`, a third) must show the colours of the later fills within `COVER_FLAT` (32), fill edges not compared; a covered space follows the nearest glyph before it in its span. 050 and 002 draw a running head or callout twice, a white box over one copy, and the copies interleaved (لەلبەنبنی); 027's running heads and 010's folios sit under boxes. Where visible glyphs cover most of a hidden one it stays (050's Latin 7 beside ٧)
- phase 42: list items in `layout/blocks.py` (`BULLETS`, `_LIST`) also start with the decorative bullets of symbol fonts (❑ ❒ ❖ ➢ ◆ ◇ ⬥ ⬧ ⧫ ⇨ ◻ ❍; 055's 74 ❑ items), a number with a slash and a space (`١/ `, `85/ `; 012, 005), not before a digit (dates), and one abjad letter with `-`, `–` or `)` and a space (`أ-`, `ب-`, `پ-`, `ح)`; rezman, 002, 041). ✓ ✗ ☑ ☒ carry meaning and stay text. Converters strip only bullets, so lettered and numbered items keep their marker
- phase 43: a zero-advance glyph nothing read in a C1–C3 font is a shadda pair when its contours are exactly the shadda's plus one vowel's, each group moved as a whole (`glyphs/markpairs.py`, `composed_marks`, `read_pair`, source `self`): shadda and vowels come from the cmaps of every font of the document, since a subset rarely keeps the shadda it composed with, and a vowel whose outline another shares (fatha and kasra) is told by its place, above or below the shadda. 004's UniSIRWAN subsets draw about 690 shadda+vowel glyphs (gids 1157–1162) with stripped GSUB and U+FFFD maps. The reading needs a font of the extracted pages that maps a plain shadda
- glyph review (`review/`, `kurdpdf review scan|serve|check`): `scan.py` records unresolved (source None) and word-list (source `wordlist`) glyphs per PDF, without OCR and without review labels, keyed by fingerprint (`nofp-<file>-<xref>-<gid>` without an outline), with SVG outline, font, page, origin, line context (`context`, other unread glyphs as □), crops (`CROPS_PER_KEY`) and suggestions (map value, glyph name, word-list choice, `PUA_CANDIDATES` scored by known words, marks for zero-advance glyphs); `store.py` keeps `temp/review/` (`scans/<sha16>.json`, `crops/`, append-only `reviews.jsonl`, `labels.json`, `checks.json`); `server.py` serves `review/index.html` on the `web.Handler` protections. `--review-labels` (`KurdPDF(review_labels=...)`) gives resolved outlines source `review` (0.9) after mark pairs and before `ctx.choices`; `review check` re-extracts reviewed occurrences without labels and records agrees/differs/unresolved
- private-use glyphs (phase 15): glyphs whose map gives U+E000–F8FF in C1–C3 fonts become word-list variables pooled by (family, value) (`extract._pua_variables`); `choose_letters` counts legacy words as known through `heh_spellings` (never with ەە) for group variables only, ties broken by words known as written
- « » are punctuation in the census, not Latin-1 letters (phase 16): a subset drawing only quotes and spaces is `latin`, not C4 without a table
- spans go to the font whose BaseFont they name before fonts that only share a face name (phase 17: a bold program named with its family); the map check folds presentation forms to their base letters; 12 letters are enough for a symbol-cmap font's text to read as Latin words
- re-encoded fonts (phase 18, `glyphs/near.py`): when a C1–C3 font's glyphs miss the atlas, the atlas font holding most of its exact matches (at least 10) is loaded from its recorded path and the missing glyphs are compared by outline (same commands, every coordinate within 3 units of a 1000-unit em); a match borrows that glyph's atlas entry for the document only (`Atlas.with_entries`). Needs a user atlas whose font files are still on disk
- the verification threshold warning and `--strict` (exit code 6)
- legacy tables for Ali-K, Ali-A and Zanest (`glyphs/legacy.py`, `data/legacy/`), identified by fingerprint, with mark composition (ڕ ڵ ۆ ێ); also for C1 fonts with legacy outlines whose Arabic map disagrees with the table (`map_agreement`)
- the Halabja-family table (phase 19, `data/legacy/halabja.json.gz`, `HAND_LABELLED`): one byte encoding for HalabjaRegular, MewlewiRegular, KerkukRegular, DiyarbekirRegular, NesrinRegular and NaliRegular, read from glyph renders (not derived from reference fonts); ligatures and the 0x3F kashida stub have form ""; glyphs of the "+1"/"+2" subsets (codes reassigned by the producer) are keyed by fingerprint only; a narrow blank glyph without a value (narrower than a word gap) is no space in `layout/order.py`
- glyph orders of legacy fonts (phase 20): Ali-K/Ali-A/Zanest tables carry the glyph orders (gid -> slot) of the family's fonts (`LegacyTable.orders`, collected by `derive_tables`); `gid_order` checks a PDF font's glyph IDs against them by fingerprint slot, else ToUnicode slot, and needs `ORDER_MIN` (10) agreeing glyph IDs and `ORDER_AGREE` (0.75) of those compared; then `slot_for` reads glyphs without a known outline by glyph ID (Word's renumbered codes, its "!" kashida and ligatures). Hand-labelled Ali slots in `ALI_SHARED` (الله/لمح/لمج ligatures, quotes, × ÷ * , and ornate parentheses)
- unknown legacy designs (phase 21): a C4 font no fingerprint or name identifies gets the table whose order it follows (`gid_order`) and that reads `ORDER_COVER` (0.95) of its outlined glyphs (`legacy.by_glyph_order`); Ali-K and Ali-A share slots, so each candidate decodes the font's text and `orthography.sorani_rank` (zimankit language ID on the text as written, not normalized) picks; "…" counts as a number mark in `census.reads_as_latin` (dot leaders of a table of contents)
- phase 22: in fonts with untrusted maps, a glyph HarfBuzz gives no extents (`resolve.draws_nothing`) and a .notdef (gid 0) written for a space are blanks; `census.reads_as_latin` counts only lower-to-upper case flips inside words and reads text that is only URLs/emails (zimankit `URL_RE`, `EMAIL_RE`) and figures as Latin; the atlas and `self_shape_map` record the الله/لله word ligatures (`atlas.WORD_LIGATURES`, `word_glyph`, retried with `dlig`)
- phase 23: shadda + vowel drawn as one glyph is recorded as one mark (`atlas.SHADDA_PAIRS`, form `markpair` in `_strings`, chars "ّ"+vowel, form `mark`) in the atlas and `self_shape_map`; Ali-A harakat 0xE4–0xF3 and the ones Ali-K shares are hand-labelled (`ALI_SHARED`, `ALI_A_MARKS`; Ali-K's 0xE4/0xEA/0xF2 are its v marks)
- separate dot glyphs (`glyphs/dots.py`): fonts that draw dotted letters as a dotless body plus dot glyphs (U+FBB2–FBC1) and marks; dots attach to the nearest base by ink, U+FFFD bodies become tooth or feh letters from the dots they carry across the document (pooled by fingerprint)
- symbol-cmap fonts whose text reads as Latin words or figures are `latin`, not C4 (`census.reads_as_latin`)
- `/Rotate` pages mapped to upright coordinates
- OCR through the system `tesseract` binary (`ocr/`): whole pages for scanned pages, low coverage and `--ocr always`; single lines with many unresolved glyphs (method `mixed`); whole page when most lines need it. `Page.ocr` records provider, model, confidence and the raw OCR output. Measured accuracy in `docs/ocr.md` (spike S-6)
- batch conversion: files, folders, quoted globs; duplicates converted once; output name clashes are an error; any exception stops one file, not the batch; rich progress per file and page (`Output.progress`, `extract(progress=...)`), hidden under `--raw`
- local web page (`kurdpdf web`, `web/`): standard-library HTTP server on 127.0.0.1, per-run token (query for `/`, `X-KurdPDF-Token` header for the API), Host check against DNS rebinding, CSP with a per-response nonce, no request log; one job at a time, last 8 results in memory; uploads in a private temp folder removed after the job; `web/index.html` is self-contained and renders PDF text only with `textContent`
- docs: `docs/` (install, usage, architecture, fonts-and-atlas, ocr, development, kurdish-support), `CONTRIBUTING.md`, `CHANGELOG.md`, `LICENSE`

C5 fuzzy matching was tried and not shipped (unreliable across designs); C5 lines are read by OCR. No OCR model is shipped. See `PRD.md` section 9 if it exists locally (it is gitignored).

## Commands

```sh
uv sync                                   # install (Python 3.14, uv)
uv run pytest                             # tests; real-PDF tests skip if the PDFs are absent
uv run ruff check .                       # lint (must pass)
uv run ruff format --check .              # formatting (must pass)
uv run kurdpdf inspect book.pdf --fonts   # diagnose a PDF
uv run kurdpdf book.pdf --format txt,json --out out/
```

Filter long output (`| tail -40`). Never paste full logs or whole JSON exports into a conversation.

## Hard rules

1. **Never commit PDFs or fonts.** `*.pdf`, `temp/` and `temp-different-pdf-files/` are gitignored test material. Test PDFs are generated at test time with PyMuPDF (`tests/conftest.py`).
2. **HarfBuzz is the only glyph engine.** Load, draw, measure and shape font programs with `uharfbuzz`. Do not add fontTools, FreeType bindings or other font parsers for glyph work. PyMuPDF is used for PDF structure, text traces, rendering and font-program extraction.
3. **Identify fonts by glyph outline fingerprints, not by names.** Subset tags and internal names differ between producers (BaseFont `UnikurHI` is internally `Unikugor`). Use names only as hints.
4. **Kurdish language logic goes through zimankit** (`pip install zimankit`): normalization, orthography and the word list. Do not write your own Sorani normalizer or word list.
5. **Faithful first.** The `raw` and `resolved` layers never change the text. Normalization happens only in the separate `text` layer, through the zimankit wrapper in `text/orthography.py`. That wrapper never removes content (digits, URLs, emails, emoji, harakat, tatweel, ZWNJ). Every rule is named and can be turned off, and `--no-orthography` or `--layer resolved` gives the untouched text.
6. **No attribution to AI tools** in commits, PRs, issues, code comments or docs. Do not cite or credit other Kurdish PDF projects in code or docs.
7. Commit only when the maintainer asks.

## Font classes (`kurdpdf.model.FontClass`)

| Class | Meaning | Recovery (phase) |
|---|---|---|
| C1 | Unicode font, good ToUnicode | raw text, bidi and joiner fixes (1–2) |
| C2 | bad map (U+FFFD, PUA, letters that disagree with the font's GSUB forms) but loadable program | glyph atlas by fingerprint (2), word list (3) |
| C3 | Arabic presentation forms, often visual order | base letters, position ordering (2) |
| C4 | legacy Latin/symbol-mapped Kurdish font | per-font legacy table (4, 19) |
| C5 | opaque program (MSTT31, Type 3) | line or page OCR (6) |
| C6 | no usable program (not embedded or HarfBuzz can't load it) | OCR (6) |
| latin | no Arabic-script text | raw |
| unused | no visible glyphs | ignored |

Page methods: `raw`, `unicode`, `recovered`, `ocr`, `mixed`, `no-text` (scanned pages, "C7").

## Layout

```
src/kurdpdf/
  cli.py, commands/      argparse CLI: convert, inspect, atlas, lexicon, web, manual
  extract.py             KurdPDF API: open, census, pages, warnings
  pdf/document.py        validation and opening (limits, password, encryption)
  pdf/runs.py            texttrace spans -> glyphs, span to font matching
  pdf/census.py          text statistics and font classification
  glyphs/faces.py        HarfBuzz face loading (sfnt and bare CFF)
  glyphs/fingerprint.py  outline fingerprints
  glyphs/atlas.py        atlas format, builder, user/shipped locations
  glyphs/resolve.py      per-glyph resolution chain (FR-23 to FR-40)
  glyphs/gsub.py         ToUnicode check against the font's joining forms (C1 -> C2)
  glyphs/verify.py       shape-back verification score
  glyphs/legacy.py       C4 legacy tables: slots, identification, marks, derive_tables
  glyphs/dots.py         dotless bodies and separate dot glyphs folded into letters
  glyphs/near.py         near outline matches against the reference font (re-encoded fonts)
  data/legacy/           shipped legacy tables (gzip JSON, derived from outlines)
  layout/order.py        lines, spaces, joiners, bidi from glyph positions
  metrics.py             CER and WER
  text/orthography.py    zimankit orthography wrapper, named rules, language gating (text layer)
  text/lexicon.py        word list import, storage and lookup
  text/ambiguity.py      settles ambiguity classes per word with the word list
  layout/blocks.py       paragraphs, headings, lists, tables, furniture across pages
  layout/tables.py       ruled table grids and cell assignment
  ocr/                   provider interface, tesseract.py (binary, TSV), preprocess.py (image steps), run.py (page/line OCR)
  web/                   local web page: __init__.py (App jobs/exports, Handler, Server), index.html
  review/                glyph review: scan.py (records unread glyphs), store.py (temp/review/ store), server.py, index.html
  converters/            txt, md, docx (docx.py) and json export (schema_version 1)
  data/kurdpdf.schema.json  JSON Schema for the JSON export (tests validate against it)
  config.py, output.py   TOML config, console views (table/console/pprint, --raw)
tests/                   pytest; fixtures generated at runtime
temp/                    local research workspace (gitignored): fonts/, spikes/, data/, README.md
```

## Testing

- Tests that need a Sorani font look in `KURDPDF_TEST_FONT` or `temp/fonts`, and skip when there is none.
- Tests never use the system's Tesseract models: an autouse fixture points `KURDPDF_TESSDATA` at an empty folder. OCR tests take the `ckb_tessdata` fixture (`KURDPDF_TEST_TESSDATA` or `temp/ocr/tessdata_best`) and skip without Tesseract or a ckb model; the rest use a stub provider.
- Tests marked `realpdf` use `temp-different-pdf-files/` and skip when it is missing.
- Add a test for every bug fix and every new font case.
- DOCX direction is tested by reading the XML (`tests/test_exports.py`); record manual Word/LibreOffice checks in `docs/kurdish-support.md`.
- Tests never touch the developer's atlas (an autouse fixture points `KURDPDF_ATLAS` at a temp path). Tests that need one build it from the Sorani test font.
- The resolved layer must stay faithful: never strip or normalize characters in `resolve.py` or `layout/order.py`.
- To test a new kind of PDF, put it in `temp-different-pdf-files/` locally, run `kurdpdf inspect`, and write the expected classes into `tests/test_realpdf.py`. Never commit the PDF.
