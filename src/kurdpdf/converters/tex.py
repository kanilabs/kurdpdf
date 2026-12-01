"""LaTeX export for LuaLaTeX or XeLaTeX with polyglossia (Kurdish, Sorani variant, right to left).

Arabic-script text takes the Kurdish font (Sahel, else Vazirmatn, else Noto Naskh Arabic, the first
one installed), Latin text Manrope when installed. Latin runs inside a Kurdish paragraph are
``\\textenglish``, Kurdish runs inside an English paragraph ``\\textkurdish``; left-to-right
paragraphs are ``english`` environments. A PDF page starts a new page (``\\clearpage``).
"""

from __future__ import annotations

from .. import __version__
from ..model import Document
from .flow import Item, items, script_runs

DEFAULT_FONT = "Sahel"
FALLBACKS = ("Vazirmatn", "Noto Naskh Arabic")
LATIN_FONT = "Manrope"
SPECIAL = {
    "\\": r"\textbackslash{}",
    "{": r"\{",
    "}": r"\}",
    "#": r"\#",
    "$": r"\$",
    "%": r"\%",
    "&": r"\&",
    "_": r"\_",
    "^": r"\textasciicircum{}",
    "~": r"\textasciitilde{}",
    "\t": " ",
}
SECTIONS = {1: "section", 2: "subsection", 3: "subsubsection"}


def escape(text: str) -> str:
    return "".join(SPECIAL.get(ch, ch) for ch in text)


def _runs(text: str, rtl: bool) -> str:
    out = []
    for part, part_rtl in script_runs(text, rtl):
        if part_rtl == rtl:
            out.append(escape(part))
        else:
            core = part.rstrip()  # trailing spaces stay outside, between the runs
            cmd = "textkurdish" if part_rtl else "textenglish"
            out.append(f"\\{cmd}{{{escape(core)}}}{escape(part[len(core) :])}")
    return "".join(out)


def _font_setup(font: str) -> str:
    names = list(dict.fromkeys([font, *FALLBACKS]))
    pick = f"\\newfontfamily\\kurdishfont[Script=Arabic]{{{names[-1]}}}"
    for name in reversed(names[:-1]):
        pick = f"\\IfFontExistsTF{{{name}}}{{\\newfontfamily\\kurdishfont[Script=Arabic]{{{name}}}}}\n  {{{pick}}}"
    return (
        f"\\IfFontExistsTF{{{LATIN_FONT}}}{{\\setmainfont{{{LATIN_FONT}}}"
        f"\\newfontfamily\\englishfont{{{LATIN_FONT}}}}}{{}}\n{pick}\n"
        "\\let\\kurdishfontsf\\kurdishfont\n\\let\\kurdishfonttt\\kurdishfont\n"
    )


def _paragraph(item: Item, body: str) -> str:
    return body if item.rtl else f"\\begin{{english}}\n{body}\n\\end{{english}}"


def _table(item: Item) -> str:
    cols = max(len(r) for r in item.rows)
    spec = "|" + "|".join([f"p{{\\dimexpr{1 / cols:.3f}\\linewidth-2\\tabcolsep}}"] * cols) + "|"
    rows = "\n".join(
        " & ".join(_runs(cell, item.rtl) for cell in row + [""] * (cols - len(row))) + r" \\ \hline"
        for row in item.rows
    )
    return _paragraph(item, f"\\begin{{tabular}}{{{spec}}}\n\\hline\n{rows}\n\\end{{tabular}}")


def to_tex(
    doc: Document,
    *,
    page_separators: bool = False,
    layer: str = "best",
    furniture: bool = True,
    font: str | None = None,
) -> str:
    found = items(doc, layer, furniture)
    title = doc.metadata.get("title", "")
    author = doc.metadata.get("author", "")
    out = [
        f"% Made by KurdPDF {__version__}. Compile with: lualatex FILE.tex (or xelatex)\n",
        "\\documentclass[12pt]{article}\n\\usepackage[margin=2.5cm]{geometry}\n\\usepackage{fontspec}\n",
        "\\usepackage{polyglossia}\n\\setmainlanguage[variant=sorani]{kurdish}\n\\setotherlanguage{english}\n",
        _font_setup(font or DEFAULT_FONT),
        "\\setlength{\\parindent}{0pt}\n\\setlength{\\parskip}{0.6em}\n",
        f"% title: {escape(title)}\n" if title else "",
        f"% author: {escape(author)}\n" if author else "",
        "\\begin{document}\n",
    ]
    in_list = False
    for n, item in enumerate(found):
        if in_list and (item.kind != "list" or item.first):
            out.append("\\end{itemize}\n")
            in_list = False
        if item.first and n > 0:
            out.append("\\clearpage\n")
        if item.first and page_separators:
            out.append(f"% page {item.page}\n")
        if item.kind == "table":
            out.append(_table(item) + "\n\n")
        elif item.kind == "heading":
            out.append(_paragraph(item, f"\\{SECTIONS[item.level]}*{{{_runs(item.text, item.rtl)}}}") + "\n\n")
        elif item.kind == "list":
            if not in_list:
                out.append("\\begin{itemize}\n")
                in_list = True
            label = "\\item" if item.bullet else "\\item[]"
            out.append(f"{label} {_runs(item.text, item.rtl)}\n")
        elif item.kind == "furniture":
            out.append(_paragraph(item, f"{{\\footnotesize {_runs(item.text, item.rtl)}}}") + "\n\n")
        else:
            out.append(_paragraph(item, _runs(item.text, item.rtl)) + "\n\n")
    if in_list:
        out.append("\\end{itemize}\n")
    out.append("\\end{document}\n")
    return "".join(out)
