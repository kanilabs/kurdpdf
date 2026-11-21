"""Exporters. Every converter reads the same :class:`~kurdpdf.model.Document` (PRD FR-72)."""

from __future__ import annotations

import json
from dataclasses import asdict
from enum import Enum

from .. import __version__
from ..model import Document

SCHEMA_VERSION = 1
FORMATS = ("txt", "json")  # md and docx arrive in phase 5


def to_txt(doc: Document, *, page_separators: bool = False, layer: str = "best") -> str:
    """UTF-8 text, no BOM; pages joined by a blank line or a ``--- page N ---`` marker (FR-80)."""
    parts = []
    for page in doc.pages:
        text = page.best_text(layer).rstrip("\n")
        if page_separators:
            parts.append(f"--- page {page.number} ---\n{text}")
        else:
            parts.append(text)
    return ("\n\n" if not page_separators else "\n").join(parts).rstrip("\n") + "\n"


def _plain(obj):
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, dict):
        return {k: _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_plain(v) for v in obj]
    return obj


def to_dict(doc: Document, *, glyphs: bool = False) -> dict:
    data = _plain(asdict(doc))
    if not glyphs:
        for page in data["pages"]:
            page.pop("glyphs", None)
    return {"schema_version": SCHEMA_VERSION, "kurdpdf_version": __version__, "document": data}


def to_json(doc: Document, *, glyphs: bool = False, compact: bool = False) -> str:
    """JSON with all text layers, census and warnings; ``ensure_ascii=False`` (FR-84)."""
    data = to_dict(doc, glyphs=glyphs)
    if compact:
        return json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"
