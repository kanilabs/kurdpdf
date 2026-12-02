"""``kurdpdf skill``: install the ckb-pdf-to-text skill for AI coding agents.

The skill is an Agent Skills folder (``SKILL.md`` with ``name`` and ``description``) shipped in the
wheel (``data/skills``). Claude Code reads ``.claude/skills``; Codex, Cursor, Gemini CLI, GitHub
Copilot, OpenCode and other agents read the shared ``.agents/skills``. Both live in the home folder
(every project) or in a project; ``--to`` takes any other skills folder.
"""

from __future__ import annotations

from importlib import resources
from pathlib import Path

from ..errors import OutputError
from ..output import Output

NAME = "ckb-pdf-to-text"
AGENT_DIRS = {"claude": ".claude", "agents": ".agents"}  # --agent -> folder holding skills/


def _source():
    return resources.files("kurdpdf").joinpath("data", "skills", NAME)


def roots(agent: str, project: bool, to: str | None) -> list[Path]:
    """The skills folders to install into."""
    if to:
        return [Path(to).expanduser()]
    base = Path(".") if project else Path.home()
    names = AGENT_DIRS.values() if agent == "all" else [AGENT_DIRS[agent]]
    return [base / name / "skills" for name in names]


def run(args, cfg, out: Output) -> int:
    src = _source()
    if args.skill_command == "show":
        out.text(src.joinpath("SKILL.md").read_text(encoding="utf-8"))
        return 0
    dests = [root / NAME for root in roots(args.agent, args.project, args.to)]
    taken = [d for d in dests if d.exists()]
    if taken and not args.overwrite:
        raise OutputError(f"{taken[0]} already exists", "Use --overwrite to replace it with this version.")
    files = [item for item in src.iterdir() if item.is_file()]
    for dest in dests:
        dest.mkdir(parents=True, exist_ok=True)
        for item in files:
            (dest / item.name).write_bytes(item.read_bytes())
        out.info(f"installed {NAME} ({len(files)} file{'s' * (len(files) != 1)}) in {dest}")
    return 0
