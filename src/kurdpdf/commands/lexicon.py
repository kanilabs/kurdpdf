"""``kurdpdf lexicon``: import and show the Sorani and Kurmanji word lists (PRD FR-34, FR-54)."""

from __future__ import annotations

from pathlib import Path

from ..errors import InputError
from ..output import Output
from ..text.lexicon import KMR_LEXICON_NAME, import_lexicon, load_lexicon, user_lexicon_path


def run(args, cfg, out: Output) -> int:
    if args.lexicon_command == "import":
        src = Path(args.path)
        output = Path(args.output) if args.output else None
        out.info(f"reading {args.path}")
        dest, count = import_lexicon(src, output, args.lang)
        out.text(f"{dest}: {count} words")
        if args.lang == "ckb" and src.name.lower().endswith(".tar.zst"):
            kmr_dest = output.with_name(KMR_LEXICON_NAME) if output else None
            try:
                kmr, kmr_count = import_lexicon(src, kmr_dest, "kmr")
            except InputError as exc:  # older bundles hold only the Sorani table
                out.info(f"no Kurmanji table: {exc}")
            else:
                out.text(f"{kmr}: {kmr_count} Kurmanji words")
        notice = dest.with_name(dest.name.split(".")[0] + ".NOTICE")
        if notice.is_file():
            out.info(f"licence notice kept in {notice}")
        return 0
    path = Path(args.lexicon or cfg.lexicon.path) if (args.lexicon or cfg.lexicon.path) else user_lexicon_path()
    lexicon = load_lexicon(path) if path.is_file() else load_lexicon(None)
    source = lexicon.source if lexicon.source != "fallback" else f"built-in fallback ({path} not found)"
    kmr_path = user_lexicon_path("kmr")
    kmr = load_lexicon(None, "kmr")
    kmr_source = kmr.source if kmr.source != "fallback" else f"built-in fallback ({kmr_path} not found)"
    out.records(
        "Word lists", ["language", "source", "words"], [["ckb", source, len(lexicon)], ["kmr", kmr_source, len(kmr)]]
    )
    return 0
