"""``kurdpdf atlas``: build and list the user's glyph atlas (PRD FR-41 to FR-43)."""

from __future__ import annotations

from pathlib import Path

from ..errors import ConfigError, InputError
from ..glyphs.atlas import SHIPPED_ATLAS, Atlas, build, default_atlas, user_atlas_path
from ..output import Output


def load_atlas(path: str | None) -> Atlas:
    """The atlas named on the command line, else the user's atlas merged with the shipped one."""
    try:
        return Atlas.load(path) if path else default_atlas()
    except ValueError as exc:
        raise InputError(str(exc), "Rebuild it with: kurdpdf atlas build --font <folder>") from None


def run(args, cfg, out: Output) -> int:
    if args.atlas_command == "build":
        return _build(args, cfg, out)
    return _list(args, out)


def _build(args, cfg, out: Output) -> int:
    sources = args.font or cfg.atlas.font_dirs
    if not sources:
        raise ConfigError(
            "no reference fonts given", "Pass --font <folder>, or set [atlas] font_dirs in the config file."
        )
    missing = [s for s in sources if not Path(s).exists()]
    if missing:
        raise InputError(f"font path not found: {missing[0]}")
    target = Path(args.output) if args.output else user_atlas_path()
    base = None
    if target.is_file() and not args.fresh:
        base = load_atlas(str(target))
    before = len(base.fonts) if base else 0
    out.info(f"building atlas from {', '.join(sources)}")
    atlas, problems = build(sources, base)
    for path, problem in problems[: None if args.verbose else 10]:
        out.warn(f"skipped {path.name}: {problem}")
    if len(problems) > 10 and not args.verbose:
        out.warn(f"... {len(problems) - 10} more skipped (--verbose shows all)")
    atlas.save(target)
    out.text(
        f"{target}: {len(atlas.fonts)} fonts (+{len(atlas.fonts) - before}), "
        f"{len(atlas.glyphs)} glyphs, {len(atlas.sequences)} sequences"
    )
    return 0


def _list(args, out: Output) -> int:
    rows = []
    for label, path in (("user", user_atlas_path()), ("shipped", SHIPPED_ATLAS)):
        if not path.is_file():
            rows.append([label, str(path), "-", "-", "-"])
            continue
        atlas = load_atlas(str(path))
        rows.append([label, str(path), len(atlas.fonts), len(atlas.glyphs), len(atlas.sequences)])
    out.records("Atlases", ["atlas", "path", "fonts", "glyphs", "sequences"], rows)
    if args.fonts:
        atlas = default_atlas()
        out.records(
            "Fonts",
            ["id", "family", "version", "path"],
            [[i, f.get("family", ""), f.get("version", ""), f.get("path", "")] for i, f in enumerate(atlas.fonts)],
        )
    return 0
