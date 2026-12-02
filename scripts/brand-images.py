#!/usr/bin/env python3
"""Render KurdPDF's introduction images into docs/assets/ (a maintainer tool, not shipped).

    uv run python scripts/brand-images.py                # all images
    uv run python scripts/brand-images.py --latin-font ~/fonts/Manrope-Bold.ttf

Kurdish text is set in Sahel and Latin text in Manrope (found with fc-match; pass the files
when they are not installed, or the script falls back to whatever fc-match gives and says so).
Text is shaped by PyMuPDF's HTML engine (HarfBuzz), so the Kurdish lines join and run right to
left. The "before" line is real: the phrase is encoded through the shipped Ali-K table, the way
a legacy PDF stores it, and shown as a PDF viewer copies it (cp1252).
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import tempfile
from pathlib import Path

import pymupdf

from kurdpdf.glyphs.legacy import byte_slot, load_tables
from kurdpdf.web.pwa import GREEN, INK, PAPER, SUN_YELLOW, logo_svg, maskable_svg

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "assets"
PHRASE = "دەقی کوردی دروست"
TAGLINE_KU = "دەقی کوردی بە دروستی لە PDF دەربهێنە"
TAGLINE_EN = "Correct Central Kurdish text from any PDF"
NON_LEFT = set("اأإآدذرزژوۆەڕ")
FORMS = {(0, 0): "isol", (1, 0): "fina", (0, 1): "init", (1, 1): "medi"}


def ali_k(text: str) -> str:
    """``text`` as an Ali-K PDF stores it, decoded the way a viewer copies it."""
    table = load_tables()["ali-k"]
    slots: dict[tuple[str, str], int] = {}
    for slot, (chars, form) in sorted(table.slots.items()):
        slots.setdefault((chars, form), slot)
        slots.setdefault((chars, "*"), slot)
    out = bytearray()
    for word in text.split(" "):
        for i, ch in enumerate(word):
            joins_before = i > 0 and word[i - 1] not in NON_LEFT
            joins_after = i < len(word) - 1 and ch not in NON_LEFT
            form = FORMS[(joins_before, joins_after)]
            slot = slots.get((ch, form), slots.get((ch, ""), slots.get((ch, "*"))))
            if slot is None:
                raise SystemExit(f"Ali-K has no slot for {ch!r}")
            byte = slot + 0x20 if slot + 0x20 < 0x7F else slot + 0x21
            assert byte_slot(byte) == slot
            out.append(byte)
        out.append(0x20)
    return bytes(out[:-1]).decode("cp1252")


def font_file(pattern: str, given: str | None, want: str, option: str) -> Path:
    if given:
        return Path(given).expanduser()
    found = subprocess.run(["fc-match", "-f", "%{file}", pattern], capture_output=True, text=True).stdout
    path = Path(found)
    if want.lower() not in path.name.lower():
        print(f"note: {want} is not installed; using {path.name} (pass {option})")
    return path


class Fonts:
    """The four faces copied into one folder for PyMuPDF's HTML archive."""

    def __init__(self, args):
        self.dir = Path(tempfile.mkdtemp(prefix="kurdpdf-brand-"))
        files = {
            "ku.ttf": font_file("Sahel", args.kurdish_font, "Sahel", "--kurdish-font"),
            "ku-bold.ttf": font_file("Sahel:bold", args.kurdish_bold, "Sahel", "--kurdish-bold"),
            "la.ttf": font_file("Manrope", args.latin_font, "Manrope", "--latin-font"),
            "la-bold.ttf": font_file("Manrope:bold", args.latin_bold or args.latin_font, "Manrope", "--latin-bold"),
        }
        for name, path in files.items():
            shutil.copy(path, self.dir / name)
        self.archive = pymupdf.Archive(str(self.dir))
        self.css = (
            "@font-face{font-family:ku;src:url(ku.ttf)}"
            "@font-face{font-family:ku;font-weight:bold;src:url(ku-bold.ttf)}"
            "@font-face{font-family:la;src:url(la.ttf)}"
            "@font-face{font-family:la;font-weight:bold;src:url(la-bold.ttf)}"
            "*{margin:0;padding:0}"
            ".ku{font-family:ku;direction:rtl;text-align:right}"
            ".la{font-family:la}"
        )

    def close(self):
        shutil.rmtree(self.dir, ignore_errors=True)


def svg_page(svg: str) -> pymupdf.Document:
    with pymupdf.open(stream=svg.encode(), filetype="svg") as doc:
        return pymupdf.open("pdf", doc.convert_to_pdf())


def rgb(hex_colour: str) -> tuple[float, float, float]:
    h = hex_colour.lstrip("#")
    return tuple(int(h[i : i + 2], 16) / 255 for i in (0, 2, 4))


class Canvas:
    def __init__(self, fonts: Fonts, width: int, height: int, background: str):
        self.fonts = fonts
        self.doc = pymupdf.open()
        self.page = self.doc.new_page(width=width, height=height)
        self.page.draw_rect(self.page.rect, color=None, fill=rgb(background))

    def text(self, rect, html: str, css: str = "") -> None:
        spare, _ = self.page.insert_htmlbox(
            pymupdf.Rect(rect), html, css=self.fonts.css + css, archive=self.fonts.archive
        )
        if spare < 0:
            raise SystemExit(f"text does not fit in {rect}: {html[:60]}")

    def box(self, rect, fill: str, radius: float = 0.04, stroke: str | None = None) -> None:
        self.page.draw_rect(
            pymupdf.Rect(rect),
            color=rgb(stroke) if stroke else None,
            fill=rgb(fill),
            radius=radius,
            width=2 if stroke else 0,
        )

    def logo(self, rect, svg: str | None = None) -> None:
        with svg_page(svg or logo_svg()) as src:
            self.page.show_pdf_page(pymupdf.Rect(rect), src, 0)

    def save(self, name: str) -> None:
        OUT.mkdir(parents=True, exist_ok=True)
        self.page.get_pixmap(alpha=False).save(OUT / name)
        self.doc.close()
        print(f"wrote docs/assets/{name}")


def before_after(c: Canvas, x: float, y: float, w: float, h: float, size: int) -> None:
    """The copied gibberish and the recovered text, side by side or stacked."""
    gap = size * 0.6
    half = (w - gap) / 2
    for i, (label, body, cls, colour) in enumerate(
        (
            ("Copied from the PDF", ali_k(PHRASE), "la", "#B3261E"),
            ("Read by KurdPDF", PHRASE, "ku", GREEN),
        )
    ):
        bx = x + i * (half + gap)
        c.box((bx, y, bx + half, y + h), PAPER, stroke="#D9D9D9")
        c.text(
            (bx + size * 0.6, y + size * 0.4, bx + half - size * 0.6, y + size * 1.4),
            f'<p class="la" style="font-size:{size * 0.5:.0f}px;color:#6B6B6B">{label}</p>',
        )
        c.text(
            (bx + size * 0.6, y + size * 1.4, bx + half - size * 0.6, y + h - size * 0.3),
            f'<p class="{cls}" style="font-size:{size:.0f}px;color:{colour};text-align:center">{body}</p>',
        )


def social_card(fonts: Fonts) -> None:
    c = Canvas(fonts, 1280, 640, GREEN)
    c.logo((80, 70, 240, 230))
    c.text(
        (270, 95, 1200, 185),
        f'<p class="la" style="font-size:72px;font-weight:bold;color:{PAPER}">Kurd<span '
        f'style="color:{SUN_YELLOW}">PDF</span></p>',
    )
    c.text((270, 180, 1200, 230), f'<p class="la" style="font-size:30px;color:{PAPER}">{TAGLINE_EN}</p>')
    c.text((80, 250, 1200, 320), f'<p class="ku" style="font-size:40px;color:{SUN_YELLOW}">{TAGLINE_KU}</p>')
    before_after(c, 80, 350, 1120, 180, 46)
    c.text(
        (80, 560, 1200, 600),
        f'<p class="la" style="font-size:22px;color:{PAPER}">TXT · Markdown · DOCX · ODT · RTF · HTML · '
        "LaTeX · EPUB · JSON &nbsp;—&nbsp; github.com/kanilabs/kurdpdf</p>",
    )
    c.save("social-card.png")


def banner(fonts: Fonts) -> None:
    c = Canvas(fonts, 1600, 400, PAPER)
    c.logo((70, 60, 350, 340))
    c.text(
        (390, 85, 1530, 185),
        f'<p class="la" style="font-size:84px;font-weight:bold;color:{GREEN}">Kurd<span '
        f'style="color:{SUN_YELLOW}">PDF</span></p>',
    )
    c.text((390, 190, 1530, 240), f'<p class="la" style="font-size:34px;color:{INK}">{TAGLINE_EN}</p>')
    c.text((390, 250, 1530, 320), f'<p class="ku" style="font-size:42px;color:{GREEN}">{TAGLINE_KU}</p>')
    c.save("banner.png")


def square(fonts: Fonts) -> None:
    c = Canvas(fonts, 1080, 1080, GREEN)
    c.logo((390, 80, 690, 380))
    c.text(
        (60, 400, 1020, 500),
        f'<p class="la" style="font-size:86px;font-weight:bold;color:{PAPER};text-align:center">Kurd'
        f'<span style="color:{SUN_YELLOW}">PDF</span></p>',
    )
    c.text(
        (60, 510, 1020, 580),
        f'<p class="ku" style="font-size:44px;color:{SUN_YELLOW};text-align:center">{TAGLINE_KU}</p>',
    )
    before_after(c, 60, 640, 960, 220, 54)
    c.text(
        (60, 920, 1020, 1000),
        f'<p class="la" style="font-size:30px;color:{PAPER};text-align:center">Free and open source · '
        "works offline<br>github.com/kanilabs/kurdpdf</p>",
    )
    c.save("square-post.png")


def comparison(fonts: Fonts) -> None:
    c = Canvas(fonts, 1200, 675, PAPER)
    c.text(
        (60, 50, 1140, 120),
        f'<p class="la" style="font-size:44px;font-weight:bold;color:{GREEN}">Why copied Kurdish text breaks</p>',
    )
    c.text(
        (60, 125, 1140, 230),
        f'<p class="la" style="font-size:26px;color:{INK}">Legacy fonts such as Ali-K store Kurdish letters '
        "under Latin codes. A PDF viewer copies the codes; KurdPDF reads the glyph outlines.</p>",
    )
    before_after(c, 60, 270, 1080, 260, 64)
    c.logo((60, 570, 140, 650))
    c.text(
        (160, 590, 1140, 640),
        f'<p class="la" style="font-size:26px;color:{INK}"><b>KurdPDF</b> · github.com/kanilabs/kurdpdf</p>',
    )
    c.save("before-after.png")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--kurdish-font", help="Sahel regular .ttf")
    parser.add_argument("--kurdish-bold", help="Sahel bold .ttf")
    parser.add_argument("--latin-font", help="Manrope regular (or variable) .ttf")
    parser.add_argument("--latin-bold", help="Manrope bold .ttf")
    args = parser.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "logo.svg").write_text(logo_svg() + "\n", encoding="utf-8")
    (OUT / "logo-square.svg").write_text(maskable_svg() + "\n", encoding="utf-8")
    print("wrote docs/assets/logo.svg, logo-square.svg")
    fonts = Fonts(args)
    try:
        social_card(fonts)
        banner(fonts)
        square(fonts)
        comparison(fonts)
    finally:
        fonts.close()


if __name__ == "__main__":
    main()
