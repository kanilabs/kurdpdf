"""``kurdpdf skill``: install the ckb-pdf-to-text skill for AI coding agents.

The skill is a ``SKILL.md`` folder shipped in the wheel (``data/skills``). Claude Code reads
``~/.claude/skills`` (every project) and ``.claude/skills`` (one project); other agents that read
the same folder layout take ``--to``.
"""

from __future__ import annotations

from importlib import resources
from pathlib import Path

from ..errors import OutputError
from ..output import Output

NAME = "ckb-pdf-to-text"


def _source():
    return resources.files("kurdpdf").joinpath("data", "skills", NAME)


def run(args, cfg, out: Output) -> int:
    src = _source()
    if args.skill_command == "show":
        out.text(src.joinpath("SKILL.md").read_text(encoding="utf-8"))
        return 0
    if args.to:
        root = Path(args.to).expanduser()
    elif args.project:
        root = Path(".claude/skills")
    else:
        root = Path.home() / ".claude" / "skills"
    dest = root / NAME
    if dest.exists() and not args.overwrite:
        raise OutputError(f"{dest} already exists", "Use --overwrite to replace it with this version.")
    dest.mkdir(parents=True, exist_ok=True)
    count = 0
    for item in src.iterdir():
        if item.is_file():
            (dest / item.name).write_bytes(item.read_bytes())
            count += 1
    out.info(f"installed {NAME} ({count} file{'s' * (count != 1)}) in {dest}")
    return 0
