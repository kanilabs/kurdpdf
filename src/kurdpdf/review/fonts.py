"""Fonts for the Kurdish text of the review dashboard.

The dashboard shows PDF text, suggestions and the reading you type in one Kurdish font, chosen per
device. The presets (Sahel by default, Estedad, Vazirmatn) are served from the laptop's installed
copies (found with fontconfig), so a phone shows them too and nothing is fetched from the internet.
Fonts you add, by a path on the laptop or by sending the file from the page, are copied into the
review folder (``DIR/fonts/``) and served from there to every device. No font is shipped.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import threading
import time
from functools import lru_cache
from pathlib import Path

PRESETS = {"sahel": "Sahel", "estedad": "Estedad", "vazirmatn": "Vazirmatn"}
DEFAULT = "sahel"
MAX_FONT = 20 * 1024 * 1024
EXTENSIONS = {".ttf": "font/ttf", ".otf": "font/otf", ".woff": "font/woff", ".woff2": "font/woff2"}
_MAGIC = {
    b"\x00\x01\x00\x00": ".ttf",
    b"true": ".ttf",
    b"OTTO": ".otf",
    b"wOFF": ".woff",
    b"wOF2": ".woff2",
}
_ID = re.compile(r"[0-9a-f]{16}")
_NAME = re.compile(r"[^\w .\-]+")


def font_type(data: bytes) -> str | None:
    """The extension a font file's first bytes say it is (TrueType, OpenType, WOFF, WOFF2), or None."""
    return _MAGIC.get(data[:4])


@lru_cache(maxsize=8)
def installed(family: str) -> Path | None:
    """The laptop's regular face of ``family`` (fontconfig), preferring a .woff2 beside it."""
    if not shutil.which("fc-match"):
        return None
    try:
        out = subprocess.run(
            ["fc-match", "-f", "%{family}\n%{file}", f"{family}:style=Regular"],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        ).stdout
    except OSError, subprocess.SubprocessError:
        return None
    families, _, file = out.partition("\n")
    if family.lower() not in (f.strip().replace("\\", "").lower() for f in families.split(",")) or not file:
        return None  # fc-match falls back to another family when the font is not installed
    path = Path(file)
    woff2 = path.with_suffix(".woff2")
    for candidate in (woff2, path):
        if candidate.suffix.lower() in EXTENSIONS and candidate.is_file():
            return candidate
    return None


def clean_name(name: str, fallback: str) -> str:
    name = _NAME.sub("", name or "").strip()[:60]
    return name or fallback


class FontStore:
    """Fonts added from the page or by path: files in ``root`` and a list in ``root/fonts.json``."""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.index = self.root / "fonts.json"
        self._lock = threading.Lock()

    def user(self) -> list[dict]:
        try:
            data = json.loads(self.index.read_text(encoding="utf-8"))
        except OSError, ValueError:
            return []
        return [f for f in data if isinstance(f, dict) and _ID.fullmatch(str(f.get("id", "")))]

    def listing(self) -> dict:
        presets = [{"id": k, "name": v, "available": installed(v) is not None} for k, v in PRESETS.items()]
        user = [{"id": f["id"], "name": f["name"], "source": f.get("source", "")} for f in self.user()]
        return {"default": DEFAULT, "presets": presets, "user": user}

    def add(self, data: bytes, name: str, source: str) -> dict:
        if len(data) > MAX_FONT:
            raise ValueError(f"the font is larger than {MAX_FONT // (1024 * 1024)} MB")
        ext = font_type(data)
        if ext is None:
            raise ValueError("not a font file: give a .ttf, .otf, .woff or .woff2 file")
        fid = hashlib.sha256(data).hexdigest()[:16]
        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True)
            fonts = [f for f in self.user() if f["id"] != fid]
            (self.root / f"{fid}{ext}").write_bytes(data)
            entry = {"id": fid, "name": clean_name(name, f"Font {fid[:6]}"), "file": f"{fid}{ext}", "source": source}
            entry["added"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
            fonts.append(entry)
            self._write(fonts)
        return {"id": fid, "name": entry["name"], "source": source}

    def add_path(self, path: str, name: str = "") -> dict:
        """Copy a font file on the laptop into the store (only font files, at most ``MAX_FONT``)."""
        p = Path(path).expanduser()
        if p.suffix.lower() not in EXTENSIONS:
            raise ValueError("give the path of a .ttf, .otf, .woff or .woff2 file")
        try:
            p = p.resolve(strict=True)
            if not p.is_file():
                raise ValueError(f"not a file: {path}")
            if p.stat().st_size > MAX_FONT:
                raise ValueError(f"the font is larger than {MAX_FONT // (1024 * 1024)} MB")
            data = p.read_bytes()
        except OSError:
            raise ValueError(f"cannot read {path}") from None
        return self.add(data, name or p.stem, "path")

    def remove(self, fid: str) -> bool:
        with self._lock:
            fonts = self.user()
            keep = [f for f in fonts if f["id"] != fid]
            if len(keep) == len(fonts):
                return False
            for f in fonts:
                if f["id"] == fid:
                    (self.root / Path(f.get("file", "")).name).unlink(missing_ok=True)
            self._write(keep)
        return True

    def file(self, fid: str) -> tuple[bytes, str] | None:
        """The bytes and media type of a preset or added font, or None."""
        if fid in PRESETS:
            path = installed(PRESETS[fid])
        elif _ID.fullmatch(fid):
            entry = next((f for f in self.user() if f["id"] == fid), None)
            path = self.root / Path(entry["file"]).name if entry and entry.get("file") else None
        else:
            path = None
        if path is None or not path.is_file():
            return None
        return path.read_bytes(), EXTENSIONS.get(path.suffix.lower(), "application/octet-stream")

    def _write(self, fonts: list[dict]) -> None:
        tmp = self.index.with_suffix(".tmp")
        tmp.write_text(json.dumps(fonts, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.index)
