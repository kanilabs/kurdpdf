"""Open and validate a PDF with PyMuPDF (PRD FR-55 to FR-58)."""

from __future__ import annotations

from pathlib import Path

import pymupdf

from ..errors import (
    CorruptPDFError,
    EmptyDocumentError,
    EncryptionError,
    InputError,
    LimitError,
    NotAPDFError,
    PasswordError,
)

pymupdf.TOOLS.mupdf_display_errors(False)
pymupdf.TOOLS.mupdf_display_warnings(False)
if hasattr(pymupdf, "no_recommend_layout"):  # find_tables prints an advert to stdout otherwise
    pymupdf.no_recommend_layout()

HEADER_WINDOW = 1024  # the PDF header may follow some leading junk


def open_pdf(
    path: str | Path,
    password: str | None = None,
    *,
    max_file_mb: float | None = None,
    max_pages: int | None = None,
) -> pymupdf.Document:
    """Open ``path`` and check it is a usable PDF. Raises an :class:`InputError` subclass."""
    p = Path(path)
    if not p.exists():
        raise InputError(f"{p}: file not found", "Check the path.")
    if not p.is_file():
        raise InputError(f"{p}: not a file", "Pass a PDF file, or a folder with --recursive.")
    size = p.stat().st_size
    if max_file_mb is not None and size > max_file_mb * 1024 * 1024:
        raise LimitError(f"{p}: {size / 1024 / 1024:.1f} MB is over the {max_file_mb} MB limit")
    with p.open("rb") as fh:
        head = fh.read(HEADER_WINDOW)
    if b"%PDF-" not in head:
        raise NotAPDFError(f"{p}: not a PDF file (no %PDF header)")

    try:
        doc = pymupdf.open(p, filetype="pdf")
    except Exception as exc:  # PyMuPDF raises several types for damaged files
        raise CorruptPDFError(f"{p}: cannot be opened ({exc.__class__.__name__})") from exc

    if doc.needs_pass:
        if not password:
            doc.close()
            raise PasswordError(f"{p}: the PDF is password protected")
        if not doc.authenticate(password):
            doc.close()
            raise PasswordError(f"{p}: wrong password")
    elif doc.is_encrypted:
        doc.close()
        raise EncryptionError(f"{p}: unsupported encryption")

    if doc.page_count == 0:
        doc.close()
        raise EmptyDocumentError(f"{p}: the PDF has no pages")
    if max_pages is not None and doc.page_count > max_pages:
        count = doc.page_count
        doc.close()
        raise LimitError(f"{p}: {count} pages is over the {max_pages}-page limit")
    return doc
