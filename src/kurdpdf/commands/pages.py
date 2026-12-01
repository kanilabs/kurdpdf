"""``kurdpdf pages``: show, extract, split, merge, rotate, delete and render PDF pages.

Page work goes through PyMuPDF (``insert_pdf``, ``set_rotation``, ``get_pixmap``); the input file
is never changed. ``extract`` and ``split`` can also convert what they write (``--format``), which
runs the ordinary ``convert`` command on the new files.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pymupdf

from ..errors import InputError, OutputError
from ..output import Output
from ..pdf.document import open_pdf

IMAGE_FORMATS = ("png", "jpg")
MIN_DPI, MAX_DPI = 36, 600
MAX_PIXELS = 40_000_000  # one rendered page


def _open(path: str, args, cfg) -> pymupdf.Document:
    return open_pdf(
        path,
        getattr(args, "password", None),
        max_file_mb=getattr(args, "max_file_mb", None) or cfg.limits.max_file_mb,
        max_pages=getattr(args, "max_pages", None) or cfg.limits.max_pages,
    )


def _check_pages(pages: list[int] | None, count: int, src) -> list[int]:
    """0-based indexes of 1-based ``pages`` (all pages when None), in the order given."""
    if not pages:
        return list(range(count))
    over = [p for p in pages if p > count]
    if over:
        raise InputError(f"{src}: page {over[0]} does not exist (the PDF has {count} pages)", "Check --pages.")
    return [p - 1 for p in pages]


def _target(path: Path, src: Path, overwrite: bool) -> Path:
    if path.resolve() == src.resolve():
        raise OutputError(f"{path}: would replace the input PDF", "Write to another file with --output.")
    if path.exists() and not overwrite:
        raise OutputError(f"{path} already exists", "Use --overwrite, or choose another --output.")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _span(indexes: list[int]) -> str:
    """``1-5`` for consecutive pages, else ``1_3_7`` (shortened)."""
    pages = [i + 1 for i in indexes]
    if pages == list(range(pages[0], pages[-1] + 1)):
        return str(pages[0]) if len(pages) == 1 else f"{pages[0]}-{pages[-1]}"
    text = "_".join(map(str, pages[:6]))
    return text + ("_more" if len(pages) > 6 else "")


def _save(doc: pymupdf.Document, path: Path) -> None:
    doc.save(path, garbage=3, deflate=True)


def _copy(src_doc: pymupdf.Document, indexes: list[int]) -> pymupdf.Document:
    out = pymupdf.open()
    for i in indexes:
        out.insert_pdf(src_doc, from_page=i, to_page=i)
    return out


def _convert(paths: list[Path], args, out: Output) -> int:
    """Convert written PDFs with the ``convert`` command and the options given to ``pages``."""
    if not getattr(args, "format", None) or not paths:
        return 0
    from ..cli import build_parser
    from . import convert

    argv = ["convert", *map(str, paths), "--format", ",".join(args.format)]
    if args.text_out:
        argv += ["--out", args.text_out]
    if args.overwrite:
        argv.append("--overwrite")
    if args.ocr:
        argv += ["--ocr", args.ocr]
    if args.font:
        argv += ["--font", args.font]
    if args.layer:
        argv += ["--layer", args.layer]
    conv_args = build_parser().parse_args(argv)
    conv_args.password = None  # the written PDFs are not protected
    return convert.run(conv_args, args.cfg, out)


def info(args, cfg, out: Output) -> int:
    doc = _open(args.input, args, cfg)
    with doc:
        meta = doc.metadata or {}
        rows = []
        for page in doc:
            r = page.rect
            rows.append(
                [
                    page.number + 1,
                    f"{r.width:.0f} × {r.height:.0f}",
                    f"{r.width / 72 * 25.4:.0f} × {r.height / 72 * 25.4:.0f}",
                    page.rotation,
                    len(page.get_images(full=False)),
                    "yes" if page.get_text("text").strip() else "no",
                ]
            )
        out.info(
            f"{args.input}: {doc.page_count} pages; title {meta.get('title') or '-'}; "
            f"producer {meta.get('producer') or '-'}"
        )
        out.records("Pages", ["page", "size (pt)", "size (mm)", "turned", "images", "text layer"], rows)
    return 0


def extract(args, cfg, out: Output) -> int:
    src = Path(args.input)
    doc = _open(args.input, args, cfg)
    with doc:
        indexes = _check_pages(args.pages, doc.page_count, src)
        path = Path(args.output) if args.output else src.with_name(f"{src.stem}-pages-{_span(indexes)}.pdf")
        _target(path, src, args.overwrite)
        with _copy(doc, indexes) as part:
            _save(part, path)
    out.info(f"wrote {path} ({len(indexes)} pages)")
    return _convert([path], args, out)


def split(args, cfg, out: Output) -> int:
    src = Path(args.input)
    doc = _open(args.input, args, cfg)
    with doc:
        indexes = _check_pages(args.pages, doc.page_count, src)
        if args.at:
            cuts = sorted({p - 1 for p in args.at if 1 < p <= doc.page_count})
            groups, start = [], 0
            for cut in [*cuts, doc.page_count]:
                groups.append([i for i in indexes if start <= i < cut])
                start = cut
        else:
            groups = [indexes[i : i + args.every] for i in range(0, len(indexes), args.every)]
        groups = [g for g in groups if g]
        folder = Path(args.out) if args.out else src.parent
        written = []
        for group in groups:
            path = _target(folder / f"{src.stem}-{_span(group)}.pdf", src, args.overwrite)
            with _copy(doc, group) as part:
                _save(part, path)
            written.append(path)
    out.info(f"wrote {len(written)} files to {folder}")
    return _convert(written, args, out)


def _merge_item(item: str) -> tuple[str, list[int] | None]:
    """``book.pdf`` or ``book.pdf:1-3,7`` (a colon then a page list)."""
    from ..cli import _pages

    path, sep, pages = item.rpartition(":")
    if sep and path and pages and all(c.isdigit() or c in ",-" for c in pages):
        return path, _pages(pages)
    return item, None


def merge(args, cfg, out: Output) -> int:
    path = Path(args.output)
    items = [_merge_item(i) for i in args.inputs]
    for name, _ in items:
        if Path(name).resolve() == path.resolve():
            raise OutputError(f"{path}: would replace an input PDF", "Write to another file with --output.")
    _target(path, Path(items[0][0]), args.overwrite)
    total = 0
    with pymupdf.open() as merged:
        for name, pages in items:
            with _open(name, args, cfg) as doc:
                for i in _check_pages(pages, doc.page_count, name):
                    merged.insert_pdf(doc, from_page=i, to_page=i)
                    total += 1
        _save(merged, path)
    out.info(f"wrote {path} ({total} pages from {len(items)} files)")
    return 0


def rotate(args, cfg, out: Output) -> int:
    src = Path(args.input)
    doc = _open(args.input, args, cfg)
    with doc:
        indexes = _check_pages(args.pages, doc.page_count, src)
        path = _target(
            Path(args.output) if args.output else src.with_name(f"{src.stem}-turned.pdf"), src, args.overwrite
        )
        for i in indexes:
            page = doc[i]
            page.set_rotation((page.rotation + args.angle) % 360)
        _save(doc, path)
    out.info(f"wrote {path} ({len(indexes)} pages turned by {args.angle}°)")
    return 0


def delete(args, cfg, out: Output) -> int:
    src = Path(args.input)
    doc = _open(args.input, args, cfg)
    with doc:
        drop = set(_check_pages(args.pages, doc.page_count, src))
        keep = [i for i in range(doc.page_count) if i not in drop]
        if not keep:
            raise InputError(f"{src}: --pages names every page", "Leave at least one page.")
        path = _target(
            Path(args.output) if args.output else src.with_name(f"{src.stem}-edited.pdf"), src, args.overwrite
        )
        with _copy(doc, keep) as part:
            _save(part, path)
    out.info(f"wrote {path} ({len(drop)} removed, {len(keep)} kept)")
    return 0


def images(args, cfg, out: Output) -> int:
    src = Path(args.input)
    if not MIN_DPI <= args.dpi <= MAX_DPI:
        raise InputError(f"--dpi {args.dpi} is outside {MIN_DPI}–{MAX_DPI}", "Use e.g. --dpi 150.")
    doc = _open(args.input, args, cfg)
    folder = Path(args.out) if args.out else src.parent
    with doc:
        indexes = _check_pages(args.pages, doc.page_count, src)
        zoom = args.dpi / 72
        width = len(str(doc.page_count))
        for i in indexes:
            page = doc[i]
            r = page.rect
            if r.width * zoom * r.height * zoom > MAX_PIXELS:
                raise InputError(f"{src}: page {i + 1} at {args.dpi} dpi is too large", "Use a lower --dpi.")
            path = _target(folder / f"{src.stem}-{i + 1:0{width}d}.{args.image_format}", src, args.overwrite)
            pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
            if args.image_format == "jpg":
                pix.save(path, jpg_quality=90)
            else:
                pix.save(path)
    out.info(f"wrote {len(indexes)} {args.image_format.upper()} images to {folder} at {args.dpi} dpi")
    return 0


ACTIONS = {
    "info": info,
    "extract": extract,
    "split": split,
    "merge": merge,
    "rotate": rotate,
    "delete": delete,
    "images": images,
}


def run(args, cfg, out: Output) -> int:
    args.cfg = cfg
    if getattr(args, "every", None) is not None and args.every < 1:
        raise argparse.ArgumentTypeError("--every must be at least 1")
    return ACTIONS[args.pages_command](args, cfg, out)
