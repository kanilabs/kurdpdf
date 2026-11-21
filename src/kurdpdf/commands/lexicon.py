"""``kurdpdf lexicon``: import and show the Sorani word list (PRD FR-34, FR-54)."""

from __future__ import annotations

from pathlib import Path

from ..output import Output
from ..text.lexicon import import_lexicon, load_lexicon, user_lexicon_path


def run(args, cfg, out: Output) -> int:
    if args.lexicon_command == "import":
        out.info(f"reading {args.path}")
        dest, count = import_lexicon(Path(args.path), Path(args.output) if args.output else None)
        out.text(f"{dest}: {count} words")
        notice = dest.with_name(dest.name.split(".")[0] + ".NOTICE")
        if notice.is_file():
            out.info(f"licence notice kept in {notice}")
        return 0
    path = Path(args.lexicon or cfg.lexicon.path) if (args.lexicon or cfg.lexicon.path) else user_lexicon_path()
    lexicon = load_lexicon(path) if path.is_file() else load_lexicon(None)
    source = lexicon.source if lexicon.source != "fallback" else f"built-in fallback ({path} not found)"
    out.records("Word list", ["source", "words"], [[source, len(lexicon)]])
    return 0
