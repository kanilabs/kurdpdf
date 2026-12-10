"""Command implementations. Shared option handling for the commands that extract."""

from __future__ import annotations

from pathlib import Path

from ..errors import ConfigError, InputError
from ..ocr.preprocess import parse_chains
from ..text.language import parse_language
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
    try:
        parse_language(cfg.orthography.language)
    except ValueError as exc:
        raise ConfigError(f"[orthography] language: {exc}") from None
    try:
        language = parse_language(getattr(args, "language", None) or cfg.orthography.language)
    except ValueError as exc:
        raise InputError(str(exc)) from None
    threshold = args.min_verification if args.min_verification is not None else cfg.checks.min_verification
    if not 0 <= threshold <= 1:
        raise InputError(f"--min-verification must be between 0 and 1, not {threshold}")
    known = getattr(args, "min_known_words", None)
    known = known if known is not None else cfg.checks.min_known_words
    if not 0 <= known <= 1:
        raise InputError(f"--min-known-words must be between 0 and 1, not {known}")
    coverage = getattr(args, "min_coverage", None)
    coverage = coverage if coverage is not None else cfg.checks.min_coverage
    if not 0 <= coverage <= 1:
        raise InputError(f"--min-coverage must be between 0 and 1, not {coverage}")
    ocr = getattr(args, "ocr", None) or (cfg.ocr.mode if getattr(args, "command", None) != "inspect" else "never")
    if ocr not in ("auto", "always", "never"):
        raise ConfigError(f"[ocr] mode must be auto, always or never, not {ocr!r}")
    preprocess = getattr(args, "ocr_preprocess", None) or cfg.ocr.preprocess
    try:
        parse_chains(preprocess)
    except ValueError as exc:
        raise InputError(str(exc)) from None
    tessdata = getattr(args, "tessdata", None) or cfg.ocr.tessdata
    if tessdata and not Path(tessdata).expanduser().is_dir():
        raise InputError(f"tessdata folder not found: {tessdata}")
    lexicon = args.lexicon or cfg.lexicon.path
    if lexicon and not Path(lexicon).is_file():
        raise InputError(f"word list not found: {lexicon}", "Import one with: kurdpdf lexicon import <file>")
    kmr_lexicon = cfg.lexicon.kmr_path
    if kmr_lexicon and not Path(kmr_lexicon).is_file():
        raise ConfigError(f"[lexicon] kmr_path: word list not found: {kmr_lexicon}")
    review = getattr(args, "review_labels", None)
    if review and not Path(review).exists():
        raise InputError(f"review labels not found: {review}", "Make them with: kurdpdf review serve")
    return {
        "review_labels": review or None,
        "max_pages": args.max_pages or cfg.limits.max_pages,
        "max_file_mb": args.max_file_mb or cfg.limits.max_file_mb,
        "atlas": load_atlas(args.atlas),
        "lexicon": lexicon,  # loaded only when a page needs it
        "orthography": Orthography(rules) if enabled else None,
        "kmr_lexicon": kmr_lexicon,
        "min_verification": threshold,
        "min_known_words": known,
        "min_coverage": coverage,
        "ocr": ocr,
        "ocr_lang": getattr(args, "ocr_lang", None) or cfg.ocr.lang,
        "tessdata": Path(tessdata).expanduser() if tessdata else None,
        "ocr_preprocess": preprocess,
        "tables": not getattr(args, "no_tables", False),
        "language": language,
    }
