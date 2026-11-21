"""Command implementations. Shared option handling for the commands that extract."""

from __future__ import annotations

from pathlib import Path

from ..errors import ConfigError, InputError
from ..text.orthography import Orthography, parse_rules
from .atlas import load_atlas


def extractor_options(args, cfg) -> dict:
    """KurdPDF keyword arguments from the command line and the config file (flags win)."""
    try:
        rules = parse_rules(cfg.orthography.rules)
    except ValueError as exc:
        raise ConfigError(f"[orthography] rules: {exc}") from None
    try:
        rules = parse_rules(getattr(args, "rules", None), rules)
    except ValueError as exc:
        raise InputError(str(exc)) from None
    enabled = cfg.orthography.enabled and not getattr(args, "no_orthography", False)
    threshold = args.min_verification if args.min_verification is not None else cfg.checks.min_verification
    if not 0 <= threshold <= 1:
        raise InputError(f"--min-verification must be between 0 and 1, not {threshold}")
    lexicon = args.lexicon or cfg.lexicon.path
    if lexicon and not Path(lexicon).is_file():
        raise InputError(f"word list not found: {lexicon}", "Import one with: kurdpdf lexicon import <file>")
    return {
        "max_pages": args.max_pages or cfg.limits.max_pages,
        "max_file_mb": args.max_file_mb or cfg.limits.max_file_mb,
        "atlas": load_atlas(args.atlas),
        "lexicon": lexicon,  # loaded only when a page needs it
        "orthography": Orthography(rules) if enabled else None,
        "min_verification": threshold,
    }
