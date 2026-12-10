"""``kurdpdf convert``: extract and export one or more PDFs (PRD FR-85, FR-100)."""

from __future__ import annotations

import glob
import traceback
from pathlib import Path

from ..converters import BINARY, FORMATS, export
from ..errors import InputError, KurdPDFError, OutputError, VerificationError
from ..extract import KurdPDF
from ..output import Output
from . import extractor_options


def expand_inputs(items: list[str], recursive: bool) -> list[Path]:
    """Files, folders (``--recursive`` for subfolders) and globs the shell did not expand (``"books/*.pdf"``)."""
    out: list[Path] = []
    for item in items:
        p = Path(item)
        if not p.exists() and glob.has_magic(item):
            out.extend(
                sorted(
                    Path(f) for f in glob.glob(item, recursive=True) if Path(f).is_file() and f.lower().endswith(".pdf")
                )
            )
        elif p.is_dir():
            found = p.rglob("*") if recursive else p.glob("*")
            out.extend(sorted(f for f in found if f.is_file() and f.suffix.lower() == ".pdf"))
        else:
            out.append(p)
    seen: set[Path] = set()  # a file named twice (or by a folder and a glob) is converted once
    return [p for p in out if not (p.resolve() in seen or seen.add(p.resolve()))]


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
    rendered = {
        fmt: export(
            doc,
            fmt,
            page_separators=page_separators,
            layer=layer,
            furniture=furniture,
            font=docx_font,
            glyphs=glyphs,
            compact=compact,
        )
        for fmt in dict.fromkeys(formats)
    }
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
    targets: dict[Path, Path] = {}  # output stem -> the input that claimed it in this run
    with out.progress(len(files)) as (start_file, page_done):
        for src in files:
            start_file(src.name)
            ok = _convert_one(src, args, cfg, out, options, formats, out_dir, strict, targets, failed, page_done)
            done += ok is not None
            warned += bool(ok)
    if len(files) > 1:
        out.info(f"done {done}, with warnings {warned}, failed {len(failed)}")
    if failed:
        return max(e.exit_code for _, e in failed) if len(files) == 1 else 1
    return 0


def _convert_one(src, args, cfg, out, options, formats, out_dir, strict, targets, failed, page_done) -> bool | None:
    """Convert one file of the batch. Returns None when it failed, else whether it had warnings."""
    out.info(f"converting {src}")
    stem = (out_dir or src.parent) / src.stem
    try:
        if stem in targets and targets[stem] != src:
            raise OutputError(
                f"{src}: output name {src.stem!r} is already used by {targets[stem]} in this run",
                "Convert the files into different --out folders, or rename one.",
            )
        targets[stem] = src
        doc = KurdPDF(src, args.password, mark_unresolved=args.mark_unresolved, **options).extract(
            keep_glyphs=args.glyphs, pages=args.pages, progress=page_done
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
            docx_font=args.docx_font or cfg.output.docx_font or None,
        )
    except KurdPDFError as exc:
        failed.append((src, exc))
        out.error(str(exc), exc.hint)
        return None
    except Exception as exc:  # FR-103: a bug or a malformed file stops this file, not the batch
        err = KurdPDFError(
            f"{src}: unexpected error: {type(exc).__name__}: {exc}",
            "Run with --verbose for details and report it with the inspect output.",
        )
        failed.append((src, err))
        out.error(str(err), err.hint)
        if args.verbose:
            out.err.print(traceback.format_exc(), markup=False, highlight=False)
        return None
    for w in doc.warnings[: 20 if not args.verbose else None]:
        out.warn(f"{src.name}{f' p{w.page}' if w.page else ''}: {w.message}")
    for p in written:
        out.info(f"  wrote {p}")
    low = [p.number for p in doc.pages if p.verification is not None and p.verification < options["min_verification"]]
    # silent corruption: Latin letters changed in trusted fonts, or too few words any list knows
    suspect = {
        code: [p.number for p in doc.pages if any(w.code == code for w in p.warnings)]
        for code in ("latin-mismatch", "low-known-words")
    }
    if strict and (low or any(suspect.values())):  # FR-51: the files are written, but the run fails
        reasons = []
        if low:
            reasons.append(
                f"page(s) {', '.join(map(str, low))} scored below "
                f"{options['min_verification']:.2f} on shape-back verification"
            )
        if suspect["latin-mismatch"]:
            pages = ", ".join(map(str, suspect["latin-mismatch"]))
            reasons.append(f"page(s) {pages} changed Latin text the PDF reports")
        if suspect["low-known-words"]:
            pages = ", ".join(map(str, suspect["low-known-words"]))
            reasons.append(
                f"page(s) {pages} have under {options.get('min_known_words', 0.5):.0%} words the word lists know"
            )
        exc = VerificationError(f"{src}: {'; '.join(reasons)}")
        failed.append((src, exc))
        out.error(str(exc), exc.hint)
        return None
    return bool(doc.warnings)
