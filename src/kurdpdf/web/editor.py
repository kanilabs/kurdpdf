"""Page editing for the local web page: open PDFs, render pages, and assemble new documents.

The page list lives in the browser: each entry names a page of an opened PDF (a *source*) and the
quarter turns added to it, or a blank page. The server keeps the opened sources in memory and turns
a page list into a PDF, page images or a PDF per page. Nothing is written to disk. PyMuPDF is not
thread-safe, so every call into it holds one lock.
"""

from __future__ import annotations

import io
import secrets
import threading
import zipfile
from collections import OrderedDict
from dataclasses import dataclass, field
from http import HTTPStatus
from pathlib import Path

import pymupdf

from .errors import RequestError

MAX_SOURCES = 32  # PDFs open at once
MAX_PAGES = 10_000  # pages in one page list
DPI_RANGE = (36, 600)
MAX_PIXELS = 120_000_000  # one exported page image (A2 at 600 dpi is about 70 MP)
THUMB_RANGE = (48, 2400)  # rendered width in pixels
BLANK_RANGE = (36, 14_400)  # blank page side in points (PDF's own limit)
IMAGE_FORMATS = {"png": "image/png", "jpg": "image/jpeg"}
ROTATIONS = (0, 90, 180, 270)


@dataclass
class Source:
    id: str
    name: str
    size: int
    doc: pymupdf.Document = field(repr=False)

    def info(self) -> dict:
        pages = [{"w": round(p.rect.width, 2), "h": round(p.rect.height, 2)} for p in self.doc]
        meta = {k: v for k, v in (self.doc.metadata or {}).items() if k in ("title", "author", "subject") and v}
        return {"id": self.id, "name": self.name, "size": self.size, "pages": pages, "metadata": meta}


class Workspace:
    """Opened sources and the documents built from page lists."""

    def __init__(self, max_bytes: int) -> None:
        self.max_bytes = max_bytes  # all open sources together
        self.sources: OrderedDict[str, Source] = OrderedDict()
        self.lock = threading.RLock()

    # -- sources --------------------------------------------------------------------------------

    def open(self, name: str, data: bytes, password: str | None = None) -> dict:
        if not data:
            raise RequestError(HTTPStatus.BAD_REQUEST, "the upload is empty")
        name = Path(name).name or "document.pdf"
        with self.lock:
            if len(self.sources) >= MAX_SOURCES:
                raise RequestError(HTTPStatus.INSUFFICIENT_STORAGE, f"{MAX_SOURCES} PDFs are open; close one first")
            if sum(s.size for s in self.sources.values()) + len(data) > self.max_bytes:
                limit = self.max_bytes // (1024 * 1024)
                raise RequestError(HTTPStatus.INSUFFICIENT_STORAGE, f"open PDFs may hold {limit} MB; close one first")
            try:
                doc = pymupdf.open(stream=data, filetype="pdf")
            except Exception:
                raise RequestError(HTTPStatus.UNPROCESSABLE_ENTITY, f"{name} is not a PDF that can be opened") from None
            if doc.needs_pass and not (password and doc.authenticate(password)):
                doc.close()
                message = "the password is wrong" if password else f"{name} needs a password"
                raise RequestError(HTTPStatus.UNAUTHORIZED, message)
            if doc.page_count == 0:
                doc.close()
                raise RequestError(HTTPStatus.UNPROCESSABLE_ENTITY, f"{name} has no pages")
            source = Source(secrets.token_hex(6), name, len(data), doc)
            self.sources[source.id] = source
            return source.info()

    def list(self) -> list[dict]:
        with self.lock:
            return [s.info() for s in self.sources.values()]

    def close(self, source_id: str) -> None:
        with self.lock:
            source = self.sources.pop(source_id, None)
            if source is None:
                raise RequestError(HTTPStatus.NOT_FOUND, "no such PDF")
            source.doc.close()

    def close_all(self) -> None:
        with self.lock:
            for source in self.sources.values():
                source.doc.close()
            self.sources.clear()

    def _source(self, source_id) -> Source:
        source = self.sources.get(source_id) if isinstance(source_id, str) else None
        if source is None:
            raise RequestError(HTTPStatus.NOT_FOUND, "a page names a PDF that is no longer open; open it again")
        return source

    # -- rendering ------------------------------------------------------------------------------

    def render(self, source_id: str, index: int, width: int, rot: int = 0) -> bytes:
        """Page ``index`` (from 0) of a source as a JPEG ``width`` pixels wide, its own rotation applied
        and then turned ``rot`` degrees clockwise (a multiple of 90)."""
        width = min(max(width, THUMB_RANGE[0]), THUMB_RANGE[1])
        if rot % 90:
            raise RequestError(HTTPStatus.BAD_REQUEST, "rot must be a multiple of 90")
        rot %= 360
        with self.lock:
            doc = self._source(source_id).doc
            if not 0 <= index < doc.page_count:
                raise RequestError(HTTPStatus.NOT_FOUND, "no such page")
            page = doc[index]
            w, h = (page.rect.height, page.rect.width) if rot in (90, 270) else (page.rect.width, page.rect.height)
            zoom = width / max(w, 1)
            if h * zoom > THUMB_RANGE[1] * 2:  # very tall pages: cap the height too
                zoom = THUMB_RANGE[1] * 2 / h
            matrix = pymupdf.Matrix(zoom, zoom).prerotate(rot)
            pix = page.get_pixmap(matrix=matrix, alpha=False, annots=True)
            return pix.tobytes("jpg", jpg_quality=82)

    # -- building -------------------------------------------------------------------------------

    def _check(self, pages) -> list[dict]:
        if not isinstance(pages, list) or not pages:
            raise RequestError(HTTPStatus.BAD_REQUEST, "no pages chosen")
        if len(pages) > MAX_PAGES:
            raise RequestError(HTTPStatus.BAD_REQUEST, f"at most {MAX_PAGES} pages at once")
        out = []
        for ref in pages:
            if not isinstance(ref, dict):
                raise RequestError(HTTPStatus.BAD_REQUEST, "each page must be an object")
            rot = ref.get("rot", 0)
            if rot not in ROTATIONS:
                raise RequestError(HTTPStatus.BAD_REQUEST, "rot must be 0, 90, 180 or 270")
            if ref.get("blank"):
                w, h = ref.get("w"), ref.get("h")
                if not all(isinstance(v, (int, float)) and BLANK_RANGE[0] <= v <= BLANK_RANGE[1] for v in (w, h)):
                    raise RequestError(HTTPStatus.BAD_REQUEST, "a blank page needs w and h in points (36 to 14400)")
                out.append({"blank": True, "w": float(w), "h": float(h), "rot": rot})
                continue
            source = self._source(ref.get("src"))
            index = ref.get("page")
            if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < source.doc.page_count:
                raise RequestError(HTTPStatus.BAD_REQUEST, f"{source.name} has no page {index!r}")
            out.append({"src": source.id, "page": index, "rot": rot})
        return out

    def _build(self, pages: list[dict]) -> pymupdf.Document:
        """A new document with the pages in order; runs of following pages of one source are copied at once."""
        out = pymupdf.open()
        i = 0
        while i < len(pages):
            ref = pages[i]
            if ref.get("blank"):
                out.new_page(width=ref["w"], height=ref["h"])
                i += 1
                continue
            j = i + 1
            while (
                j < len(pages)
                and pages[j].get("src") == ref["src"]
                and pages[j].get("page") == pages[j - 1]["page"] + 1
            ):
                j += 1
            out.insert_pdf(self.sources[ref["src"]].doc, from_page=ref["page"], to_page=pages[j - 1]["page"])
            i = j
        for page, ref in zip(out, pages, strict=True):
            if ref["rot"]:
                page.set_rotation((page.rotation + ref["rot"]) % 360)
        return out

    def pdf(self, pages, metadata: dict | None = None) -> bytes:
        with self.lock:
            refs = self._check(pages)
            out = self._build(refs)
            try:
                if metadata:
                    meta = out.metadata or {}
                    for key in ("title", "author", "subject"):
                        value = metadata.get(key)
                        if isinstance(value, str) and value.strip():
                            meta[key] = value.strip()[:500]
                    out.set_metadata(meta)
                return out.tobytes(garbage=3, deflate=True)
            finally:
                out.close()

    def split(self, pages, stem: str) -> bytes:
        """A ZIP with one PDF per page."""
        with self.lock:
            refs = self._check(pages)
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
                for n, ref in enumerate(refs, 1):
                    out = self._build([ref])
                    try:
                        zf.writestr(f"{stem}-{n:0{len(str(len(refs)))}d}.pdf", out.tobytes(garbage=3, deflate=True))
                    finally:
                        out.close()
            return buf.getvalue()

    def images(self, pages, fmt: str, dpi, stem: str) -> tuple[bytes, str, str]:
        """One image, or a ZIP of images for several pages: (body, content type, file name)."""
        if fmt not in IMAGE_FORMATS:
            raise RequestError(HTTPStatus.BAD_REQUEST, f"image format must be one of {', '.join(IMAGE_FORMATS)}")
        if not isinstance(dpi, int) or isinstance(dpi, bool) or not DPI_RANGE[0] <= dpi <= DPI_RANGE[1]:
            raise RequestError(
                HTTPStatus.BAD_REQUEST, f"dpi must be a whole number from {DPI_RANGE[0]} to {DPI_RANGE[1]}"
            )
        with self.lock:
            refs = self._check(pages)
            out = self._build(refs)
            try:
                for page in out:
                    w, h = page.rect.width * dpi / 72, page.rect.height * dpi / 72
                    if w * h > MAX_PIXELS:
                        raise RequestError(
                            HTTPStatus.BAD_REQUEST,
                            f"page {page.number + 1} would be {w * h / 1e6:.0f} megapixels at {dpi} dpi; "
                            "choose a lower dpi",
                        )

                def encode(page) -> bytes:
                    pix = page.get_pixmap(dpi=dpi, alpha=False, annots=True)
                    return pix.tobytes("png") if fmt == "png" else pix.tobytes("jpg", jpg_quality=90)

                if out.page_count == 1:
                    return encode(out[0]), IMAGE_FORMATS[fmt], f"{stem}.{fmt}"
                buf = io.BytesIO()
                digits = len(str(out.page_count))
                with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
                    for page in out:
                        zf.writestr(f"{stem}-{page.number + 1:0{digits}d}.{fmt}", encode(page))
                return buf.getvalue(), "application/zip", f"{stem}-{fmt}-{dpi}dpi.zip"
            finally:
                out.close()
