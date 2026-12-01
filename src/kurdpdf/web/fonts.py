"""Fonts for the local web page, served from the computer's installed fonts.

The page draws Latin text in one font (Manrope by default) and Arabic-script text in another
(Sahel by default; Vazirmatn and Estedad are presets too). It can also use any font installed on
the computer: the server lists the families fontconfig knows (those that cover Arabic for the
right-to-left font) and serves the regular face of a listed family. Fonts a viewer loads from a
file never reach the server; the page keeps them in the browser. Nothing is fetched from the
internet and no font is shipped.
"""

from __future__ import annotations

import shutil
import subprocess
from functools import lru_cache
from pathlib import Path

from ..review.fonts import EXTENSIONS, installed

PRESETS = {
    "rtl": {"sahel": "Sahel", "vazirmatn": "Vazirmatn", "estedad": "Estedad"},
    "ltr": {"manrope": "Manrope"},
}
DEFAULTS = {"rtl": "sahel", "ltr": "manrope"}
LANGS = {"rtl": "ar", "ltr": "en"}
MAX_FAMILIES = 600


@lru_cache(maxsize=2)
def families(side: str) -> tuple[str, ...]:
    """Installed font families that cover Arabic (``rtl``) or English (``ltr``), sorted by name."""
    if side not in LANGS or not shutil.which("fc-list"):
        return ()
    try:
        out = subprocess.run(
            ["fc-list", "--format", "%{family[0]}\n", f":lang={LANGS[side]}"],
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        ).stdout
    except OSError, subprocess.SubprocessError:
        return ()
    names = {line.strip().replace("\\", "") for line in out.splitlines()}
    return tuple(sorted((n for n in names if n and not n.startswith(".")), key=str.casefold)[:MAX_FAMILIES])


def listing() -> dict:
    out: dict = {}
    for side, presets in PRESETS.items():
        out[side] = {
            "default": DEFAULTS[side],
            "presets": [{"id": k, "name": v, "available": installed(v) is not None} for k, v in presets.items()],
            "system": list(families(side)),
        }
    return out


def font_file(kind: str, value: str) -> tuple[bytes, str] | None:
    """Bytes and media type of a preset (``kind`` ``preset``, value its id) or of an installed
    family the listing names (``kind`` ``system``, value the family), else None."""
    if kind == "preset":
        name = next((p[value] for p in PRESETS.values() if value in p), None)
    elif kind == "system" and (value in families("rtl") or value in families("ltr")):
        name = value
    else:
        name = None
    path: Path | None = installed(name) if name else None
    if path is None or not path.is_file():
        return None
    return path.read_bytes(), EXTENSIONS.get(path.suffix.lower(), "application/octet-stream")
