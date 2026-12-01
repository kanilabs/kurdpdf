# Brand

How KurdPDF looks and sounds. The images in [assets/](assets/) are made by
`uv run python scripts/brand-images.py`; change the script, not the PNGs.

## Name

**KurdPDF**, one word, capital K and PDF. The command is `kurdpdf`. In Kurdish text write
KurdPDF in Latin letters; do not transliterate it.

## Logo

A green page, open at the top, with the yellow Deq spike rising out of it: a document whose
Kurdish text comes out whole. The mark is drawn in code (`src/kurdpdf/web/pwa.py`), so the web
page, the app icons and these files never drift apart.

| File | Use |
|---|---|
| [assets/logo.svg](assets/logo.svg) | round badge: README, profile pictures, slides |
| [assets/logo-square.svg](assets/logo-square.svg) | full-bleed square: app icons, favicons with a mask |
| [assets/banner.png](assets/banner.png) | README header (1600 × 400) |
| [assets/social-card.png](assets/social-card.png) | GitHub social preview, link cards on X, Facebook, LinkedIn, Telegram (1280 × 640) |
| [assets/square-post.png](assets/square-post.png) | Instagram and Facebook posts (1080 × 1080) |
| [assets/before-after.png](assets/before-after.png) | posts and slides that explain the problem (1200 × 675) |

Keep clear space of a quarter of the badge's width around it. Do not recolour, stretch, rotate or
outline the mark, and do not put it on a busy photo; on dark backgrounds use the badge, whose
light disc carries it.

## Colours

| Name | Hex | Use |
|---|---|---|
| Green | `#1D4A2E` | the page outline, headings, dark backgrounds |
| Sun yellow | `#FEBD11` | the spike and one accent per layout (the "PDF" of the wordmark) |
| Paper | `#F8F8F8` | light backgrounds, the badge disc |
| Ink | `#1E1E1E` | body text, the badge ring |

Yellow text needs the green background; on paper it fails contrast. Red (`#B3261E`) appears only
for the broken "before" text.

## Type

- **Sahel** for Kurdish and other right-to-left text (also the default of every export and the
  web page). Vazirmatn and Estedad are the alternatives.
- **Manrope** for Latin text: the wordmark, English copy, code-free UI text. Bold for the
  wordmark, regular elsewhere.
- Code, commands and paths in a monospace face.

Both fonts are free (SIL Open Font License). Install them before running the image script, or
pass the files with `--kurdish-font` and `--latin-font`; without Manrope the script falls back to
the system sans and says so.

## Voice

- Plain and exact. Say what happens to the reader's file: "copies as Latin gibberish", "reads the
  glyph outlines". No hype words (revolutionary, magic, AI-powered).
- Show, then tell: the before/after line does more than a paragraph.
- Honest about limits: OCR makes about 7 errors in 100 characters on prose; say so.
- Kurdish copy in standard Sorani spelling (ە, ێ, ۆ, ڕ, ڵ), checked by a native reader before it
  goes out.
- Private by default: the tool runs on the reader's computer and sends nothing anywhere. Say it.

## Taglines

- English: *Correct Central Kurdish text from any PDF.*
- Kurdish: *دەقی کوردی بە دروستی لە PDF دەربهێنە.*
- Short: *Kurdish PDFs, read right.*
