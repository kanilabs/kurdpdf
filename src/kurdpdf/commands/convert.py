"""``kurdpdf convert``: extract and export one or more PDFs (PRD FR-85, FR-100)."""

from __future__ import annotations

from pathlib import Path

from ..converters import BINARY, FORMATS, to_docx, to_json, to_markdown, to_txt
from ..errors import InputError, KurdPDFError, OutputError, VerificationError
from ..extract import KurdPDF
from ..output import Output
from . import extractor_options


def expand_inputs(items: list[str], recursive: bool) -> list[Path]:
    """Files, globs already expanded by the shell, and folders (``--recursive`` for subfolders)."""
    out: list[Path] = []
    for item in items:
        p = Path(item)
        if p.is_dir():
            found = p.rglob("*") if recursive else p.glob("*")
            out.extend(sorted(f for f in found if f.is_file() and f.suffix.lower() == ".pdf"))
        else:
            out.append(p)
    return out


def write_outputs(
    doc,
    src: Path,
    formats: list[str],
    out_dir: Path | None,
    *,
    overwrite: bool,
    page_separators: bool,
    compact: bool,
    glyphs: bool,
    layer: str = "best",
    furniture: bool = True,
    docx_font: str | None = None,
) -> list[Path]:
    target = out_dir or src.parent
    target.mkdir(parents=True, exist_ok=True)
    rendered = {}
    for fmt in formats:
        if fmt == "txt":
            rendered["txt"] = to_txt(doc, page_separators=page_separators, layer=layer, furniture=furniture)
        elif fmt == "md":
            rendered["md"] = to_markdown(doc, page_separators=page_separators, layer=layer, furniture=furniture)
        elif fmt == "docx":
            rendered["docx"] = to_docx(doc, layer=layer, furniture=furniture, font=docx_font)
        elif fmt == "json":
            rendered["json"] = to_json(doc, glyphs=glyphs, compact=compact)
    paths = {fmt: target / f"{src.stem}.{fmt}" for fmt in rendered}
    existing = [p for p in paths.values() if p.exists()]
    if existing and not overwrite:
        raise OutputError(f"{existing[0]} already exists")
    for fmt, path in paths.items():
        if fmt in BINARY:
            path.write_bytes(rendered[fmt])
        else:
            path.write_text(rendered[fmt], encoding="utf-8")
    return list(paths.values())


def run(args, cfg, out: Output) -> int:
    formats = args.format or cfg.output.formats
    if "all" in formats:
        formats = list(FORMATS)
    files = expand_inputs(args.inputs, args.recursive)
    if not files:
        raise InputError("no PDF files found", "Pass PDF files or a folder (add --recursive for subfolders).")
    out_dir = Path(args.out) if args.out else (Path(cfg.output.dir) if cfg.output.dir else None)
    options = extractor_options(args, cfg)  # the atlas is loaded once for the whole batch
    strict = args.strict or cfg.checks.strict
    done = warned = 0
    failed: list[tuple[Path, KurdPDFError]] = []
    for src in files:
        out.info(f"converting {src}")
        try:
            doc = KurdPDF(src, args.password, mark_unresolved=args.mark_unresolved, **options).extract(
                keep_glyphs=args.glyphs, pages=args.pages
            )
            written = write_outputs(
                doc,
                src,
                formats,
                out_dir,
                overwrite=args.overwrite or cfg.output.overwrite,
                page_separators=args.page_separators or cfg.output.page_separators,
                compact=args.compact or cfg.output.compact,
                glyphs=args.glyphs,
                layer=args.layer,
                furniture=cfg.output.furniture and not args.no_furniture,
                docx_font=args.docx_font or cfg.output.docx_font,
            )
        except KurdPDFError as exc:
            failed.append((src, exc))
            out.error(str(exc), exc.hint)
            continue
        done += 1
        if doc.warnings:
            warned += 1
            for w in doc.warnings[: 20 if not args.verbose else None]:
                out.warn(f"{src.name}{f' p{w.page}' if w.page else ''}: {w.message}")
        for p in written:
            out.info(f"  wrote {p}")
        low = [
            p.number for p in doc.pages if p.verification is not None and p.verification < options["min_verification"]
        ]
        if strict and low:  # FR-51: the files are written, but the run fails
            exc = VerificationError(
                f"{src}: page(s) {', '.join(map(str, low))} scored below "
                f"{options['min_verification']:.2f} on shape-back verification"
            )
            failed.append((src, exc))
            out.error(str(exc), exc.hint)
            done -= 1
    if len(files) > 1:
        out.info(f"done {done}, with warnings {warned}, failed {len(failed)}")
    if failed:
        return max(e.exit_code for _, e in failed) if len(files) == 1 else 1
    return 0
