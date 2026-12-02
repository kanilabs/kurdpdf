# About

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
Kurdish text: [zimankit](https://github.com/kanilabs/zimankit) supplies the Sorani spelling rules
and word list that KurdPDF uses.

![Copied from the PDF: Latin gibberish. Read by KurdPDF: دەقی کوردی دروست](assets/before-after.png)

## The name

**KurdPDF**: Kurdish text, out of PDF. One word, capital K and PDF; the command is `kurdpdf`. In
Kurdish text it is written in Latin letters, not transliterated.

## The logo

![The KurdPDF logo](assets/logo.svg){ width="160" align="right" }

A dark green page, open at the top, with a yellow spike rising out of it: text lifted out of a
PDF, whole. The spike is a stem with three chevrons on each side, in the line style of the Deq
icons (*deq*, دەق, is Kurdish for *text*), and it grows out of the page the way the text comes
out of the file.

The green and the sun yellow are the two colours of the mark and of everything around it: the
documentation, the web page and its app icon. The mark is drawn in code
(`src/kurdpdf/web/pwa.py`), so the web page, the app icons and the image files never drift
apart.

| Colour | Hex | |
|---|---|---|
| Green | `#1D4A2E` | the page outline, headings, dark backgrounds |
| Sun yellow | `#FEBD11` | the spike and one accent per layout |
| Paper | `#F8F8F8` | light backgrounds |
| Ink | `#1E1E1E` | body text |

Kurdish text is set in **Sahel** and Latin text in **Manrope**, on this site, in the images and
in every exported file.

## How it sounds

Plain and exact: say what happens to the reader's file ("copies as Latin gibberish", "reads the
glyph outlines"), honest about limits, and private by default, since the tool runs on the
reader's computer and sends nothing anywhere.

The full brand guide (logo files and their uses, clear space, type, taglines) is in
[Brand](brand.md).
