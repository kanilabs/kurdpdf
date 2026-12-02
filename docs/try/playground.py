"""KurdPDF in the browser: the functions the playground's worker calls inside Pyodide.

Everything happens in the visitor's browser; the PDF is written to Pyodide's in-memory file
system and never sent anywhere. OCR needs the Tesseract binary, so it is off here.
"""

from __future__ import annotations

import json
from pathlib import Path

import pymupdf

from kurdpdf import KurdPDF, KurdPDFError, __version__
from kurdpdf.converters import BINARY, FORMATS, export
from kurdpdf.errors import PasswordError
from kurdpdf.text.brackets import swap_document
from kurdpdf.text.lexicon import import_lexicon

PDF = Path("/tmp/input.pdf")
LEXICON = Path("/tmp/lexicon-ckb.tsv.gz")
_state: dict = {"doc": None, "lexicon": None}


def _error(exc: Exception) -> str:
    hint = getattr(exc, "hint", "")
    if isinstance(exc, PasswordError):
        hint = "Type the PDF's password and convert again."
    return json.dumps({"error": str(exc), "hint": hint, "password": isinstance(exc, PasswordError)})


def open_pdf(password: str = "") -> str:
    """Page count and metadata of the PDF the worker wrote to ``PDF``."""
    try:
        with pymupdf.open(PDF) as doc:
            if doc.needs_pass and not doc.authenticate(password):
                raise PasswordError("this PDF is protected by a password" if not password else "wrong password")
            return json.dumps({"pages": doc.page_count, "title": doc.metadata.get("title") or ""})
    except KurdPDFError as exc:
        return _error(exc)
    except Exception as exc:  # noqa: BLE001 - shown to the visitor as text
        return json.dumps({"error": f"cannot open this file: {exc}", "hint": "Check that it is a PDF."})


def set_wordlist(path: str) -> str:
    """Import a word list the visitor chose (any format ``kurdpdf lexicon import`` reads)."""
    try:
        _, count = import_lexicon(Path(path), LEXICON)
    except KurdPDFError as exc:
        return _error(exc)
    _state["lexicon"] = str(LEXICON)
    return json.dumps({"words": count})


def clear_wordlist() -> None:
    _state["lexicon"] = None


def convert(pages: list[int] | None, password: str, language: str, tables: bool, orthography: bool, progress) -> str:
    """Extract the chosen pages; returns the per-page text and notes as JSON."""
    _state["doc"] = None
    try:
        kp = KurdPDF(
            PDF,
            password or None,
            ocr="never",
            language=language,
            tables=tables,
            orthography=orthography,
            lexicon=_state["lexicon"],
        )
        doc = kp.extract(pages=pages or None, progress=lambda done, total: progress(done, total))
    except KurdPDFError as exc:
        return _error(exc)
    _state["doc"] = doc
    classes: dict[str, str] = {}
    for f in doc.fonts:
        if f.font_class not in ("unused",):
            classes.setdefault(f.name, str(f.font_class))
    return json.dumps(
        {
            "version": __version__,
            "fonts": [{"name": n, "class": c} for n, c in classes.items()],
            "warnings": [{"code": w.code, "message": w.message} for w in doc.warnings],
            "pages": [
                {
                    "number": p.number,
                    "method": str(p.method),
                    "text": p.best_text(),
                    "resolved": p.best_text("resolved"),
                    "coverage": p.coverage,
                    "warnings": [{"code": w.code, "message": w.message} for w in p.warnings],
                }
                for p in doc.pages
            ],
        },
        ensure_ascii=False,
    )


def _doc(swap: bool):
    doc = _state["doc"]
    if doc is None:
        raise ValueError("convert a PDF first")
    return swap_document(doc) if swap else doc


def texts(swap: bool) -> str:
    """Each page's two text layers, with brackets turned round in right-to-left lines when ``swap``."""
    pages = _doc(swap).pages
    return json.dumps([{"text": p.best_text(), "resolved": p.best_text("resolved")} for p in pages], ensure_ascii=False)


def save(fmt: str, layer: str, furniture: bool, separators: bool, swap: bool):
    """The last result in one of KurdPDF's formats: bytes for DOCX, ODT and EPUB, else UTF-8 text."""
    if fmt not in FORMATS:
        raise ValueError(f"unknown format {fmt!r}")
    out = export(_doc(swap), fmt, layer=layer, furniture=furniture, page_separators=separators)
    return out if fmt in BINARY else out.encode("utf-8")
