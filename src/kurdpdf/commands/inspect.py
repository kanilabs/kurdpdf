"""``kurdpdf inspect``: font census, page methods and warnings without exporting (PRD FR-13, FR-91)."""

from __future__ import annotations

from ..converters import to_json
from ..extract import KurdPDF
from ..output import Output
from . import extractor_options


def run(args, cfg, out: Output) -> int:
    doc = KurdPDF(args.input, args.password, **extractor_options(args, cfg)).extract(pages=args.pages)
    if args.json:
        out.text(to_json(doc, compact=args.compact))
        return 0
    show_all = not (args.fonts or args.pages_view)
    if args.fonts or show_all:
        out.records(
            "Fonts",
            ["xref", "name", "class", "type", "program", "embedded", "tounicode", "glyphs", "used", "evidence"],
            [
                [
                    f.xref,
                    f.name,
                    f.font_class.value,
                    f.type,
                    f.program,
                    f.embedded,
                    f.to_unicode,
                    f.glyph_count,
                    f.glyphs_used,
                    f.evidence,
                ]
                for f in doc.fonts
            ],
        )
    if args.pages_view or show_all:
        out.records(
            "Pages",
            ["page", "method", "glyphs", "images", "coverage", "verification", "warnings"],
            [
                [
                    p.number,
                    p.method.value,
                    p.glyph_count,
                    p.image_count,
                    p.coverage,
                    p.verification,
                    "; ".join(w.code for w in p.warnings),
                ]
                for p in doc.pages
            ],
        )
    if show_all and doc.warnings and not out.raw:
        for w in doc.warnings[: None if args.verbose else 20]:
            out.warn(f"{f'p{w.page}: ' if w.page else ''}{w.message}")
    return 0
