"""RTF export: opens in Microsoft Word (and saves from there as .doc or .docx), LibreOffice and WordPad.

Right-to-left paragraphs get ``\\rtlpar``; each run is split by script, Arabic-script runs are
``\\rtlch`` with the Kurdish font as their associated font and language Central Kurdish
(LCID 1170), Latin runs ``\\ltrch`` with Manrope. Every character outside ASCII is a ``\\uN?``
escape, so the file itself is plain ASCII. A PDF page starts a new page (``\\pagebb``).
"""

from __future__ import annotations

from .. import __version__
from ..model import Document
from ..text.language import RTL_TAGS, lcid
from .flow import Item, items, script_runs

DEFAULT_FONT = "Sahel"
LATIN_FONT = "Manrope"
LCID = 1170  # ckb-IQ
TABLE_WIDTH = 9360  # twips, 6.5 in
SIZES = {1: 36, 2: 30, 3: 26}  # half points


def escape(text: str) -> str:
    out = []
    for ch in text:
        code = ord(ch)
        if ch in "\\{}":
            out.append("\\" + ch)
        elif ch == "\t":
            out.append("\\tab ")
        elif 32 <= code < 127:
            out.append(ch)
        elif code < 0x10000:
            out.append(f"\\u{code - 0x10000 if code > 0x7FFF else code}?")
        else:  # UTF-16 surrogate pair, each a signed 16-bit value
            code -= 0x10000
            for half in (0xD800 + (code >> 10), 0xDC00 + (code & 0x3FF)):
                out.append(f"\\u{half - 0x10000}?")
    return "".join(out)


def _runs(text: str, rtl: bool, lang: str = "") -> str:
    """Runs split by script; ``lang`` (BCP 47) names the language of the runs in its script."""
    arabic = lang in RTL_TAGS
    alang = lcid(lang, True) if arabic else LCID
    latin = f"\\lang{lcid(lang, False)}" if lang and not arabic and lcid(lang, False) else ""
    return "".join(
        f"{{\\rtlch\\af1\\alang{alang}\\f1 {escape(part)}}}" if part_rtl else f"{{\\ltrch{latin}\\f0 {escape(part)}}}"
        for part, part_rtl in script_runs(text, rtl)
    )


def _para(item: Item, text: str, brk: bool, extra: str = "") -> str:
    direction = "\\rtlpar\\qr" if item.rtl else "\\ltrpar\\ql"
    page = "\\pagebb" if brk else ""
    return f"\\pard\\plain{direction}{page}\\sa120\\fs24\\afs28{extra} {_runs(text, item.rtl, item.lang)}\\par\n"


def _table(item: Item, brk: bool) -> str:
    cols = max(len(r) for r in item.rows)
    width = TABLE_WIDTH // cols
    out = ["\\pard\\plain\\pagebb\\par\n"] if brk else []
    for row in item.rows:
        head = "\\trowd\\trgaph108" + ("\\rtlrow" if item.rtl else "\\ltrrow")
        head += "".join(
            f"\\clbrdrt\\brdrs\\clbrdrl\\brdrs\\clbrdrb\\brdrs\\clbrdrr\\brdrs\\cellx{width * (c + 1)}"
            for c in range(cols)
        )
        direction = "\\rtlpar\\qr" if item.rtl else "\\ltrpar\\ql"
        cells = "".join(
            f"\\pard\\plain\\intbl{direction}\\fs24\\afs28 {_runs(cell, item.rtl, item.lang)}\\cell "
            for cell in row + [""] * (cols - len(row))
        )
        out.append(f"{head}\n{cells}\\row\n")
    return "".join(out) + "\\pard\\plain\n"


def to_rtf(doc: Document, *, layer: str = "best", furniture: bool = True, font: str | None = None) -> str:
    font = font or DEFAULT_FONT
    found = items(doc, layer, furniture)
    info = "".join(
        f"{{\\{key} {escape(doc.metadata[name])}}}"
        for key, name in (("title", "title"), ("author", "author"), ("subject", "subject"), ("keywords", "keywords"))
        if doc.metadata.get(name)
    )
    out = [
        "{\\rtf1\\ansi\\ansicpg1252\\uc1\\deff0\\adeff1\n",
        f"{{\\fonttbl{{\\f0\\fswiss\\fcharset0 {escape(LATIN_FONT)};}}{{\\f1\\fnil\\fcharset178 {escape(font)};}}}}\n",
        f"{{\\*\\generator KurdPDF {__version__};}}{{\\info{info}}}\n"
        if info
        else f"{{\\*\\generator KurdPDF {__version__};}}\n",
        "\\fs24\\afs28\n",
    ]
    if found and sum(i.rtl for i in found) * 2 >= len(found):
        out.append("\\rtldoc\\rtlsect\n")
    for n, item in enumerate(found):
        brk = item.first and n > 0
        if item.kind == "table":
            out.append(_table(item, brk))
        elif item.kind == "heading":
            size = SIZES[item.level]
            out.append(_para(item, item.text, brk, f"\\outlinelevel{item.level - 1}\\b\\ab\\fs{size}\\afs{size + 4}"))
        elif item.kind == "list":
            text = f"• {item.text}" if item.bullet else item.text
            indent = "\\ri360" if item.rtl else "\\li360"
            out.append(_para(item, text, brk, indent))
        elif item.kind == "furniture":
            out.append(_para(item, item.text, brk, "\\fs18\\afs20"))
        else:
            out.append(_para(item, item.text, brk))
    out.append("}\n")
    return "".join(out)
