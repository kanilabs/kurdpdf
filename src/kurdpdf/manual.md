# KurdPDF manual

KurdPDF extracts Central Kurdish (Sorani, `ckb`) text from PDFs. Kurdish PDFs often carry a
broken text layer: wrong letters, Arabic presentation forms, legacy Latin-mapped fonts, or no text
at all. KurdPDF does not trust that layer. It reads the font programs embedded in the PDF with
HarfBuzz and identifies glyphs by their outlines.

Status: phase 8. It identifies glyphs with a glyph atlas built from reference fonts, rebuilds the
reading order from glyph positions, verifies the result by shaping it again, settles look-alike
letters with a word list, and applies the Sorani orthography rules in a separate text layer.
Legacy Ali-K, Ali-A, Zanest, Dilan (K-Dylan), KXt and Halabja-family fonts are read through shipped tables, identified by glyph
outlines (no atlas needed for them). It writes TXT, Markdown, DOCX, ODT, RTF, HTML, LaTeX, EPUB and JSON. Scanned pages, and
pages or lines where too few glyphs could be identified, are read by OCR with Tesseract when it is
installed (see "OCR").

Build an atlas once before converting. Without one, only the PDF's own text layer is used:

    kurdpdf atlas build --font /path/to/unicode/kurdish/fonts

## Commands

    kurdpdf FILE.pdf [options]           shortcut for `kurdpdf convert`
    kurdpdf convert INPUT... [options]   extract and write files
    kurdpdf inspect FILE.pdf [options]   show fonts, classes, pages, warnings; writes nothing
    kurdpdf atlas build|list [options]   build or show the glyph atlas
    kurdpdf lexicon import|list [...]    import or show the Sorani and Kurmanji word lists
    kurdpdf web [options]                convert in your browser (local page)
    kurdpdf review scan|serve|check      review glyphs KurdPDF could not read
    kurdpdf pages ACTION FILE [options]  info, extract, split, merge, rotate, delete, images
    kurdpdf skill install|show           the KurdPDF skill for AI coding agents
    kurdpdf help COMMAND [ACTION]        help for one command, e.g. `kurdpdf help pages split`
    kurdpdf manual                       this text

Global options (before the command): `--raw`, `--verbose`, `--view table|console|pprint`,
`--config FILE`, `--version`.

### convert

| Option | Meaning |
|---|---|
| `--format txt,md,docx,odt,rtf,html,tex,epub,json` or `all` | output formats (default `txt`); RTF opens in Word and saves from there as .doc |
| `--out DIR` | output folder (default: next to each PDF) |
| `--overwrite` | replace existing files (otherwise exit code 5) |
| `--recursive` | with a folder input, include subfolders |
| `--page-separators` | `--- page N ---` lines in TXT, `<!-- page N -->` in Markdown |
| `--glyphs` | every glyph in JSON: gid, ToUnicode, font xref, origin, bbox, size, fingerprint |
| `--pages 1,3,5-7` | only these pages |
| `--password PW` | password; also `KURDPDF_PASSWORD`, or a prompt on a terminal |
| `--max-pages N`, `--max-file-mb MB` | refuse larger inputs |
| `--compact` | one-line JSON |
| `--layer best\|resolved\|raw` | text written to every format except JSON: the most processed layer (default), the text rebuilt from glyphs, or the PDF's text layer (no paragraphs or headings) |
| `--no-furniture` | leave out page numbers, running headers and footers, and lines repeated on most pages |
| `--no-tables` | read ruled tables as ordinary lines instead of table cells |
| `--font NAME` (`--docx-font`) | font named for Kurdish text (default: Sahel); Latin text takes Manrope |
| `--mark-unresolved` | write U+FFFD for glyphs no source identified (default: leave them out) |
| `--atlas FILE` | use only this atlas: the user and shipped ones are not loaded (also for `inspect`) |
| `--lexicon FILE` | use this word list instead of the imported one (also for `inspect`) |
| `--review-labels FILE` | read glyphs as decided in `kurdpdf review` (`labels.json` or its folder) |
| `--no-orthography` | no `text` layer; the resolved layer is the best one |
| `--rules=-name,+name` | turn orthography rules off or on (see "Orthography") |
| `--language LANG` | line languages: `auto` (detect), `ckb`, `fa`, `ar` (force for Arabic-script lines), `off` |
| `--min-verification X` | shape-back score (0 to 1, default 0.8) below which lines and pages are reported |
| `--min-known-words X` | share of known words (0 to 1, default 0.5) below which a page gets `low-known-words` |
| `--min-coverage X` | share of resolved glyphs (0 to 1, default 0.6) below which a page is read by OCR (`--ocr auto`) or its text is left out |
| `--strict` | exit code 6 when a page scores below `--min-verification` or has `latin-mismatch` or `low-known-words`; files are still written |
| `--ocr auto\|always\|never` | when to use OCR (default `auto`; `inspect` defaults to `never`); see "OCR" |
| `--ocr-lang MODEL` | Tesseract model, such as `ckb` (default `auto`) |
| `--tessdata DIR` | folder with `.traineddata` models; also `KURDPDF_TESSDATA` |
| `--ocr-preprocess STEPS` | image steps before OCR, `none`, or `auto` (three chains, keeps the one with most known words) |

Inputs are files, folders and globs; a quoted glob such as `"books/**/*.pdf"` is expanded by
KurdPDF. A file named twice is converted once, and two inputs that would write the same output
name into one folder are an error for the second. A failed file, even one that hits a bug, does
not stop a batch. The summary lists done, warned and failed files. On a terminal a progress bar
shows files and pages; `--raw` hides it.

### inspect

`--fonts` shows only the census, `--page-table` only pages, `--json` prints the full result.
The page table shows the method, the share of glyphs resolved (coverage) and the shape-back
verification score (0 to 1).

### atlas

The atlas maps glyph outline fingerprints to characters. `kurdpdf atlas build --font PATH`
(repeatable; default: `[atlas] font_dirs` in the config) shapes every Unicode Arabic-script font
under PATH with HarfBuzz and adds its glyphs to the user atlas (`$KURDPDF_ATLAS`, or
`~/.local/share/kurdpdf/atlas.json.gz` on Linux). Fonts already in it are skipped; `--fresh`
starts over and `--output FILE` writes elsewhere. Use fonts you have the right to use.
`kurdpdf atlas list [--fonts]` shows the atlases in use.

### lexicon

The word list settles glyphs that draw more than one letter. KurdPDF ships none.
`kurdpdf lexicon import FILE` reads one you have and stores it as `word<TAB>frequency` in
`$KURDPDF_LEXICON`, or `~/.local/share/kurdpdf/lexicon-ckb.tsv.gz` on Linux. A `NOTICE` file
from the source is kept next to it as `lexicon-ckb.NOTICE`; respect its licence. Accepted:

- the zimankit lexicon bundle (`zimankit-lexicon-*.tar.zst`). Its lowest quality tier is skipped.
- a Parquet file with `word` and optional `frequency` and `quality_tier` columns. This needs
  pyarrow: `pip install 'kurdpdf[lexicon]'`.
- CSV, TSV or TXT (optionally `.gz`): one word per row, with an optional frequency column.

`--lang kmr` imports a Kurmanji (Latin script) list instead, to `$KURDPDF_LEXICON_KMR` or
`lexicon-kmr.tsv.gz`. A zimankit bundle that holds Kurmanji words gives both lists in one
import. The Kurmanji list only scores pages (`known_word_ratio`); it settles no glyphs.

Without an imported list, a few dozen common function words are used. `kurdpdf lexicon list`
shows the list in use.

### web

    kurdpdf web [--host 127.0.0.1] [--port 8765] [--no-browser] [--max-upload-mb 200]

Starts a web page on this computer and opens it in your browser. Choose or drop a PDF, set the
pages, OCR mode and password if needed, and press Convert. The page shows each page's method,
coverage, verification score and OCR confidence, the fonts and their classes, the warnings, and
the text in the layer you choose. Downloads: TXT, Markdown, DOCX, ODT, RTF, HTML, LaTeX, EPUB
and JSON (Save as… lists them all; for a Word .doc, save RTF and Word keeps it as .doc). The
extraction options
of `convert` (`--atlas`, `--lexicon`, `--ocr`, `--rules`, `--no-orthography`, `--min-verification`,
`--max-pages`, `--max-file-mb`, `--ocr-*`, `--font`) apply to every file.

The text view is a reader: each paragraph, heading, list and table is a block. Turn on Pages to
see the page images beside the text (stacked on a phone), and Sync to scroll both together by the
same text; clicking a block marks its region on the page, and clicking a page shows its text.
Fonts and text size… sets the font of right-to-left (Arabic-script) text, Sahel by default, with
Vazirmatn, Estedad, any Arabic font installed on this computer, or a font file you load (TTF,
OTF, WOFF, WOFF2, up to 20 MB), and of left-to-right text, Manrope by default. Loaded files and
settings stay in this browser (IndexedDB and local storage) until you remove them or clear the
site data; they never reach the server. Downloads name the chosen right-to-left font.

The server listens on 127.0.0.1 only and prints an address with an access token; every request
needs that token, and requests naming another host are refused, so other web sites open in the
same browser cannot use it. One file is converted at a time; the results of the last 8 files stay
in memory until you stop the server with Ctrl-C. Uploads are written to a private temporary folder
and removed when their conversion ends. `--host 0.0.0.0` shares the page with your network:
anyone who has the address and token can then convert files and read the results.

### pages

    kurdpdf pages info FILE.pdf
    kurdpdf pages extract FILE.pdf --pages LIST [-o OUT.pdf] [--format LIST]
    kurdpdf pages split FILE.pdf [--every N | --at LIST] [--pages LIST] [--out DIR] [--format LIST]
    kurdpdf pages merge FILE.pdf[:PAGES]... -o OUT.pdf
    kurdpdf pages rotate FILE.pdf [--pages LIST] [--angle 90|180|270|-90] [-o OUT.pdf]
    kurdpdf pages delete FILE.pdf --pages LIST [-o OUT.pdf]
    kurdpdf pages images FILE.pdf [--pages LIST] [--dpi 150] [--image-format png|jpg] [--out DIR]

Works on pages without changing the input PDF; output names default to `BOOK-pages-5-20.pdf`,
`BOOK-1-10.pdf` (split parts), `BOOK-turned.pdf`, `BOOK-edited.pdf` and `BOOK-007.png`, next to
the input. Existing files are kept unless `--overwrite`, and an output never replaces an input.
`extract` and `split` also convert the PDFs they write with `--format` (any of the `convert`
formats, or `all`), into `--text-out DIR` or next to them, with `--ocr`, `--layer` and `--font`.
`merge` takes a page list after a colon: `a.pdf b.pdf:1-3,7`.

    kurdpdf pages extract book.pdf --pages 5-20 --format txt,docx
    kurdpdf pages split book.pdf --every 10 --out parts/
    kurdpdf pages split book.pdf --at 30,90 --format md --text-out text/

### skill

    kurdpdf skill install [--agent all|claude|agents] [--project | --to DIR] [--overwrite]
    kurdpdf skill show

Copies the ckb-pdf-to-text skill (how to diagnose and convert Kurdish PDFs with kurdpdf) into
`~/.claude/skills` (Claude Code) and `~/.agents/skills` (the shared folder that Codex, Cursor,
Gemini CLI, GitHub Copilot, OpenCode and other agents read), for every project. `--project`
installs into `./.claude/skills` and `./.agents/skills`, `--agent claude` or `--agent agents`
picks one of the two, and `--to DIR` names any other skills folder (for example
`~/.gemini/skills`). The skill is a plain `SKILL.md` in the Agent Skills format.

### review

    kurdpdf review scan INPUT... [--dir temp/review] [--recursive] [--pages 1-20] [--rescan] [--no-uncertain]
    kurdpdf review serve [--dir temp/review] [--host 127.0.0.1] [--port 8766] [--no-browser]
                         [--keep-token] [--allow-host NAME]... [--idle-minutes N]
                         [--tls-cert FILE --tls-key FILE]
    kurdpdf review check [--dir temp/review]

`scan` records every glyph KurdPDF could not read (unresolved) and every glyph only the word list
guessed (uncertain), without OCR: the outline, font and class, glyph ID, ToUnicode value, file,
page, position, the line around it, a render of the place on the page and suggestions (the map's
value, the glyph name, the word list's choice, letters that make the glyph's words known, marks for
glyphs without an advance). Glyphs are grouped by outline fingerprint across all scanned files, so
one decision covers every occurrence. A file scanned with the same version and pages is skipped
unless `--rescan`.

`serve` opens the review dashboard (same protections as `kurdpdf web`): a queue filtered by status,
kind, file and font, previous/next, the outline with its baseline, advance and ink box, the
occurrences with their renders and line context, the suggestions, and fields for the characters or
their code points (`U+0647 U+0651`, `0647,0651`, `\u0647`, `#1607` for decimal). Decisions are
resolved, unsure or ignore (not text), and can be reset. Keys: j/k next and previous, 1-9 take a
suggestion, Enter saves, u unsure, i ignore, s skip. On a phone the list and one glyph take turns on
the screen: tap a glyph, swipe for the next or previous one, and go back with the List button or the
phone's back button.

Settings: theme (system, light, dark) and the font of the Kurdish text. Sahel is the default; Estedad
and Vazirmatn are offered when fontconfig finds them on the laptop. Add another font by its path on
the laptop or by dropping a .ttf, .otf, .woff or .woff2 file on the page (at most 20 MB); it is copied
into `DIR/fonts/` and served to every device. The choices are kept in each browser.

`--keep-token` keeps the token in `DIR/token` (readable by you only), so the address stays the same
and can be bookmarked; delete the file for a new one. `--host` listens on another address (your VPN
address, to review from another device), `--allow-host` adds a name the browser may use for it (a
VPN host name), and `--idle-minutes N` stops the server after N minutes without requests. Started
by systemd socket activation, the server serves the socket systemd passes and ignores `--host` and
`--port`. On Linux, `scripts/kurdpdf-review` installs systemd user units (`contrib/systemd/`) that
start the dashboard on the first request and stop it when idle; see `docs/usage.md`.

`--tls-cert FILE` and `--tls-key FILE` serve the dashboard over HTTPS (PEM files; `--tls-key` can
be left out when the key is in the certificate file). The dashboard is an installable web app: a
manifest, icons and a service worker that keeps the last copy of the queue and of the glyphs you
opened, so the app still opens, read-only, when the laptop cannot be reached. Browsers install it
and run its service worker only on `http://127.0.0.1`, `localhost` or HTTPS, so from a phone use
HTTPS. The installed app starts at the address with the token, so use `--keep-token`.

The folder (default `temp/review/`) holds `scans/` (one JSON per PDF, named by its SHA-256),
`crops/`, `reviews.jsonl` (every decision, append-only, with the previous one), `labels.json`
(current decisions with the fonts, files and examples they were made from) and `checks.json`.

`--review-labels temp/review/labels.json` reads resolved outlines with source `review` where the
atlas, the font's own cmap and glyph names find nothing, before the word list's guess. `check`
extracts the reviewed glyphs again without labels and records whether the engine alone agrees,
differs or cannot read them.

## How glyphs are resolved

For each glyph the first source that passes its check wins:

1. ToUnicode, for C1, C3 and Latin fonts, when the atlas agrees or does not know the glyph. A
   value that names a different letter than the atlas is replaced (`tounicode-corrected`).
2. For a font whose map failed the joining-form check (C2), only the letters that passed.
3. For fonts whose map is not trusted, bullets, boxes and checks of symbol fonts, by outline
   (source `symbol`); then the atlas, by exact outline fingerprint, including base glyphs drawn
   with separate dots.
4. Labels learned from trusted fonts in the same document.
5. The embedded font's own cmap and GSUB (self-shaping), then its glyph names.
6. For a C2 font whose map gives letters in glyph order, or a glyph mapped to a private-use
   character, the letter the word list chose (source `wordlist`, see below).

Fonts that draw dotted letters as a dotless body and separate dot glyphs (their map has the
Arabic dot symbols U+FBB2 to U+FBC1) are put back together afterwards: each dot joins the letter
its ink sits on, and a body mapped to U+FFFD becomes ب/ت/ن/ی/پ or ف/ق/ڤ from the dots it carries
across the document (source `dots`).

Anything else stays unresolved; it is never guessed. Pages where less than 60% of glyphs resolve
keep the raw text (`low-coverage`).

When one outline stands for several characters (ک/ك, ی/ي, ە/ه), the choice is made in this order:

1. The ToUnicode value, if it is one of them.
2. The word list. Each combination of the word's letters is tried, and the most frequent known
   word wins (source `wordlist`).
3. Otherwise the Sorani letter, with an `ambiguous` warning.

Some producers (Word among them) write a ToUnicode map that numbers letters in glyph order, so
the initial, medial and final forms of one letter carry different letters. The font's GSUB table
still says which glyphs are forms of one letter, and whether that letter joins on both sides.
Before the pages are read, KurdPDF reads up to 40 sample pages and picks, for each such group, the
letter that makes the most words known to the word list; a choice is kept only when enough words
support it. Groups without a choice stay unresolved. Glyphs whose map gives a private-use
character (U+E000 to U+F8FF), as some Kurdish fonts do for ڵ, ێ, ڕ and the ڵا ligature, are chosen
the same way, one choice per value across the weights of one family. Words in legacy-encoded text
(ه typed for ە) count as known when their ە spelling is listed. Without an imported word list this
step is skipped with a `wordlist-needed` warning.

Every line is shaped back with HarfBuzz and compared with the drawn glyphs. Lines of five or more
glyphs that score below `--min-verification` give a `low-verification` warning.

Two more checks catch text that reads cleanly but is wrong:

- `latin_agreement`: in Unicode and Latin fonts, the Latin letters KurdPDF read against the letters
  of the PDF's own maps, scored as 1 minus the character error rate (needs 20 letters). Figures are
  not compared: Arabic fonts often map them wrongly, and reading them by outline is a correction.
  Below 0.98 the page gets `latin-mismatch` (text read through the wrong font program).
- `known_word_ratio`: the share of words of 3 letters or more that the word lists know, Sorani
  lines against the Sorani list and Kurmanji lines against the Kurmanji list (needs 20 words; a
  language with no imported list is not scored). `known_words` gives language -> [known, words].
  Below `--min-known-words` the page gets `low-known-words`.

Methods: `unicode` (ToUnicode only, all checked), `recovered` (other sources were needed),
`raw` (too little resolved), `no-text`.

A page where fewer than `--min-coverage` (0.6) of the glyphs were resolved gets `low-coverage`,
which names the fonts holding the unread glyphs (`unread glyphs in MSTT31c5f0 (C5)
100%`). With `--ocr auto` and Tesseract it is read by OCR, and `ocr.reason` says why. Otherwise its
resolved and text layers stay empty with a `text-withheld` warning, since the raw text of legacy
and unmatched fonts is Latin mojibake; `--layer raw` and the JSON `raw` field still give it.

## Orthography

The `text` layer is the resolved text after zimankit's Sorani orthography rules. It is made only
for lines identified as Central Kurdish. Lines shorter than three words take the language of their
own script on the page (Arabic script or Latin). `--language` changes that:

- `auto` (default): every line is identified (Kurdish, Persian, Arabic, English, ...).
- `ckb`, `fa`, `ar`: every Arabic-script line is that language; Latin lines are still identified.
  `ckb` normalizes them all; `fa` and `ar` leave them out of the Sorani rules (Persian takes ی ک).
- `off`: no line or block languages; exports tag right-to-left text as Kurdish.

Aliases: `ku`, `sorani`, `kurdish`, `persian`, `farsi`, `arabic`, `none`. In the config file:
`[orthography] language = "fa"`. Exports tag each paragraph with its language (HTML and EPUB
`lang`, DOCX and ODT language properties, RTF language IDs).
The `raw` and `resolved` layers are never changed.

These are always applied:

- Arabic letters become their Sorani forms (ك→ک, ي→ی).
- ه+ZWNJ becomes ە.
- Spacing and joiners are cleaned.

These are always kept:

- digits, as written
- URLs, e-mail addresses and emoji
- ZWNJ between letters

Named rules:

| Rule | Default | Effect |
|---|---|---|
| `punctuation` | on | `, ; ?` and `٪` become `، ؛ ؟ %` |
| `legacy-heh` | on | word-final ه becomes ە, only in text detected as legacy encoded |
| `legacy-heh-medial` | on | in the same texts, ه inside a word becomes ە where the word list knows that spelling (listed words and words with no known spelling stay as written); with a word list, a page also counts as legacy encoded when more of its words are known with ە than as written |
| `initial-r` | on | word-initial ر becomes ڕ |
| `initial-hamza` | on | ئ is added before a word-initial vowel |
| `attached-suffix` | on | no ئ before a vowel-initial suffix joined to a hyphen, slash, a kashida after no letter ((٨)ـەمین), or a bracket or quote that closes the word before it ((ڕوانگە)ەوە, «کورد»ەکان, /-ەکە/); a bracket or quote that opens the token cites a suffix starting with ە ێ ۆ ((ێ)) |
| `arabic-initial` | on | with a word list, a word that begins with ا أ إ آ, has no Kurdish-only letter and is not in the list keeps its alef (ابن, احمد of quoted Arabic, not ئابن, ئاحمد); on a page that writes ئ itself, words with أ إ آ always do |
| `arabic-words` | on | a word with no Kurdish-only letter that begins with the Arabic article (ال, وال, or لل before two more letters) or has أ إ after a letter other than ل ا آ keeps ة, أ, إ and final ه (ك ي still become ک ی): السنة, الإسلامیة, فإذا, not السنە, الئسلامیە, فئیذا |
| `strip-harakat` | off | remove short-vowel marks |
| `strip-tatweel` | off | remove tatweel |

Example: `--rules=-initial-r,+strip-harakat`. In the config file: `[orthography] rules = [...]`.
The zimankit version is recorded in the JSON under `tools`.

## Font classes

| Class | Meaning | What the text layer looks like |
|---|---|---|
| C1 | Unicode font, good ToUnicode map | correct letters (phase 2 verifies them against outlines) |
| C2 | Unicode font, bad map | U+FFFD, private-use characters, wrong letters |
| C3 | presentation forms | `ﮐﻮﺭﺩ` instead of `کورد`, often in visual (reversed) order |
| C4 | legacy Latin/symbol-mapped fonts (Ali-K, Ali-A, Zanest, Dilan, Mewlewi, Halabja) | Latin-1 gibberish such as `ÆÉÊ`; Ali-K, Ali-A, Zanest, Dilan, KXt and the Halabja family are read through legacy tables (evidence `legacy table …`), also when an Arabic ToUnicode map disagrees with the table |
| C5 | custom or opaque encodings (MSTT31…, Type 3), Quran page fonts (a glyph per word) | unmapped or arbitrary codes |
| C6 | no usable font program (not embedded, Type 1, damaged) | whatever the map says; cannot be checked |
| latin | Latin-script text | normal |
| unused | listed but draws nothing | – |

Pages without any visible text have method `no-text`; image-covered ones get a `scanned`
warning and are read by OCR when it is available (method `ocr`).

## JSON

    {"schema_version": 1, "kurdpdf_version": "...", "document": {
       "path", "page_count", "metadata",
       "fonts": [{xref, name, subset_tag, internal_name, type, encoding, program, embedded,
                  to_unicode, loadable, glyph_count, upem, tables, font_class, evidence,
                  pages, glyphs_used, distinct_fingerprints}],
       "pages": [{number, method, width, height, glyph_count, image_count,
                  raw, resolved, text, languages, line_languages, coverage, sources, verification,
                  latin_agreement, known_word_ratio, known_words,
                  warnings, blocks: [{kind, start, end, direction, lang, level, size, bbox, furniture,
                                     rows, cols, cells}],
                  ocr: null | {provider, model, confidence, lines, regions, preprocessing, reason,
                              tessdata, model_sha256, latin_model, latin_lines, raw},
                  glyphs?}],
       "warnings": [{code, message, page}],
       "tools": {"kurdpdf": "...", "commit": "...", "zimankit": "...", "lexicon": "...", "ocr": "...",
                 "data": {"atlas": [{path, sha256, entries}], "lexicon": {path, sha256, words},
                          "lexicon-kmr": {...}, "review-labels": {path, sha256, labels}},
                 "config": {orthography, language, min_verification, min_known_words,
                            min_coverage, ocr, ocr_lang, ocr_preprocess, tessdata, tables,
                            mark_unresolved}}}}

`tools` records what a run used, so it can be repeated: the KurdPDF version, the git commit when
it runs from a checkout (`-dirty` with local changes), each atlas file loaded (the user atlas
first, then the shipped one; `--atlas FILE` loads that file alone), the word lists and review
labels with their SHA-256 and size, and the effective settings (`orthography` holds every rule
on or off, or false). `ocr.tessdata` and `ocr.model_sha256` name the model folder and the hash of
each `.traineddata` used. `ocr.latin_model` and `ocr.latin_lines` say how many weak lines a
Latin model (`kmr`, else `eng`) read better than the Kurdish one.

There are three text layers:

- `raw` is the PDF's text layer.
- `resolved` is the text rebuilt from the identified glyphs.
- `text` is the resolved text after the orthography rules.

A layer that could not be made is `null`. Text output uses the most processed layer available.
`languages` counts the page's lines per language; `line_languages` names each line's (ISO 639-3,
"" for lines without letters, empty with `--language off`), and a block's `lang` is its lines' commonest.

The JSON Schema ships with the package (`kurdpdf/data/kurdpdf.schema.json`).

## Page structure and formats

Lines of the resolved layer are grouped into `blocks` (the `text` layer has the same lines, so the
same blocks apply; the `raw` layer has none). `start` and `end` are line indexes, end exclusive.

- `paragraph`: a new one starts after a short last line, at an indented first line, at a gap
  larger than the line pitch, or where the size or direction changes.
- `heading`: at most 3 lines set at least 15% larger than the body text; `level` 1–3 by size.
- `list`: a line that starts with a bullet or a number such as `1-`, `٢.` or `3)`.
- `footnote`: smaller lines under a short separator rule in the lower half of the page, the first
  starting with a note number or an asterisk (`1`, `(١)`, `[2]`, `*`); a new block at each
  numbered note. HTML and EPUB mark them `class="footnote"`; the other formats write paragraphs.
- `furniture`: `page-number`, `header-footer` (the same line in the top or bottom 12% of several
  pages, or nearly the same when a letter differs from page to page; digits do not count) or
  `repeated` (on at least half the pages). Kept unless `--no-furniture`.
- `table`: a grid drawn with lines on the page. `rows` and `cols` give its size and `cells` lists
  `[row, column, start, end]`, with columns in reading order (the first one is on the right in a
  right-to-left table) and `start`/`end` as line indexes. Grids that touch the page edge (page
  frames), boxes around a single paragraph and grids with mostly empty cells are not tables.
  Off with `--no-tables`.

TXT keeps the lines of the page with a blank line between paragraphs. Markdown joins a paragraph's
lines, writes headings with `#` and list items with `-`, and escapes characters Markdown would
read; the text itself is not changed. DOCX has right-to-left paragraphs (`w:bidi`), Arabic-script
runs marked `w:rtl` with the complex-script font and language `ku-Arab-IQ`, and one DOCX page per
PDF page. Install the named font (or pass `--font`) to see the text in it.

Tables: TXT writes one line per row with the cells separated by tabs, Markdown a pipe table whose
first row is the header, DOCX a bordered table (right-to-left tables have the first column on the
right). Tables without ruling lines are read as ordinary lines, row by row.

Two columns are read right column first when their lines do not share baselines (for example two
book pages on one scanned sheet). Columns whose lines sit on the same baselines are split too when
both are justified prose: wide, about as wide as each other, close together, mostly filled edge to
edge, and not rhymed. Two columns at least 20 font sizes wide whose lines start at the same edge
are book pages and are split at any distance. Otherwise they are read across, so a poem set in two
halves and a table without ruling lines stay whole.

Text the reader cannot see is left out: invisible text (an OCR layer) and text painted over with
an opaque box drawn after it, when the page render shows only the box there.

A drawn frame that holds two lines or more, with no text outside running into it or on along its
lines (the framed columns of a table share their rows, so they are not regions), is read as a
region of its own (a text box, or one half of a sheet printed with several
book pages). Its lines come before the first line below it in its column, so a sidebar follows the
text beside it.

## Config file

TOML at `$KURDPDF_CONFIG`, else `$XDG_CONFIG_HOME/kurdpdf/config.toml`
(`%APPDATA%\kurdpdf\config.toml` on Windows). Flags beat the file; the file beats defaults.
Unknown keys are an error.

    [output]
    formats = ["txt", "json"]
    dir = "out"
    overwrite = false
    page_separators = false
    furniture = true
    docx_font = "Vazirmatn"
    compact = false

    [console]
    view = "table"      # table | console | pprint
    color = true

    [limits]
    max_pages = 5000
    max_file_mb = 1000

    [atlas]
    font_dirs = ["/path/to/reference/fonts"]   # used by `atlas build` when --font is not given

    [orthography]
    enabled = true
    rules = ["-initial-r"]
    language = "auto"               # or ckb, fa, ar, off

    [lexicon]
    path = "/path/to/words.tsv.gz"   # default: the imported word list
    kmr_path = "/path/to/kmr.tsv.gz" # default: the imported Kurmanji list

    [checks]
    min_verification = 0.8
    min_known_words = 0.5
    min_coverage = 0.6
    strict = false

    [ocr]
    mode = "auto"         # auto | always | never
    lang = "auto"         # a Tesseract model name, such as "ckb"
    tessdata = "/path/to/tessdata"
    preprocess = "gray,invert-dark,border"   # the default; or "none"

    [web]
    host = "127.0.0.1"    # another address shares the page with the network
    port = 8765           # 0: any free port
    open_browser = true
    max_upload_mb = 200

## Exit codes

| Code | Meaning |
|---|---|
| 0 | success |
| 1 | some files in a batch failed, or an unexpected error |
| 2 | wrong command-line usage |
| 3 | input problem: not a PDF, damaged, password, empty, over a limit |
| 4 | config file problem |
| 5 | output file exists (use `--overwrite`) |
| 6 | `--strict`: a page scored below the verification threshold, or has `latin-mismatch` or `low-known-words` |

## Privacy and safety

No network access. OCR runs the local `tesseract` program; its page images go to a private
temporary folder that is removed afterwards, also after an error. PDF JavaScript, actions and attachments are never run or opened. Passwords
never appear in output, logs or JSON. `kurdpdf web` keeps no request log and sends nothing
to the internet; the page loads no outside scripts, fonts or images.
