# AI agents

KurdPDF is meant to be used by AI coding agents as well as by people. Three things help them.

## The ckb-pdf-to-text skill

A skill tells an agent how to diagnose a Kurdish PDF (`kurdpdf inspect`), what each font class
means, which command converts it, and how to check the output. It is a plain `SKILL.md` folder
in the [Agent Skills](https://agentskills.io) format, shipped inside the package.

```sh
uv tool install kurdpdf
kurdpdf skill install                    # ~/.claude/skills and ~/.agents/skills, every project
kurdpdf skill install --project          # ./.claude/skills and ./.agents/skills, this project
kurdpdf skill install --agent agents     # only the shared folder
kurdpdf skill install --to ~/.gemini/skills
kurdpdf skill show                       # print it
```

| Agent | Folder it reads | Command |
|---|---|---|
| Claude Code | `~/.claude/skills`, `.claude/skills` | `kurdpdf skill install --agent claude` |
| Codex, Cursor, Gemini CLI, GitHub Copilot, OpenCode and others | `~/.agents/skills`, `.agents/skills` | `kurdpdf skill install --agent agents` |
| Any other agent | its own skills folder | `kurdpdf skill install --to DIR` |

Once installed, ask the agent something like *"get the text out of this Kurdish PDF"* or *"why
does this PDF copy as Latin letters?"* and it picks up the skill by itself. The source is
[`src/kurdpdf/data/skills/ckb-pdf-to-text/SKILL.md`](https://github.com/kanilabs/kurdpdf/blob/main/src/kurdpdf/data/skills/ckb-pdf-to-text/SKILL.md).

## Working on KurdPDF itself

A clone of the repository already carries everything an agent needs:

- [`AGENTS.md`](https://github.com/kanilabs/kurdpdf/blob/main/AGENTS.md): what the project is,
  its status, commands, hard rules, font classes and layout. Codex, Cursor, Copilot, Gemini and
  others read it; `CLAUDE.md` points Claude Code to it.
- `.agents/skills/` and `.claude/skills/`: both skills, ckb-pdf-to-text and kurdpdf-dev (the
  development workflow), so they load in the repository without installing anything.

## llms.txt

[llms.txt](https://kanilabs.github.io/kurdpdf/llms.txt) is a short index of this
documentation in the [llms.txt](https://llmstxt.org) format, for agents and tools that read a
site before they answer questions about it.
