"""Console output through rich (PRD FR-93): color by default, ``--raw``/``NO_COLOR`` turn it off."""

from __future__ import annotations

import os
import sys
from contextlib import contextmanager

from rich.console import Console
from rich.pretty import Pretty
from rich.progress import BarColumn, MofNCompleteColumn, Progress, TextColumn, TimeElapsedColumn
from rich.table import Table


class Output:
    def __init__(self, *, raw: bool = False, color: bool = True, view: str = "table") -> None:
        self.raw = raw
        self.view = view
        no_color = raw or not color or "NO_COLOR" in os.environ
        self.out = Console(
            no_color=no_color, highlight=not no_color, soft_wrap=raw, force_terminal=False if raw else None
        )
        self.err = Console(stderr=True, no_color=no_color, highlight=False)

    def text(self, value: str) -> None:
        if self.raw:
            sys.stdout.write(value if value.endswith("\n") else value + "\n")
        else:
            self.out.print(value, markup=False)

    def info(self, message: str) -> None:
        if not self.raw:
            self.err.print(message, markup=False, style="dim")

    @contextmanager
    def progress(self, files: int):
        """Progress per file and per page on stderr (FR-101); a no-op under ``--raw`` or off a terminal.

        Yields ``(start_file(name), page(done, total))``.
        """
        if self.raw or not self.err.is_terminal:
            yield (lambda name: None), (lambda done, total: None)
            return
        bar = Progress(
            TextColumn("{task.description}"),
            BarColumn(),
            MofNCompleteColumn(),
            TimeElapsedColumn(),
            console=self.err,
            transient=True,
        )
        overall = bar.add_task("files", total=files) if files > 1 else None
        current: list[int] = []

        def start_file(name: str) -> None:
            if current:
                bar.remove_task(current.pop())
                if overall is not None:
                    bar.advance(overall)
            current.append(bar.add_task(name, total=None))

        def page(done: int, total: int) -> None:
            if current:
                bar.update(current[0], completed=done, total=total)

        with bar:
            yield start_file, page

    def warn(self, message: str) -> None:
        self.err.print(f"warning: {message}", markup=False, style="yellow")

    def error(self, message: str, hint: str = "") -> None:
        self.err.print(f"error: {message}", markup=False, style="bold red")
        if hint:
            self.err.print(f"  fix: {hint}", markup=False)

    def records(self, title: str, columns: list[str], rows: list[list[object]]) -> None:
        """Show rows as a table, plain tab-separated lines (console/raw) or a pretty structure."""
        if self.view == "pprint" and not self.raw:
            self.out.print(Pretty([dict(zip(columns, r, strict=True)) for r in rows]))
            return
        if self.view == "console" or self.raw:
            sys.stdout.write("\t".join(columns) + "\n")
            for r in rows:
                sys.stdout.write("\t".join("" if v is None else str(v) for v in r) + "\n")
            return
        table = Table(title=title, show_lines=False)
        for c in columns:
            table.add_column(c, overflow="fold")
        for r in rows:
            table.add_row(*("" if v is None else str(v) for v in r))
        self.out.print(table)
