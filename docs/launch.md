# Launch kit

Everything needed to introduce KurdPDF: the story, ready-to-post texts, the images and the
order of steps. Colours, fonts and voice are in [brand.md](brand.md).

## The story

Thousands of Kurdish books, theses, newspapers and school books exist only as PDFs. Open one and
copy a paragraph, and you often get `†òÔð ØíŠ†ñ` instead of `دەقی کوردی`: the book was set
in a legacy font such as Ali-K that stores Kurdish letters under Latin codes. Other PDFs give
reversed letters, empty boxes, or nothing at all because the pages are scans.

So the text cannot be searched, quoted, read aloud by a screen reader, corrected or used to
build Kurdish language tools. People retype whole books by hand.

KurdPDF reads what the PDF draws, not what it claims. It looks at every font, identifies each
glyph by its outline, and picks the recovery that fits: a table for legacy fonts, a reference
atlas for broken maps, a Sorani word list for look-alike letters, OCR for scans. It checks its
own work by shaping the text again and comparing it with the page. The result is real Unicode
Kurdish, in the format you need, made on your own computer.

It is free software (GPL-3.0-or-later), built in the open, and part of a small set of tools for
Kurdish text: [zimankit](https://github.com/0xdolan/zimankit) supplies the Sorani spelling rules
and word list that KurdPDF uses.

## What to say it does

- Converts Kurdish PDFs to TXT, Markdown, Word (DOCX), LibreOffice (ODT), RTF, HTML, LaTeX, EPUB
  and JSON, right to left, with Sahel for Kurdish and Manrope for Latin text.
- Reads legacy fonts (Ali-K, Ali-A, Zanest, Halabja, Mewlewi, Nali and more), broken maps,
  presentation forms and scans.
- Keeps paragraphs, headings, lists and tables; leaves out page numbers and running heads.
- Cuts, merges, turns and renders pages (`kurdpdf pages`), with or without converting.
- A local web page: page editor, reader with page images and synced scrolling, every format.
- Runs offline. Nothing leaves your computer.

## Posts

Attach `assets/social-card.png` to link posts and `assets/square-post.png` or
`assets/before-after.png` to image posts. Replace the link with the PyPI page once published.

**X / Bluesky / Mastodon (English)**

> Copy text from a Kurdish PDF and get †òÔð ØíŠ†ñ instead of دەقی کوردی?
> KurdPDF reads the glyphs themselves and gives back real Unicode Sorani: TXT, Word, LibreOffice,
> Markdown, EPUB, LaTeX and more. Free, open source, works offline.
> https://github.com/kanilabs/kurdpdf

**X / Telegram / Facebook (Kurdish)**

> کاتێک دەق لە PDFێکی کوردی کۆپی دەکەیت و لە جیاتی «دەقی کوردی» نووسینێکی تێکچووی لاتینی
> وەک †òÔð ØíŠ†ñ دەبینیت؟
> KurdPDF شێوەی پیتەکان خۆیان دەخوێنێتەوە و دەقی کوردیی یونیکۆدی دروست دەداتەوە: TXT، Word،
> LibreOffice، Markdown، EPUB و زیاتر. بەخۆڕایی، سەرچاوەکراوە و بێ ئینتەرنێت کار دەکات.
> https://github.com/kanilabs/kurdpdf

**LinkedIn (English)**

> A large part of the Kurdish written record lives in PDFs whose text cannot be copied: legacy
> fonts store Kurdish letters under Latin codes, other files carry broken character maps or are
> plain scans. That text is invisible to search, screen readers and language technology.
>
> I have been building KurdPDF, a free and open-source converter that identifies every glyph by
> its outline and recovers real Unicode Central Kurdish, with paragraphs, headings and tables
> kept, as Word, LibreOffice, Markdown, EPUB, LaTeX, HTML, plain text or JSON. It runs on your own
> computer, as a command-line tool or a local web page.
>
> If you work with Kurdish books, archives or corpora, try it and tell me which PDFs still fail.
> https://github.com/kanilabs/kurdpdf

**Show HN / Reddit (r/kurdistan, r/linguistics, r/Python)**

> Title: KurdPDF – recover Kurdish text from PDFs by reading glyph outlines
>
> Many Kurdish PDFs copy as Latin gibberish because they were set in legacy fonts that put
> Kurdish letters on Latin codes, or they carry wrong ToUnicode maps. KurdPDF classifies each
> font, fingerprints glyph outlines with HarfBuzz, and recovers the text through legacy tables,
> a reference-font atlas, a Sorani word list for look-alike letters, or Tesseract for scans. It
> verifies the result by shaping it again and comparing glyphs. Python, GPL-3.0, offline.

## Images

| Where | File | Size |
|---|---|---|
| GitHub social preview (Settings → General → Social preview) | `assets/social-card.png` | 1280 × 640 |
| README header | `assets/banner.png` | 1600 × 400 |
| Link cards (X, Facebook, LinkedIn, Telegram) | `assets/social-card.png` | 1280 × 640 |
| Instagram / Facebook feed | `assets/square-post.png` | 1080 × 1080 |
| Explainer posts, slides | `assets/before-after.png` | 1200 × 675 |
| Profile picture | `assets/logo.svg` (export at 400 × 400) | |

Still to make by hand when needed: a 30-second screen recording of `kurdpdf web` (drop a PDF,
turn on Pages and Sync, Save as DOCX) and a terminal recording of `kurdpdf inspect` and a
conversion (asciinema or a GIF at 1280 px wide). Use a PDF you may share; never a copyrighted
book.

## Steps

1. Install Sahel and Manrope, run `uv run python scripts/brand-images.py`, look at every PNG.
2. Have a native Sorani reader check the Kurdish post, the tagline and the images.
3. GitHub: description *Correct Central Kurdish (Sorani) text from PDFs: TXT, DOCX, ODT, Markdown,
   EPUB, LaTeX, JSON*; topics `kurdish`, `sorani`, `ckb`, `pdf`, `pdf-to-text`, `ocr`, `harfbuzz`,
   `unicode`, `rtl`, `python`; website; social preview image.
4. Release: follow [development.md](development.md) (version, changelog, `uv build`, check the
   wheel, tag, publish to PyPI). Then check `uv tool install kurdpdf` on a clean machine.
5. Write the GitHub release notes from the changelog, with `before-after.png`.
6. Post in this order, a few hours apart: Kurdish post (Telegram, Facebook, X), English post
   (X, Bluesky, Mastodon), LinkedIn, then Show HN or Reddit on a weekday morning (US time).
7. Tell the people who need it most: Kurdish libraries and archives, university departments,
   Kurdish Wikipedia editors, corpus and NLP researchers, publishers.
8. Answer every reply for the first two days; turn reports of failing PDFs into issues (ask
   for `kurdpdf inspect --json` output, not the book).
