"""HTML export: one self-contained page, a ``<section>`` per PDF page, direction per element.

Fonts are named, never embedded: Latin text takes Manrope and Arabic-script text the Kurdish font
(Sahel by default), since Manrope draws no Arabic letters and the browser falls back per character.
The same markup, as XHTML, makes the chapters of the EPUB export.
"""

from __future__ import annotations

from html import escape

from .. import __version__
from ..model import Document
from .flow import Item, items, main_lang, rtl_share

DEFAULT_FONT = "Sahel"
LATIN_FONT = "Manrope"
LANG = "ckb"


def font_stack(font: str = DEFAULT_FONT) -> str:
    names = [LATIN_FONT, font, "Vazirmatn", "Noto Naskh Arabic"]
    seen = list(dict.fromkeys(n for n in names if n))
    return ", ".join(f'"{n}"' for n in seen) + ", system-ui, sans-serif"


def stylesheet(font: str = DEFAULT_FONT) -> str:
    return (
        f"body{{font-family:{font_stack(font)};line-height:1.8;max-width:46rem;margin:0 auto;padding:1rem;"
        "color:#1b1f1c;background:#fff}"
        "h1,h2,h3{line-height:1.4}"
        "section.page+section.page{border-top:1px solid #ccd5cf;margin-top:2rem;padding-top:1rem}"
        ".pageno{color:#5d6b62;font-size:.85em}"
        ".furniture{color:#5d6b62;font-size:.85em}"
        ".footnote{font-size:.85em;margin:.3rem 0}"
        ":not(.footnote)+.footnote{border-top:1px solid #ccd5cf;padding-top:.5rem;margin-top:1.5rem}"
        "table{border-collapse:collapse;margin:1rem 0}"
        "td{border:1px solid #9aa79f;padding:.25rem .5rem;vertical-align:top}"
        "@media (prefers-color-scheme:dark){body{color:#e4ebe6;background:#141915}"
        "td{border-color:#4a564e}.pageno,.furniture{color:#9aa79f}}"
    )


def _attrs(item: Item) -> str:
    lang = item.lang or (LANG if item.rtl else "")
    return f' dir="{"rtl" if item.rtl else "ltr"}"' + (f' lang="{lang}"' if lang else "")


def _item(item: Item) -> str:
    text = escape(item.text, quote=False)
    if item.kind == "heading":
        return f"<h{item.level}{_attrs(item)}>{text}</h{item.level}>"
    if item.kind in ("furniture", "footnote"):
        return f'<p class="{item.kind}"{_attrs(item)}>{text}</p>'
    if item.kind == "table":
        rows = "".join(
            "<tr>" + "".join(f"<td>{escape(cell, quote=False)}</td>" for cell in row) + "</tr>" for row in item.rows
        )
        return f"<table{_attrs(item)}><tbody>{rows}</tbody></table>"
    return f"<p{_attrs(item)}>{text}</p>"


def page_sections(found: list[Item], page_separators: bool = False) -> list[tuple[int, str]]:
    """(page number, section markup) per page that has items; list items are grouped into lists."""
    pages: list[tuple[int, list[str]]] = []
    in_list: str | None = None
    for item in found:
        if item.first or not pages:
            if in_list:
                pages[-1][1].append(f"</{in_list}>")
            in_list = None
            pages.append((item.page, []))
        parts = pages[-1][1]
        if item.kind == "list":
            tag = "ul" if item.bullet else "ol"
            if in_list != tag:
                if in_list:
                    parts.append(f"</{in_list}>")
                cls = ' class="plain"' if tag == "ol" else ""  # numbered items keep their own number
                parts.append(f"<{tag}{_attrs(item)}{cls}>")
                in_list = tag
            parts.append(f"<li>{escape(item.text, quote=False)}</li>")
            continue
        if in_list:
            parts.append(f"</{in_list}>")
            in_list = None
        parts.append(_item(item))
    if in_list and pages:
        pages[-1][1].append(f"</{in_list}>")
    out = []
    for number, parts in pages:
        head = f'<p class="pageno" dir="ltr">— {number} —</p>' if page_separators else ""
        out.append(
            (number, f'<section class="page" id="page-{number}" data-page="{number}">{head}{"".join(parts)}</section>')
        )
    return out


def to_html(
    doc: Document,
    *,
    page_separators: bool = False,
    layer: str = "best",
    furniture: bool = True,
    font: str | None = None,
) -> str:
    found = items(doc, layer, furniture)
    rtl = rtl_share(found) >= 0.5
    title = escape(doc.metadata.get("title") or doc.path.rsplit("/", 1)[-1], quote=False)
    author = escape(doc.metadata.get("author", ""))
    style = stylesheet(font or DEFAULT_FONT) + "ol.plain{list-style:none;padding-inline-start:1rem}"
    body = "\n".join(s for _, s in page_sections(found, page_separators))
    return (
        f'<!doctype html>\n<html lang="{main_lang(found, rtl)}" dir="{"rtl" if rtl else "ltr"}">\n<head>\n'
        '<meta charset="utf-8">\n<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f'<meta name="generator" content="KurdPDF {__version__}">\n'
        + (f'<meta name="author" content="{author}">\n' if author else "")
        + f"<title>{title}</title>\n<style>{style}</style>\n</head>\n"
        + f"<body>\n<main>\n{body}\n</main>\n</body>\n</html>\n"
    )
