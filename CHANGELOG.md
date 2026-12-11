# Changelog

## 0.3.1 (2026-12-11)

### Changed

- Requires zimankit 0.7 (`zimankit>=0.7.0,<0.8`). Its orthography, language identification and
  normalizer are unchanged; its Sorani and Kurmanji verb and function-word data and morphology,
  which the word-list lookups use, are updated.

## 0.3.0 (2026-12-10)

### Added

- Silent corruption checks. Each page records `latin_agreement` (the Latin letters read in
  Unicode fonts against the PDF's own maps, 1 − CER; figures not compared) and
  `known_word_ratio` with `known_words` (words known to the Sorani list on Sorani lines and to the
  Kurmanji list on Kurmanji lines). Warnings `latin-mismatch` (below 0.98) and `low-known-words`
  (below `--min-known-words`, default 0.5, config `[checks] min_known_words`); `--strict` fails on
  either, so Latin text read through the wrong font no longer passes on a good shape-back score.
- `kurdpdf lexicon import --lang kmr` imports a Kurmanji word list (`$KURDPDF_LEXICON_KMR`,
  `[lexicon] kmr_path`); a zimankit bundle with Kurmanji words gives both lists at once.
  `kurdpdf lexicon list` shows both.
- `--min-coverage` (config `[checks] min_coverage`, default 0.6): a page whose resolved share of
  glyphs is lower goes to OCR under `--ocr auto`, and the low-coverage warning names the fonts
  holding the unread glyphs (`unread glyphs in MSTT31c5f0 (C5) 100%`). Page OCR
  records why it ran in `ocr.reason` (`scanned: …`, `low-coverage: …`, `n of m lines with mostly
  unresolved glyphs`, `--ocr always`).
- Reproducibility record in the JSON `tools`: the KurdPDF version and git commit (from a
  checkout), `data` (each atlas file loaded, the word lists and review labels, with path, SHA-256
  and entry count) and `config` (rules, language, thresholds, OCR mode, preprocessing, tessdata,
  tables). Page OCR records `tessdata` and `model_sha256` (each `.traineddata`). `--atlas FILE`
  is documented as loading that file alone, which converts without the user atlas.
- OCR reads weak lines again with a Latin model (`kmr`, else `eng`) when one is installed and
  keeps the Latin reading when it is clearly more confident and mostly Latin letters
  (`ocr.latin_model`, `ocr.latin_lines`): English bibliography lines and etymologies in Sorani
  books were read as Arabic-script junk.
- `--ocr-preprocess auto` reads each OCR page with three image chains and keeps the reading with
  the most known words (opt-in; three times slower, about +0.01 known-word ratio on four scans).
- Dilan legacy table (`data/legacy/dilan.json.gz`, hand-labelled from glyph renders): the
  K-Dylan / KD… fonts (K-Dylan-Avesta, KDNali, KDGoran, KDZara and the rest of the family) draw
  Kurdish letters at U+F200–F2FF. Fonts a printer driver downloaded with decimal glyph names
  (`G4`, `G100`) are read by their original glyph IDs; names of two digits, which fit both hex and
  decimal, take the base a sibling font confirmed. A driver font the census calls C2 whose name
  names a legacy family is tried with that family's table. Dilan's stroke mark makes ک into گ.
  ڕیشەی وشە went from withheld pages to about 0.97 coverage.
- KXt legacy table (`data/legacy/kxt.json.gz`, hand-labelled from glyph renders): the Mac
  Arabic XT fonts of Kurdish books (KXtGIHaneLight, KXtGIhaneBold, KXtSHAreQXL, KXtSAlwaBold and
  their …Arabic layouts) are read by fingerprint; the Kurdish layout's : and ; are the v above and
  below. Pitokekani's book went from withheld pages to full coverage (known words about 0.93).

### Fixed

- Latin text in non-embedded simple fonts is no longer decoded through a same-named embedded
  font's glyph table (letters shifted by two: W→U, e→c, m→k, 1→/). A span goes to an embedded
  program only when its glyph IDs are that program's own (its Identity ToUnicode or its outlines
  agree); otherwise it stays with the font that was left out and reads as written.
- Kurmanji subsets holding few letters, mostly ê î û, are no longer taken for a legacy Latin-mapped
  font when they also write ş or ğ, which no legacy code page holds (ş was dropped).
- Kurmanji text whose only accented letters are ç ê î û (a heading such as `Tîpên dengdêr`) is
  Latin when it reads as words without the accents, not a legacy font.
- Text a clip path cuts away is no longer read: a page drawing a heading twice, once clipped out of
  view, interleaved both copies.
- Font names hint the Ali families only when "Ali" starts a word, so Thalia and Natalia are no
  longer read through the Ali-K table; a labelled phone number (`M: 0750 4826139`) reads as Latin.
- OCR keeps the Kurdish words of a mixed line and takes from the Latin reading only the stretches
  it reads clearly better, instead of replacing the whole line (an etymology lost its Kurdish
  gloss).

- A page under `--min-coverage` that OCR does not read no longer exports its raw text: legacy and
  unmatched fonts gave Latin mojibake (`Æwîñu! Ë wMOÇ`) in TXT, Markdown, DOCX and the rest. The
  resolved and text layers are left empty with a `text-withheld` warning; `--layer raw` and the
  JSON `raw` field keep the PDF's own text.
- A span whose glyph a Type0 subset's Identity map contradicts goes to a simple font of the same
  name that has no such map, rather than to the subset: brackets and letters of 008 (خـۆ, بەنـرخ)
  and 052's ئیمام came out of the wrong program.
- A font borrows a sibling's GSUB only when at least 3 outlines sit at the same glyph IDs in both,
  so two subsets of one family with different glyphs at a glyph ID no longer share forms.

## 0.2.0 (2026-12-09)

- Footnotes: smaller lines under a short separator rule low on the page, starting with a note
  number or an asterisk, are `footnote` blocks (JSON, HTML and EPUB `class="footnote"`, the web
  reader), one block per numbered note; page numbers under them stay furniture.
- Running heads and footers that differ from page to page by a misread or changed letter are
  found by similarity on the letters' shapes, not only by exact repetition; lines also found in
  the body or set larger than it (chapter titles) are not taken.

- Docker image `ghcr.io/kanilabs/kurdpdf` (amd64 and arm64): the web page by default, the whole
  CLI otherwise, Tesseract with the Arabic and Persian models, user data in the `/data` volume;
  `compose.yaml`; a Playground page in the documentation.
- `kurdpdf skill install` installs the ckb-pdf-to-text skill for Claude Code (`~/.claude/skills`)
  and for the agents that read the shared `~/.agents/skills` folder (Codex, Cursor, Gemini CLI,
  GitHub Copilot, OpenCode); `--agent claude|agents` picks one. The skill names every legacy
  family now read (Halabja, Mewlewi, Nali, Kerkuk, Mettin), driver and Quran page fonts, line
  languages and glyph review, and carries license, compatibility and links in its frontmatter.
- The repository carries both skills in `.agents/skills/` as well as `.claude/skills/`.
- Documentation: an About page (the story, the name, the logo and its colours), the brand guide,
  an AI agents page, and `llms.txt` at the site root.
- An in-browser playground on the documentation site (`/try/`): the page of `kurdpdf web` itself,
  its API answered by `kurdpdf.web`'s own handler running in Pyodide, so the PDF never leaves the
  computer (no OCR, no atlas or word list); `scripts/playground-bundle.py` builds it from
  `web/index.html` in the Docs workflow and fails when a page change breaks it.
- The documentation site sets left-to-right text in Manrope and Kurdish text in Sahel (loaded
  from jsDelivr for the Arabic-script ranges); the brand images were rendered again in Manrope.

## 0.1.0 (2026-12-01)

First release.

- Documentation site at https://kanilabs.github.io/kurdpdf/; CI on every push and pull request;
  releases published to PyPI from GitHub Actions with trusted publishing.
- Ali-K fonts written with an Arabic map that is right for most letters are read through the Ali-K
  table when the word list knows more of that reading (کۆکراوەی, نووسراوە, دڵخۆشن instead of
  کۆکساوەی, نووضساوە, دلَخۆشٔ); their brackets keep the map's direction.
- Mettin (Halabja-family) fonts are read, and tiny subsets of a legacy family that draw only ڕ ژ ۆ
  are read through its table (هاوڕێ باخەوان, ژیانی, ڕێگای); an Arabic word with a Kurdish suffix
  attached after a bracket keeps its letters and kashidas (أســاطیــر الأولین, not الئولین).
- Web page: opening a PDF shows the Convert to text dialog right away (cancel it to edit the pages
  first).
- Web reader: hovering over the page images shows zoom controls (zoom out and in, 100%, fit width,
  whole page; Ctrl + wheel and the `+` `-` `0` keys), and each page offers buttons to show it whole,
  copy its text or save it as an image. Zoomed pages load sharper images.
- Landscape sheets that hold two book pages side by side are read one page after the other
  (right page, then left) instead of joining both pages into each line. Running heads and page numbers
  padded with blank filler glyphs across the middle no longer hide the gap between the pages.
- Quran page fonts (King Fahd QCF2, one font per mushaf page) draw a whole word per glyph and map
  the words to Arabic ligature code points in sequence, so verses came out as `مم نج نح نخ`. They are
  now recognised by their glyph widths and read like opaque fonts: their lines go to OCR, and with
  `--ocr never` the junk is left out. The basmala font's ornate verse brackets read ﴿ ﴾.
- Web page: Close (and a click on the logo) closes every file and goes back to the start page, and
  Open now replaces the current pages instead of adding to them (Add pages still adds). Both ask
  first when there are unsaved page changes or a conversion result.
- Line languages: every line is identified (Kurdish, Persian, Arabic, English, ...) and short
  lines take the language of their own script on the page, so a short English line no longer counts
  as Kurdish and a Persian quote in a Kurdish book keeps its letters. `--language auto|ckb|fa|ar|off`
  (config `[orthography] language`, web Convert dialog) forces one language for every Arabic-script
  line or turns it off. JSON pages gain `line_languages` and blocks `lang`; HTML, EPUB, DOCX, ODT and
  RTF tag each paragraph with its language. Rule `swap-brackets` and the web Brackets setting turn
  « » ‹ › round too.
- Census: leader runs (`.....` in a table of contents) no longer count as Latin characters. One
  contents page made a Persian presentation-form font look like a Latin-mapped legacy font (C4), so
  every other page drawn in it lost its text (KURDISH.pdf pages 1 and 5 together).
- Web page: check the zimankit fixes one by one. A new layer choice underlines every word the
  orthography changes (`text/fixes.py`: resolved and text layers compared word by word). Apply or
  keep the original fix by fix, by click or keyboard; Fix all and Reset all; undo and redo
  every step. Exports and Copy text hold the applied fixes only (`POST /api/jobs/<id>/export`
  with `accepted`). A busy port now reports the bind error instead of an `AttributeError`.
- Web page: dropdowns are a styled list over the native select (descriptions, a check on the choice,
  keyboard and type-ahead, a bottom sheet on phones, inside dialogs too); button labels are trimmed to
  their cap height so they centre on their icons.
- Text layer: a word-final ء stays ء (ضیاء الدین read ضیائ; rule `final-hamza`). New rule
  `swap-brackets` (off by default) turns ( ) [ ] { } round in right-to-left lines, for books that set
  brackets the other way; the web reader has a Brackets setting (as written / swapped) for the view,
  Copy text and every export (`brackets=swap` on `/api/jobs/<id>/export`).
- Web reader: clicking a text block scrolls the page images to that block. It used to land about twice
  as far down, because the page's position was counted twice. Sync measures positions the same way.
- Fake-bold text: the overdrawn copies of a mark are dropped like those of letters. Marks with no
  advance were never dropped, so KURDISH.pdf's title read کرُُُُدی with four dammas.
  An unread zero-advance mark in four copies also sent its line to OCR, which lost the dots
  (ژ read ر, پ read ي) and read the ZWNJ as د.
- Text layer: Persian lines that read as Sorani only after the letter mapping (نوشته‌ي as ەی) stay
  Persian unless most of the page is Sorani; Persian lines take ی ک for Arabic ي ى ك and keep ه and
  ZWNJ (rule `persian-letters`).
- Brand and launch kit: logo files, README banner, social card, square post and a before/after
  image rendered by `scripts/brand-images.py` (the before line is real Ali-K encoding);
  `docs/brand.md` (colours, type, voice) and `docs/launch.md` (story, posts in English and
  Kurdish, steps); README rewritten.
- `kurdpdf pages`: show, extract, split, merge, rotate, delete and render pages to PNG/JPG;
  `extract` and `split` can convert what they write. `kurdpdf skill install` sets up the
  ckb-pdf-to-text skill for AI coding agents. Coloured help with examples for every command and
  subcommand, and `kurdpdf help <command> [<subcommand>]`; install notes for uv.
- Web page reader: page images beside the text with synced scrolling, a click marks a block's
  region on its page; Save as… offers every format; fonts and text size for right-to-left text
  (Sahel by default, Vazirmatn, Estedad, installed fonts or a loaded file) and left-to-right text
  (Manrope), kept in the browser; header and footer links to the source, docs and guides.
- DOCX, ODT and RTF name Sahel for Kurdish text by default and Manrope for Latin text; DOCX
  headings and titles no longer fall back to the template's Calibri/Cambria theme fonts.
- Font census: every font gets a class (C1–C6, latin, unused) from its map, its program and its
  glyph outlines. ToUnicode maps that disagree with the font's own joining forms are caught.
- Glyph atlas built locally from Unicode reference fonts (`kurdpdf atlas build`); glyphs are
  matched by HarfBuzz outline fingerprints.
- Per-glyph resolution: ToUnicode checked against the atlas, the atlas, document labels, the
  font's own cmap and GSUB, glyph names. Unresolved glyphs are reported, never guessed.
- Reading order from glyph positions: lines, spaces, ZWNJ, mixed right-to-left and left-to-right
  text; pages with `/Rotate`.
- Marks go to the letter their ink is drawn on, not the letter their advance box touches first
  (Ali-K v-marks drawn at the pen between two letters, marks with a full advance, the v of ڕ under
  the tail of ر). A mark on the edge between two letters goes to the one whose ink reaches up to it
  (the v of ڵ beside ل's stem in Ali-K: جاڵجاڵۆکە, بەڵێ).
  A legacy mark on a ligature goes to the letter of the ligature it is drawn over (Ali-K's لي with
  the v of ێ: لێ, not ڵي).
  A legacy mark drawn at the next letter's pen, past every letter it could change, goes to the
  letter beside it that takes it (Ali-K's v of ڕ under ە in بنەڕەتی, the v of ێ after a kashida
  run in یەکیـــک).
  A legacy mark typed twice at one place is read once (028's doubled v of ڕ), and kashidas that
  stretch a letter keep its mark in reach however long the run (021's مێــــک).
  A v typed on the wrong side of ر or ل composes with it: ر with the v above is kept as ڒ in the
  resolved text and read ڕ in the text layer; ل with the v below reads ڵ (بەڵام).
- Letters chosen with the word list: a rare glyph the first 40 sample pages barely show gets a
  second sample of pages that use its fonts (004's ڵ in نەقڵ, باتڵ, ئەصڵ).
- The local web page is a PDF page editor: a page navigator in grid or list view; select one,
  several or all pages; drag to reorder; rotate, duplicate, delete, extract, reverse; add pages
  from other PDFs or blank pages anywhere; undo and redo. Export as PDF, one PDF per page, or
  PNG/JPG at a chosen DPI, and convert any pages to text. New logo; installable app that works
  on phones; `kurdpdf web --keep-token`.
- Fonts whose map is broken only by U+FFFD and private-use codes: where no known outline reads a
  glyph, its other map values are used (033's UnikurdWeb, 046's Nastaliq heading).
  Marks that a font draws by raising their origin (KFGQPC KSA) join their letter's line instead of
  making a line of their own, and a mark glyph that the PDF's map names as a letter (KFGQPC's
  fatha written as ا, shadda with fatha as ه) reads as the mark the font itself draws with it.
- The text layer no longer drops a whole page when a word holds more than six inner ه, and a small
  v drawn as its own mark over ل ی و ر (read as ڵ ێ ۆ ڕ) is no longer written again after the letter; a v on the لا ligature reads ڵا (بڵاوکرێتەوە).
- A glyph the joining-form check cannot reach (a contextual alternate, such as Sakkal Majalla's م
  before ی) keeps its ToUnicode letter when the document itself writes its words with trusted
  glyphs, even when the word list lacks them (مۆرفیمی beside مۆرفیمە). A word ending in ة no longer
  counts as a legacy ە spelling with ەە, which let ة win over ە for a letter group.
- Legacy text drawn several times a fraction of a point apart (fake bold) keeps every mark on
  the letter of its own copy, so ێ ڕ ڵ ۆ no longer fall back to ی ر ل و there. Ali-K and Ali-A read
  their تر ligature (it was read as نز), and Ali-A its تم ligature.
- Legacy text drawn twice at exactly the same place gives each copy's marks to its own letters, so
  the second v no longer goes unread beside an ێ the first copy already made.
- Glyphs of a U+FFFD font that no reference font draws (Kurdish letters added from another design
  beside Arabic letters the atlas reads) are chosen with the word list, one glyph at a time. Fonts
  with fewer than 10 glyphs in the atlas (symbol fonts) are left out.
- In those fonts, an unread v drawn as its own glyph over و ل ی or under ر is folded into the
  letter (ۆ ڵ ێ ڕ). A glyph that also sits on a letter taking no v on the same page is a vowel sign
  and stays unread.
- A line drawn twice in place, once in a font subset without outlines, is read once: copies with
  the same text, size and advance at the same position are dropped like fake-bold overdraws.
- Shape-back verification score per line and page; `--strict`.
- Legacy fonts Ali-K, Ali-A and Zanest through shipped tables, identified by outline, with
  separate marks joined to their letters.
- Sorani word list import (`kurdpdf lexicon import`) to settle look-alike letters, and to choose
  one letter per joining group, for the whole document, when a ToUnicode map numbers letters in
  glyph order (as Word writes some Arabic fonts). The font's own cmap and names win over the
  word list, and the alef forms (ا أ إ آ ٱ) count as one letter in the map check.
- Ali-K and Ali-A fonts written with an Arabic ToUnicode map in the wrong order are found by
  comparing the map with the family table, and read through the table.
- Latin fonts written with a symbol cmap (Calibri, Cambria in Word PDFs) are read as Latin when
  their text reads as words or figures, instead of being taken for a legacy Kurdish font.
- Fonts that draw dotted letters as a dotless body and separate dot glyphs (Mirza, as Canva on
  iOS writes it) are read whole: each dot joins the letter its ink sits on, and bodies mapped to
  U+FFFD become ب/ت/ن/ی/پ or ف/ق/ڤ from the dots they carry across the document. When several
  subsets of one font share a page, each span goes to the subset that has its outlines.
- Legacy-encoded Unicode text (plain ه for ە inside words, as typed before the Kurdish keyboard)
  is fixed in the text layer: the word list picks which inner ه are ە (rule `legacy-heh-medial`).
  A page with a few ە among many word-final ه still counts as legacy encoded, and so does a page
  where more words are known with ە than as written.
- Glyphs mapped to private-use characters (UniSIRWAN subsets map ڵ, ێ, ڕ and ڵا to U+E000...)
  get their letter from the word list, one choice per value across a family's weights. ە
  spellings only help choose between letters; a single mapped value (a الله ligature mapped to
  يه) needs its own words, and ties go to the reading known as written.
- A font that draws only quotation marks « » and other punctuation is no longer taken for a
  legacy font: « » count as punctuation, not as Latin-1 letters.
- Fonts that a producer re-encoded when making the PDF (coordinates moved by a unit or two) are
  read through the atlas: glyphs without an exact match are compared with the outlines of the
  reference font that holds most of the font's exact matches (`glyphs/near.py`). A ligature mapped
  to لى keeps its alef maksura when the atlas knows the glyph only as لي or لی.
- The local web page reads an oversized upload before answering 413, so the browser shows the
  size message instead of a dropped connection.
- The Halabja-family encoding is read through a shipped legacy table: HalabjaRegular,
  MewlewiRegular, KerkukRegular, DiyarbekirRegular, NesrinRegular and NaliRegular share one byte
  encoding with ligatures (نج, لم, ڵا ...) at their own codes. The extra "+1"/"+2" subsets, whose
  codes the producer reassigned, are matched by outline. The narrow blank these fonts set after
  letters that do not join left is no longer read as a word space.
- Text of a regular font no longer goes to its bold sibling when the bold program carries the
  family name: the font whose BaseFont the span names comes first. A ToUnicode map that gives
  some forms of a letter their presentation code points is no longer taken for a broken map.
- Ali-K, Ali-A and Zanest fonts are also read by glyph ID when a font keeps its family's glyph
  order: Word renumbers subset codes and gives its justification kashida and ligatures codes
  such as "!", but keeps the glyph IDs. An order is used only when at least 10 glyph IDs, and
  three quarters of those compared, agree with it. The الله, لمح and لمج ligatures, quotes, ×, ÷
  and the ornate parentheses are now in the Ali tables.
- An Ali-K or Ali-A design that no reference font holds (an Ali-K naskh named after Traditional
  Arabic) is identified by its glyph order: a table is a candidate when the font follows one of
  its orders and the table reads nearly all its glyphs, and between Ali-K and Ali-A, which share
  their slots, the reading zimankit identifies as Sorani wins.
- Dot leaders (…) and figures in a symbol-cmap Latin font (Calibri in a Word table of contents)
  are read as Latin, not taken for a legacy font.
- Empty glyphs (no ink) in fonts with a broken map are blanks, whatever letter the map gives
  them (Traditional Arabic,Bold maps its space glyph to ي), and a .notdef written for a space the
  font lacks is a blank too.
- Latin text in symbol-cmap fonts is no longer taken for a legacy font when names repeat without
  spaces (only lower-to-upper case changes inside a word count against Latin) or when a footer
  holds only a web address or email and page numbers.
- The الله and لله ligatures are read: the atlas records them from reference fonts that draw
  either word as one glyph, and an embedded font that keeps them under discretionary ligatures
  (Rabar) names its own glyph.
- Shadda with a vowel drawn as one glyph (ّ with َ ُ ِ or tanween) is read: the atlas records these
  mark ligatures from reference fonts, and an embedded font with a cmap names its own. A subset
  that lost its cmap entry and GSUB for such a glyph is read from its contours: the shadda and
  vowel outlines other subsets of the document still map, a vowel told apart from one with the
  same outline by being above or below the shadda.
- Ali-A and Ali-K vowel marks are in the tables: Ali-A's fatha, damma, kasra, sukun, tanween,
  shadda and shadda pairs at 0xE4–0xF3 (spacing glyphs typed after the letter), and the ones
  Ali-K shares at the same codes. The second run of the same marks at 0xF2–0xFE is read too, by the
  key typed, even where a design draws another shadda pair there (وَالَّذِينَ, تَخُطُّــهُ).
- A font whose own cmap and GSUB still draw two letters as one glyph (لأ, لإ, لآ, تر, لم) has that
  glyph read as both letters, even when its ToUnicode map is wrong.
- Reference fonts made to display Kurdish typed on an Arabic keyboard (Ali Web, Rabar_068: گ drawn
  at ط's code point, ژ at ذ's) are found by their dot contours when the atlas is built. Their
  stand-in code points are recorded as the Kurdish letters they draw, and their Sorani code points,
  which draw other letters, are left out. Traditional Arabic,Bold's ط no longer reads گ.
- Ali-A fonts read the لي بي تي ني نح في لى ligatures and the brackets, which the Ali-A table left
  empty although every Ali-A design draws them as Ali-K does.
- An Ali-K v typed twice, the second drawn just beside the first at the next letter, no longer
  stays as an unread glyph (دەبەستێت, کوڕ, بۆ).
- The ﷺ sign and the writing hand of the Ali- Arabesque font are read, and the text layer keeps
  ﷺ, ﷲ and the other Arabic word-ligature signs as written instead of spelling them out.
- A letter no reference font holds is read when the font draws it as another letter it reads plus
  dots, at the same place and with the same advance: ظ from ط and one dot above (005's Traditional
  Arabic,Bold: عظيم, غليظ), likewise ض غ ز ذ خ ج ش. The base may also be a letter the font's
  checked map or the word list reads, the v of ڕ and ڵ counts, and a glyph that repeats a read
  glyph's outline takes its letter (rezman: پێڕەو, گێڕانەوە, مذکر, پێش).
- Kurdish typed on an Arabic keyboard (ة ض ط ذ ث ؤ for ە چ گ ژ پ ۆ, يَ رِ لَ for ێ ڕ ڵ) is read in the
  text layer (rule `legacy-arabic-letters`) on pages that show it, word by word with the word list;
  quoted Arabic keeps its letters, and Arabic article words (الله, القرآن) no longer get a hamza.
  Two-letter words and marks alone do not make a page count as typed that way (Arabic chains of
  narrators).
  A word that already holds a letter only Sorani writes (ە ێ ۆ ڕ ڵ ڤ) reads its stand-ins on any
  page (پاریَزراوە for پارێزراوە in a footer).
- With a word list, Arabic words in Kurdish lines that begin with an alef and that the list does
  not know (ابن, احمد) keep it instead of reading as ئابن, ئاحمد (rule `arabic-initial`). On a page
  that writes ئ itself, words written with أ إ آ are Arabic (أبو, إبن). Words with a letter only
  Kurdish writes still get the hamza.
- A suffix joined to its word by a closing bracket or quote ((ڕوانگە)ەوە, «کورد»ەکان), or cited
  after a hyphen or slash (/-ەکە/), no longer gets a hamza (rule `attached-suffix`; was ئەوە, ئەکە).
  A suffix after a kashida that follows no letter ((٨)ـەمین, ـێ) takes none either.
- Vowel marks and kashida stay on their letter when the text layer changes the next letter:
  رَحْمَةُ reads ڕَحْمَەُ (was ڕَحْمەَُ) and legacy ئــهو reads ئــەو (was ئەــو).
- A punctuation glyph whose outline the atlas knows as several characters takes the one the
  font's map names, even when the map is not trusted for letters (002's periods read as ').
- Bullets, boxes and check marks drawn from symbol fonts (Symbol, Wingdings) are read by outline
  (• ❑ ❖ ✓ …) instead of becoming a letter the word list picks (bullets read as ە) or staying
  unresolved.
- Drawn frames that hold whole lines (text boxes, the halves of a sheet printed with several book
  pages) are read as regions of their own: a sidebar follows the text beside it, and book pages on
  one sheet no longer interleave. Two wide columns whose lines start at one edge are read as two
  book pages even when their margins leave a wide gap.
- Text painted over with an opaque box is left out like invisible text, after checking the page
  render: a running head drawn twice with a white box over one copy no longer reads as two
  interleaved copies.
- Lists also start with symbol-font bullets (❑ ❖ ➢ ◆ …), numbers followed by a slash (١/ 2/) and
  items lettered in abjad order (أ- ب- ت- ج-); dates such as ١٦/ ٤ / ٢٠١٢ do not.
- Orthography layer with zimankit, per line by language, with named rules.
- Page structure: paragraphs, headings, lists, furniture; two-page scans and justified prose
  columns on shared baselines read right column first; verse halves stay whole.
- Ruled tables as table blocks with cells: Markdown pipe tables, DOCX tables, tab-separated TXT
  rows, `cells` in JSON; `--no-tables` turns this off.
- Export to TXT, Markdown, DOCX (right-to-left, complex-script font, Kurdish language tag) and
  JSON with a shipped JSON Schema.
- Also ODT for LibreOffice, RTF for Word and WordPad (save as .doc from Word), HTML, LaTeX for
  LuaLaTeX or XeLaTeX (polyglossia, Sorani), and EPUB 3. Every format keeps right-to-left
  paragraphs, the Kurdish language tag, headings, lists, tables and page breaks. `--font` names the
  Kurdish font (Sahel by default in HTML, LaTeX and EPUB); Latin text takes Manrope.
- OCR with Tesseract for scanned pages, low-coverage pages and lines with many unresolved glyphs
  (method `mixed`); measured accuracy in `docs/ocr.md`.
- Batch conversion of files, folders and globs, with a progress bar; a failed file does not stop
  the batch.
- Local web page (`kurdpdf web`): upload a PDF, see page methods, coverage, fonts and warnings,
  preview the text and download every format. Listens on 127.0.0.1 with a per-run access token.
- Legacy fonts that a Windows printer driver downloaded into the PDF (`MSTT31…`, no ToUnicode
  map, outlines converted) are read through the Ali-K, Ali-A or Zanest table when their glyph names
  give the original glyph IDs and the text decoded by the family's glyph order holds known Sorani
  words; before, the whole book went to OCR. Ali-K's second v below (0xEA) composes ڕ.
  Driver fonts with too few words of their own (running heads, names) take the glyph order another
  driver font of the document confirmed, and Latin driver fonts (page numbers, years, web
  addresses) are read by the standard Macintosh glyph order.
- Shape-back verification no longer warns about text that is right: a line is shaped only in a
  reference font that holds most of its drawn outlines and every letter of its text, and contextual
  alternates the atlas reads as the drawn letter count as matches. Lines in legacy fonts, and lines
  with glyphs that have no outline, are not scored.
- The `ambiguous` warning counts only words where the choice changes the reading: glyphs shared by
  ک and ك, ی and ي, or the two sets of Arabic digits keep the Sorani default silently.
- A letter the word list chose for a glyph is no longer overruled by a document label that only a
  few of that outline's occurrences carry: a book drawing ە under a private code point about 2000
  times, and the same outline mapped to ه 12 times, read ئهگهر and ههموو on longer runs.
- Arabic quoted in Kurdish text keeps its letters in the text layer: a word with the Arabic article
  or a hamza seat inside it and no Kurdish-only letter (السنة, والجماعة, الإسلامیة, فإذا)
  keeps ة, أ and إ (ك and ي still take the Sorani shapes) and is no longer read as السنە, الئسلامیە, فئیذا (rule `arabic-words`). Short Arabic lines that take
  the page language, such as a running head, are covered too.
- On legacy-encoded pages, words stretched with kashida get ە too: بــه, یــه and دهکـهن read
  بــە, یــە and دەکـەن (they kept their ه before).
- Glyph review (`kurdpdf review scan|serve|check`): every unread glyph and every word-list guess is
  recorded with its outline, font, file, page, line context, a page render and suggestions; a local
  dashboard gives each outline its characters or code points (resolved, unsure, ignore), kept in an
  append-only log and `labels.json` under `temp/review/`. `--review-labels` reads those outlines
  with source `review`; `review check` tells whether the engine alone agrees with each decision.
  A batch scan with `--pages` beyond a short file's length scans the pages that file has.
- Review dashboard on phones: the list and one glyph take turns on narrow screens (back button,
  swipe for next and previous, sticky save bar, touch-sized controls, tables scroll inside their
  box). `review serve --keep-token` keeps one bookmarkable address, `--allow-host` accepts a VPN
  host name, `--idle-minutes` stops an unused server, and systemd socket activation is supported.
  `scripts/kurdpdf-review` (install, start, stop, status, url, enable, logs, new-token, uninstall)
  runs it as a systemd user service that starts on the first request and stops when idle
  (`contrib/systemd/`).
- The review dashboard is an installable web app: manifest, icons (rendered on request, no image
  files) and a service worker that shows the last queue and the glyphs already opened when the
  laptop cannot be reached (read-only, with a banner; decisions are never cached or replayed).
  `review serve --tls-cert/--tls-key` serves HTTPS, which phones need to install it;
  `scripts/kurdpdf-review install --https` makes a local CA and certificate, `ca` explains how to
  trust it on Android and iPhone, `cert` renews the certificate. A wrong token now gets a page
  that says so.
- Review dashboard decision area: the save, unsure, not-text and skip buttons sit right under the
  reading fields and nothing above them changes height while typing, so they no longer move; save
  is disabled until there is a reading; on phones the buttons stay fixed at the bottom of the
  screen. Suggestions are a grid of cards with their number key.
- Review dashboard settings: theme (system, light, dark) and the font of the Kurdish text, Sahel by
  default, Estedad or Vazirmatn, served from the laptop's installed copies so phones show them too;
  fonts added by a path on the laptop, or by dropping or choosing a file on the page, are copied into
  `temp/review/fonts/` (font files only, at most 20 MB). Choices are kept per device.
