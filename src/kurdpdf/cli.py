"""Command-line interface (PRD FR-90 to FR-95). argparse only.

Help levels: ``kurdpdf -h`` (overview with examples), ``kurdpdf <command> -h`` or
``kurdpdf help <command> [<action>]`` (every option with an example), ``kurdpdf manual`` (the full
manual shipped in the wheel). On a terminal, help is coloured with rich; ``NO_COLOR`` or a pipe
gives the plain argparse text.
"""

from __future__ import annotations

import argparse
import getpass
import os
import re
import sys
import traceback
from importlib import resources
from pathlib import Path

from . import __version__
from .config import VIEWS, load_config
from .converters import FORMATS
from .errors import KurdPDFError, PasswordError
from .output import Output
from .text.orthography import RULES

COMMANDS = ("convert", "inspect", "pages", "atlas", "lexicon", "web", "review", "skill", "help", "manual")
HELP_HEADING = re.compile(r"^(?:[A-Za-z][\w ,()-]*:|usage:)")
HELP_OPTION = re.compile(r"(?<![\w-])(-{1,2}[A-Za-z][\w-]*)")

EXIT_CODES = """exit codes:
  0  success
  1  some files in a batch failed, or an unexpected error
  2  wrong command-line usage
  3  input problem: not a PDF, damaged, password, empty, over a limit
  4  config file problem
  5  output problem: file exists (use --overwrite)
  6  --strict: a page scored below the verification threshold
"""


def _pages(value: str) -> list[int]:
    """Parse ``1,3,5-7`` into page numbers."""
    pages: list[int] = []
    try:
        for part in value.split(","):
            if "-" in part:
                a, b = part.split("-", 1)
                pages.extend(range(int(a), int(b) + 1))
            elif part:
                pages.append(int(part))
    except ValueError:
        raise argparse.ArgumentTypeError(f"bad page list {value!r}; use e.g. 1,3,5-7") from None
    if not pages or min(pages) < 1:
        raise argparse.ArgumentTypeError("page numbers start at 1")
    return pages


def _formats(value: str) -> list[str]:
    items = [v.strip() for v in value.split(",") if v.strip()]
    bad = [v for v in items if v not in (*FORMATS, "all")]
    if bad:
        raise argparse.ArgumentTypeError(f"unknown format {bad[0]!r}; available: {', '.join(FORMATS)}, all")
    return items


class HelpParser(argparse.ArgumentParser):
    """argparse with help coloured by rich on a terminal: headings, options, example commands."""

    def __init__(self, *args, **kwargs) -> None:
        kwargs.setdefault("formatter_class", argparse.RawDescriptionHelpFormatter)
        super().__init__(*args, **kwargs)

    def print_help(self, file=None) -> None:
        text = self.format_help()
        stream = file or sys.stdout
        if "NO_COLOR" in os.environ or not getattr(stream, "isatty", lambda: False)():
            stream.write(text)
            return
        from rich.console import Console
        from rich.text import Text

        console = Console(file=stream, highlight=False, soft_wrap=True)
        for raw in text.splitlines():
            styled = Text.from_ansi(raw)  # Python 3.14 argparse colours usage and options itself
            line = styled.plain
            stripped = line.lstrip()
            if HELP_HEADING.match(line):
                styled.stylize("bold #FEBD11", 0, line.index(":") + 1)
            if stripped.startswith(("kurdpdf ", "uv ", "pipx ", "pip ")):
                styled.stylize("green")
                if "#" in line:
                    styled.stylize("dim", line.index("#"))
            else:
                styled.highlight_regex(HELP_OPTION, "cyan")
                styled.highlight_regex(r"Example: .*$", "green")
            console.print(styled)


def _common(p: argparse.ArgumentParser, per_file: bool = True) -> None:
    if per_file:
        p.add_argument(
            "--password", help="password for protected PDFs (or KURDPDF_PASSWORD). Example: --password secret"
        )
        p.add_argument("--pages", type=_pages, help="only these pages, 1-based. Example: --pages 1,3,5-7")
    p.add_argument("--max-pages", type=int, metavar="N", help="refuse PDFs with more pages. Example: --max-pages 2000")
    p.add_argument("--max-file-mb", type=float, metavar="MB", help="refuse larger files. Example: --max-file-mb 500")
    if per_file:
        p.add_argument("--compact", action="store_true", help="one-line JSON. Example: --compact")
    p.add_argument(
        "--atlas",
        metavar="FILE",
        help="glyph atlas to use instead of the user and shipped ones. Example: --atlas my.json.gz",
    )
    p.add_argument(
        "--lexicon",
        metavar="FILE",
        help="word list to use instead of the imported one. Example: --lexicon words.tsv.gz",
    )
    p.add_argument(
        "--review-labels",
        metavar="FILE",
        help="glyph readings decided in kurdpdf review (labels.json or its folder). "
        "Example: --review-labels temp/review/labels.json",
    )
    p.add_argument(
        "--no-orthography",
        action="store_true",
        help="do not make the orthography (text) layer; the resolved layer is the best one. Example: --no-orthography",
    )
    p.add_argument(
        "--no-tables",
        action="store_true",
        help="read ruled tables as ordinary lines instead of table cells. Example: --no-tables",
    )
    p.add_argument(
        "--language",
        metavar="LANG",
        help="language of the text: auto identifies every line (Kurdish, Persian, Arabic, English ...); "
        "ckb, fa or ar makes every Arabic-script line that language (Latin lines are still identified); "
        "off records no line languages and tags exports as Kurdish. Default auto. Example: --language fa",
    )
    p.add_argument(
        "--rules",
        metavar="LIST",
        help=f"turn orthography rules off (-name) or on (+name): {', '.join(RULES)}. "
        "Example: --rules=-initial-r,+strip-harakat",
    )
    p.add_argument(
        "--min-verification",
        type=float,
        metavar="X",
        help="shape-back score (0-1) below which lines and pages are reported (default 0.8). "
        "Example: --min-verification 0.9",
    )
    p.add_argument(
        "--min-known-words",
        type=float,
        metavar="X",
        help="share of words (0-1) the Sorani or Kurmanji word lists must know before a page is reported "
        "(default 0.5; needs an imported list). Example: --min-known-words 0.6",
    )
    p.add_argument(
        "--min-coverage",
        type=float,
        metavar="X",
        help="share of glyphs (0-1) that must be read before a page's text is used; below it the page is "
        "read by OCR (--ocr auto) or its text is left out (default 0.6). Example: --min-coverage 0.8",
    )
    p.add_argument(
        "--ocr",
        choices=("auto", "always", "never"),
        help="auto: OCR scanned pages, pages with too few resolved glyphs and lines with many "
        "unresolved glyphs (default for convert); always: every page; never (default for "
        "inspect). Needs Tesseract. Example: --ocr always",
    )
    p.add_argument(
        "--ocr-lang",
        metavar="MODEL",
        help="Tesseract model (default auto: a Central Kurdish model, else Arabic or Persian). Example: --ocr-lang ckb",
    )
    p.add_argument(
        "--tessdata",
        metavar="DIR",
        help="folder with .traineddata models (or KURDPDF_TESSDATA). Example: --tessdata ~/tessdata",
    )
    p.add_argument(
        "--ocr-preprocess",
        metavar="STEPS",
        help="image steps before OCR, none, or auto (each page read with three chains, the one with most "
        "known words kept; three times slower): gray, invert-dark, upscale, denoise, autocontrast, "
        "binarize, border. Example: --ocr-preprocess gray,upscale,border",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = HelpParser(
        prog="kurdpdf",
        description="Convert Central Kurdish (Sorani) PDFs to TXT, Markdown, DOCX, ODT, RTF, HTML, LaTeX, "
        "EPUB and JSON, and cut, merge, turn or render their pages. Glyphs are identified with HarfBuzz, "
        "not only from the PDF's text layer.",
        epilog=OVERVIEW + EXIT_CODES,
    )
    parser.add_argument("--version", action="version", version=f"kurdpdf {__version__}")
    parser.add_argument("--raw", action="store_true", help="plain output: no color, no progress")
    parser.add_argument("--verbose", action="store_true", help="show all warnings and details")
    parser.add_argument("--view", choices=VIEWS, help="console view (default: table)")
    parser.add_argument("--config", help="config file to use instead of the default")
    sub = parser.add_subparsers(dest="command", metavar="command")

    conv = sub.add_parser(
        "convert",
        help="extract text and write files",
        description="Extract text and write one file per format next to each PDF (or in --out).",
        epilog="examples:\n  kurdpdf convert book.pdf\n  kurdpdf convert book.pdf --format txt,json --out out/\n"
        "  kurdpdf convert library/ --recursive --format all",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    conv.add_argument("inputs", nargs="+", help="PDF files or folders. Example: book.pdf library/")
    conv.add_argument(
        "--format",
        type=_formats,
        help=f"comma list of {', '.join(FORMATS)} or all (default: txt). Example: --format txt,json",
    )
    conv.add_argument("--out", help="output folder (default: next to each PDF). Example: --out out/")
    conv.add_argument("--overwrite", action="store_true", help="replace existing output files. Example: --overwrite")
    conv.add_argument("--recursive", action="store_true", help="include PDFs in subfolders. Example: --recursive")
    conv.add_argument(
        "--page-separators", action="store_true", help="mark page starts in text output. Example: --page-separators"
    )
    conv.add_argument(
        "--glyphs",
        action="store_true",
        help="include every glyph (id, ToUnicode, position, fingerprint) in JSON. Example: --glyphs",
    )
    conv.add_argument(
        "--layer",
        choices=("best", "resolved", "raw"),
        default="best",
        help="text layer written to TXT, Markdown and DOCX: best (default), resolved (from glyphs) "
        "or raw (the PDF's text layer, without paragraphs). Example: --layer raw",
    )
    conv.add_argument(
        "--no-furniture",
        action="store_true",
        help="leave out page numbers, running headers/footers and lines repeated on most pages. "
        "Example: --no-furniture",
    )
    conv.add_argument(
        "--font",
        "--docx-font",
        dest="docx_font",
        metavar="NAME",
        help="font named for Kurdish text in DOCX, ODT, RTF, HTML, LaTeX and EPUB (default: Sahel); "
        "Latin text takes Manrope. Example: --font Vazirmatn",
    )
    conv.add_argument(
        "--mark-unresolved",
        action="store_true",
        help="write U+FFFD for glyphs no source could identify. Example: --mark-unresolved",
    )
    conv.add_argument(
        "--strict",
        action="store_true",
        help="fail (exit code 6) when a page scores below --min-verification. Example: --strict",
    )
    _common(conv)

    ins = sub.add_parser(
        "inspect",
        help="show fonts, font classes and page methods",
        description="Show the font census (class C1-C6 per font), page methods and warnings. Writes nothing.",
        epilog="examples:\n  kurdpdf inspect book.pdf\n  kurdpdf inspect book.pdf --fonts --view console\n"
        "  kurdpdf inspect book.pdf --json",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ins.add_argument("input", help="PDF file. Example: book.pdf")
    ins.add_argument("--fonts", action="store_true", help="only the font census. Example: --fonts")
    ins.add_argument(
        "--pages-view",
        "--page-table",
        dest="pages_view",
        action="store_true",
        help="only the page table. Example: --page-table",
    )
    ins.add_argument("--json", action="store_true", help="print the full JSON result. Example: --json")
    _common(ins)

    atl = sub.add_parser(
        "atlas",
        help="build or list the glyph atlas",
        description="The atlas maps glyph outline fingerprints to characters. It is built from Unicode "
        "reference fonts you have the right to use and stored in your user data folder.",
        epilog="examples:\n  kurdpdf atlas build --font ~/fonts/kurdish\n  kurdpdf atlas list --fonts",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    atl_sub = atl.add_subparsers(dest="atlas_command", metavar="action", required=True)
    ab = atl_sub.add_parser(
        "build",
        help="add reference fonts to the user atlas",
        description="Shape every reference font and add its glyphs to the atlas.",
    )
    ab.add_argument(
        "--font",
        action="append",
        metavar="PATH",
        help="font file or folder, repeatable (default: [atlas] font_dirs). Example: --font fonts/",
    )
    ab.add_argument(
        "--output",
        metavar="FILE",
        help="atlas file to write (default: the user atlas). Example: --output atlas.json.gz",
    )
    ab.add_argument("--fresh", action="store_true", help="start empty instead of adding to the file. Example: --fresh")
    al = atl_sub.add_parser("list", help="show the atlases in use", description="Show the atlases in use.")
    al.add_argument("--fonts", action="store_true", help="also list every reference font. Example: --fonts")
    lex = sub.add_parser(
        "lexicon",
        help="import or show the Sorani and Kurmanji word lists",
        description="The Sorani word list settles glyphs that draw more than one letter (HEH/AE, YEH, KAF); "
        "both lists score the share of known words on each page (known_word_ratio). "
        "KurdPDF ships none: import one you have, such as the zimankit lexicon bundle, which gives both. "
        "They are stored in your user data folder with their licence notice.",
        epilog="examples:\n  kurdpdf lexicon import zimankit-lexicon-0.5.0.tar.zst\n"
        "  kurdpdf lexicon import words.csv\n  kurdpdf lexicon import peyv.txt --lang kmr\n  kurdpdf lexicon list",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    lex_sub = lex.add_subparsers(dest="lexicon_command", metavar="action", required=True)
    li = lex_sub.add_parser(
        "import",
        help="import a word list",
        description="Import a zimankit lexicon bundle (.tar.zst), a Parquet file with "
        "word/frequency columns (needs the 'lexicon' extra), or a CSV/TSV/TXT "
        "list of words with optional frequencies. A bundle gives the Sorani table and, when it has one, "
        "the Kurmanji table (stored as lexicon-kmr.tsv.gz beside the Sorani list).",
    )
    li.add_argument("path", help="word list file. Example: words.tsv")
    li.add_argument(
        "--output", metavar="FILE", help="file to write (default: the user word list). Example: --output words.tsv.gz"
    )
    li.add_argument(
        "--lang",
        choices=("ckb", "kmr"),
        default="ckb",
        help="language of a plain word list: ckb (Sorani, default) or kmr (Kurmanji, Latin script). "
        "Example: --lang kmr",
    )
    ll = lex_sub.add_parser("list", help="show the word list in use", description="Show the word list in use.")
    ll.add_argument("--lexicon", metavar="FILE", help="word list file to show. Example: --lexicon words.tsv.gz")
    web = sub.add_parser(
        "web",
        help="convert PDFs in your browser (local web page)",
        description="Start a local web page for PDFs: open one or more PDFs, see their pages in a navigator "
        "(list or grid), reorder, rotate, insert, duplicate, delete and extract pages, save the result as a "
        "PDF, a PDF per page or page images at a chosen dpi, and convert any pages to TXT, Markdown, DOCX or "
        "JSON with each page's method, coverage and warnings. It can be installed as an app. It listens on "
        "127.0.0.1 only and every request needs the access token in the printed address. Nothing is sent "
        "to the internet. Stop it with Ctrl-C.",
        epilog="examples:\n  kurdpdf web\n  kurdpdf web --port 9000 --no-browser\n  kurdpdf web --keep-token"
        "\n  kurdpdf web --ocr never",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    web.add_argument("--host", help="address to listen on (default 127.0.0.1). Example: --host 127.0.0.1")
    web.add_argument("--port", type=int, help="port (default 8765; 0 picks a free one). Example: --port 9000")
    web.add_argument("--no-browser", action="store_true", help="do not open a browser. Example: --no-browser")
    web.add_argument(
        "--keep-token",
        action="store_true",
        help="keep the token in the user data folder (web-token) so the address stays the same between runs, "
        "for a bookmark or the installed app. Delete the file for a new one. Example: --keep-token",
    )
    web.add_argument(
        "--max-upload-mb", type=float, metavar="MB", help="largest upload (default 200). Example: --max-upload-mb 500"
    )
    web.add_argument(
        "--font",
        "--docx-font",
        dest="docx_font",
        metavar="NAME",
        help="font named for Kurdish text in DOCX, ODT, RTF, HTML, LaTeX and EPUB (default: Sahel); "
        "Latin text takes Manrope. Example: --font Vazirmatn",
    )
    _common(web, per_file=False)
    rv = sub.add_parser(
        "review",
        help="review glyphs KurdPDF could not read (local dashboard)",
        description="Record every glyph KurdPDF could not read, and every glyph only the word list guessed, "
        "with its outline, font, file, page, line context, a render and suggestions; then give each outline "
        "its character in a local dashboard. Decisions go to labels.json and an append-only reviews.jsonl; "
        "use them with --review-labels.",
        epilog="examples:\n  kurdpdf review scan books/ --recursive\n  kurdpdf review serve\n"
        "  kurdpdf review check\n  kurdpdf book.pdf --review-labels temp/review/labels.json",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    rv_sub = rv.add_subparsers(dest="review_command", metavar="ACTION", required=True)
    rs = rv_sub.add_parser(
        "scan", help="record glyphs to review from PDFs", description="Record glyphs to review from PDFs."
    )
    rs.add_argument("inputs", nargs="+", help="PDF files, folders or quoted globs. Example: books/")
    rs.add_argument("--recursive", action="store_true", help="include subfolders. Example: --recursive")
    rs.add_argument("--pages", type=_pages, help="only these pages, 1-based. Example: --pages 1-20")
    rs.add_argument("--rescan", action="store_true", help="scan files already scanned. Example: --rescan")
    rs.add_argument(
        "--no-uncertain", action="store_true", help="skip glyphs the word list guessed. Example: --no-uncertain"
    )
    _common(rs, per_file=False)
    sv = rv_sub.add_parser("serve", help="open the review dashboard", description="Open the review dashboard.")
    sv.add_argument("--host", default="127.0.0.1", help="address to listen on. Example: --host 127.0.0.1")
    sv.add_argument("--port", type=int, help="port (default 8766; 0 picks a free one). Example: --port 9000")
    sv.add_argument("--no-browser", action="store_true", help="do not open a browser. Example: --no-browser")
    sv.add_argument(
        "--keep-token",
        action="store_true",
        help="keep the token in DIR/token so the address stays the same between runs (bookmark it). "
        "Delete the file for a new one. Example: --keep-token",
    )
    sv.add_argument(
        "--allow-host",
        action="append",
        metavar="NAME",
        help="another name the browser may use for this server, such as a VPN host name; repeatable. "
        "Example: --allow-host laptop.vpn",
    )
    sv.add_argument(
        "--idle-minutes",
        type=int,
        metavar="N",
        help="stop after N minutes without requests (default: never). Example: --idle-minutes 30",
    )
    sv.add_argument(
        "--tls-cert",
        metavar="FILE",
        help="serve HTTPS with this certificate (PEM), so phones can install the dashboard as an app. "
        "Example: --tls-cert ~/.config/kurdpdf/tls/review.crt",
    )
    sv.add_argument(
        "--tls-key",
        metavar="FILE",
        help="the certificate's private key (PEM), when it is not in the --tls-cert file. "
        "Example: --tls-key ~/.config/kurdpdf/tls/review.key",
    )
    rc = rv_sub.add_parser(
        "check",
        help="compare decisions with what the engine reads alone",
        description="Extract the reviewed glyphs again without review labels and record, per decision, "
        "whether the engine reads the same (checks.json).",
    )
    _common(rc, per_file=False)
    for p in (rs, sv, rc):
        p.add_argument(
            "--dir", default="temp/review", metavar="DIR", help="review folder (default temp/review). Example: --dir r/"
        )
    _pages_parser(sub)
    _skill_parser(sub)
    hp = sub.add_parser(
        "help",
        help="show help for a command",
        description="Show help for a command or action.",
        epilog="examples:\n  kurdpdf help convert\n  kurdpdf help pages split",
    )
    hp.add_argument("topic", nargs="*", help="command and action. Example: pages split")
    sub.add_parser(
        "manual",
        help="print the full manual",
        description="Print the full manual.",
        epilog="example:\n  kurdpdf manual | less",
    )
    return parser


def _pages_parser(sub) -> None:
    pg = sub.add_parser(
        "pages",
        help="cut, merge, turn, delete or render PDF pages (optionally convert them)",
        description="Work on PDF pages without changing the input file: show them, extract a range, split "
        "into parts, merge files, turn or delete pages, or save pages as images. extract and split can "
        "also convert what they write (--format), like the convert command.",
        epilog="examples:\n"
        "  kurdpdf pages info book.pdf\n"
        "  kurdpdf pages extract book.pdf --pages 5-20                   # book-pages-5-20.pdf\n"
        "  kurdpdf pages extract book.pdf --pages 5-20 --format txt,docx # and convert them\n"
        "  kurdpdf pages split book.pdf --every 10 --out parts/\n"
        "  kurdpdf pages split book.pdf --at 30,90 --format md --text-out text/\n"
        "  kurdpdf pages merge a.pdf b.pdf:1-3,7 -o all.pdf\n"
        "  kurdpdf pages rotate scan.pdf --pages 2,4 --angle 90\n"
        "  kurdpdf pages delete book.pdf --pages 1,2 -o clean.pdf\n"
        "  kurdpdf pages images book.pdf --pages 1-3 --dpi 200 --image-format jpg",
    )
    pg_sub = pg.add_subparsers(dest="pages_command", metavar="action", required=True)

    def action(name, help_, example, *, pages="", output=True):
        p = pg_sub.add_parser(
            name, help=help_, description=help_[0].upper() + help_[1:] + ".", epilog=f"example:\n  {example}"
        )
        if name != "merge":
            p.add_argument("input", help="PDF file. Example: book.pdf")
        if pages:
            p.add_argument(
                "--pages",
                type=_pages,
                required=pages == "required",
                help=f"pages, 1-based{' (default: all)' if pages == 'optional' else ''}. Example: --pages 1,3,5-7",
            )
        if output:
            p.add_argument("--overwrite", action="store_true", help="replace existing files. Example: --overwrite")
        p.add_argument(
            "--password", help="password for a protected PDF (or KURDPDF_PASSWORD). Example: --password secret"
        )
        p.add_argument(
            "--max-pages", type=int, metavar="N", help="refuse PDFs with more pages. Example: --max-pages 2000"
        )
        p.add_argument(
            "--max-file-mb", type=float, metavar="MB", help="refuse larger files. Example: --max-file-mb 500"
        )
        return p

    def converting(p):
        p.add_argument(
            "--format",
            type=_formats,
            help=f"also convert the written PDFs: {', '.join(FORMATS)} or all. Example: --format txt,docx",
        )
        p.add_argument(
            "--text-out",
            metavar="DIR",
            help="folder for the converted files (default: next to the written PDFs). Example: --text-out text/",
        )
        p.add_argument("--ocr", choices=("auto", "always", "never"), help="OCR mode for --format. Example: --ocr never")
        p.add_argument(
            "--layer", choices=("best", "resolved", "raw"), help="text layer for --format. Example: --layer resolved"
        )
        p.add_argument(
            "--font",
            metavar="NAME",
            help="Kurdish font named in the converted files (default Sahel). Example: --font Vazirmatn",
        )

    action(
        "info",
        "show each page's size, turn, images and whether it has a text layer",
        "kurdpdf pages info book.pdf",
        output=False,
    )
    ex = action(
        "extract",
        "write chosen pages to a new PDF",
        "kurdpdf pages extract book.pdf --pages 5-20 --format txt",
        pages="required",
    )
    ex.add_argument(
        "-o", "--output", metavar="FILE", help="PDF to write (default: BOOK-pages-5-20.pdf). Example: -o part.pdf"
    )
    converting(ex)
    sp = action(
        "split",
        "split a PDF into several PDFs",
        "kurdpdf pages split book.pdf --every 10 --out parts/",
        pages="optional",
    )
    how = sp.add_mutually_exclusive_group()
    how.add_argument(
        "--every", type=int, default=1, metavar="N", help="pages per part (default 1). Example: --every 10"
    )
    how.add_argument("--at", type=_pages, metavar="LIST", help="start a new part at these pages. Example: --at 30,90")
    sp.add_argument(
        "--out", metavar="DIR", help="folder for the parts (default: next to the PDF). Example: --out parts/"
    )
    converting(sp)
    mg = action(
        "merge", "join PDFs, or chosen pages of them, into one PDF", "kurdpdf pages merge a.pdf b.pdf:1-3 -o all.pdf"
    )
    mg.add_argument(
        "inputs",
        nargs="+",
        metavar="FILE[:PAGES]",
        help="PDFs in order, each optionally with a page list after a colon. Example: a.pdf b.pdf:1-3,7",
    )
    mg.add_argument("-o", "--output", required=True, metavar="FILE", help="PDF to write. Example: -o all.pdf")
    rt = action(
        "rotate", "turn pages clockwise", "kurdpdf pages rotate scan.pdf --pages 2,4 --angle 90", pages="optional"
    )
    rt.add_argument(
        "--angle",
        type=int,
        choices=(90, 180, 270, -90),
        default=90,
        help="degrees clockwise (default 90). Example: --angle 180",
    )
    rt.add_argument(
        "-o", "--output", metavar="FILE", help="PDF to write (default: BOOK-turned.pdf). Example: -o fixed.pdf"
    )
    dl = action("delete", "remove pages", "kurdpdf pages delete book.pdf --pages 1,2", pages="required")
    dl.add_argument(
        "-o", "--output", metavar="FILE", help="PDF to write (default: BOOK-edited.pdf). Example: -o clean.pdf"
    )
    im = action(
        "images",
        "save pages as PNG or JPG images",
        "kurdpdf pages images book.pdf --pages 1 --dpi 200",
        pages="optional",
    )
    im.add_argument("--dpi", type=int, default=150, help="resolution, 36-600 (default 150). Example: --dpi 300")
    im.add_argument(
        "--image-format",
        choices=("png", "jpg"),
        default="png",
        help="image type (default png). Example: --image-format jpg",
    )
    im.add_argument(
        "--out", metavar="DIR", help="folder for the images (default: next to the PDF). Example: --out img/"
    )


def _skill_parser(sub) -> None:
    sk = sub.add_parser(
        "skill",
        help="install the KurdPDF skill for AI coding agents",
        description="Install the ckb-pdf-to-text skill (how to diagnose and convert Kurdish PDFs with "
        "kurdpdf) so Claude Code and other agents that read SKILL.md folders use it in any project.",
        epilog="examples:\n  kurdpdf skill install                 # ~/.claude/skills and ~/.agents/skills\n"
        "  kurdpdf skill install --project       # ./.claude/skills and ./.agents/skills\n"
        "  kurdpdf skill install --agent agents  # only the shared folder (Codex, Cursor, Gemini CLI, Copilot)\n"
        "  kurdpdf skill install --to ~/.gemini/skills\n  kurdpdf skill show",
    )
    sk_sub = sk.add_subparsers(dest="skill_command", metavar="action", required=True)
    si = sk_sub.add_parser(
        "install",
        help="copy the skill into skills folders",
        description="Copy the skill into skills folders: Claude Code's (.claude/skills) and the shared one\n"
        "that Codex, Cursor, Gemini CLI, GitHub Copilot, OpenCode and other agents\nread (.agents/skills).",
        epilog="examples:\n  kurdpdf skill install --project\n  kurdpdf skill install --agent claude",
    )
    si.add_argument(
        "--agent",
        choices=("all", "claude", "agents"),
        default="all",
        help="which folders: claude (.claude/skills), agents (.agents/skills) or all (default). "
        "Example: --agent agents",
    )
    where = si.add_mutually_exclusive_group()
    where.add_argument(
        "--project", action="store_true", help="install into this project, not the home folder. Example: --project"
    )
    where.add_argument("--to", metavar="DIR", help="any other skills folder. Example: --to ~/.gemini/skills")
    si.add_argument("--overwrite", action="store_true", help="replace an installed copy. Example: --overwrite")
    sk_sub.add_parser(
        "show", help="print the skill", description="Print the skill.", epilog="example:\n  kurdpdf skill show"
    )


OVERVIEW = """quick start:
  kurdpdf book.pdf                                # book.txt next to the PDF
  kurdpdf book.pdf --format docx,md --out out/    # Word and Markdown in out/
  kurdpdf convert library/ --recursive --format all
  kurdpdf inspect book.pdf --fonts                # why does the text look broken?
  kurdpdf pages extract book.pdf --pages 5-20 --format txt
  kurdpdf web                                     # the same in your browser

install:
  uv tool install kurdpdf                         # or: pipx install kurdpdf
  uv init my-project && cd my-project && uv add kurdpdf   # as a library
  uv venv && uv pip install kurdpdf               # into a virtual environment

more help:
  kurdpdf help <command> [<action>]               # e.g. kurdpdf help pages split
  kurdpdf manual                                  # the full manual
  docs: https://github.com/kanilabs/kurdpdf/tree/main/docs

"""

GLOBAL_WITH_VALUE = ("--view", "--config")


def _normalize_argv(argv: list[str]) -> list[str]:
    """``kurdpdf file.pdf ...`` is a shortcut for ``kurdpdf convert file.pdf ...``."""
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in GLOBAL_WITH_VALUE:
            i += 2
        elif a.startswith("-"):
            if a in ("-h", "--help", "--version"):
                return argv
            i += 1
        else:
            return argv if a in COMMANDS else [*argv[:i], "convert", *argv[i:]]
    return argv


def _run_command(args, cfg, out: Output) -> int:
    if args.command == "convert":
        from .commands import convert

        return convert.run(args, cfg, out)
    if args.command == "atlas":
        from .commands import atlas

        return atlas.run(args, cfg, out)
    if args.command == "lexicon":
        from .commands import lexicon

        return lexicon.run(args, cfg, out)
    if args.command == "review":
        from .commands import review

        return review.run(args, cfg, out)
    if args.command == "web":
        from .commands import web

        return web.run(args, cfg, out)
    if args.command == "pages":
        from .commands import pages

        return pages.run(args, cfg, out)
    if args.command == "skill":
        from .commands import skill

        return skill.run(args, cfg, out)
    from .commands import inspect

    return inspect.run(args, cfg, out)


def _help(parser: argparse.ArgumentParser, topic: list[str]) -> int:
    """Print the help of ``kurdpdf <topic...>``; 2 for an unknown topic."""
    target = parser
    for word in topic:
        subs = next((a for a in target._actions if isinstance(a, argparse._SubParsersAction)), None)
        if subs is None or word not in subs.choices:
            names = ", ".join(subs.choices) if subs else "none"
            sys.stderr.write(f"kurdpdf help: unknown topic {word!r}; choose from: {names}\n")
            return 2
        target = subs.choices[word]
    target.print_help()
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = _normalize_argv(list(sys.argv[1:] if argv is None else argv))
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        parser.print_help()
        return 2
    if args.command == "help":
        return _help(parser, args.topic)

    out = Output(raw=args.raw)
    try:
        cfg = load_config(Path(args.config) if args.config else None)
        out = Output(raw=args.raw, color=cfg.console.color, view=args.view or cfg.console.view)
        if args.command == "manual":
            out.text(resources.files("kurdpdf").joinpath("manual.md").read_text(encoding="utf-8"))
            return 0
        if getattr(args, "password", None) is None:
            args.password = os.environ.get("KURDPDF_PASSWORD")
        try:
            return _run_command(args, cfg, out)
        except PasswordError:
            # FR-56: ask once on an interactive terminal; never echo or log the password
            if args.password or not sys.stdin.isatty() or (args.command == "convert" and len(args.inputs) > 1):
                raise
            args.password = getpass.getpass("PDF password: ")
            return _run_command(args, cfg, out)
    except KurdPDFError as exc:
        out.error(str(exc), exc.hint)
        return exc.exit_code
    except KeyboardInterrupt:
        out.error("interrupted")
        return 130
    except Exception as exc:  # FR-95, FR-103: one error line, the traceback only with --verbose
        out.error(
            f"unexpected error: {type(exc).__name__}: {exc}",
            "Run with --verbose for details and report it with the inspect output.",
        )
        if getattr(args, "verbose", False):
            out.err.print(traceback.format_exc(), markup=False, highlight=False)
        return 1


if __name__ == "__main__":
    sys.exit(main())
