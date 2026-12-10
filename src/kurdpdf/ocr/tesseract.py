"""Tesseract through the system binary (FR-61). No Python bindings: the binary and its models are
the user's, found on PATH and in a tessdata folder."""

from __future__ import annotations

import csv
import io
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from PIL import Image

from . import OcrError, OcrWord

INSTALL = (
    "install Tesseract 5 (Debian/Ubuntu: apt install tesseract-ocr; Fedora: dnf install tesseract; "
    "macOS: brew install tesseract; Windows: the UB Mannheim installer) and put a Kurdish or Arabic "
    "model (.traineddata) in a tessdata folder; see `kurdpdf manual`, section OCR"
)
TIMEOUT = 300  # seconds per image
_BIDI_MARKS = dict.fromkeys(map(ord, "\u200e\u200f\u061c\u202a\u202b\u202c\u202d\u202e"))


def find_binary() -> str:
    found = shutil.which("tesseract")
    if not found:
        raise OcrError(f"the tesseract program was not found; {INSTALL}")
    return found


def _call(binary: str, tessdata: Path | None, args: list[str], timeout: float) -> subprocess.CompletedProcess:
    env = dict(os.environ, OMP_THREAD_LIMIT=os.environ.get("OMP_THREAD_LIMIT", "1"))
    cmd = [binary, *(["--tessdata-dir", str(tessdata)] if tessdata is not None else []), *args]
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env, check=False)
    except (OSError, subprocess.SubprocessError) as exc:
        raise OcrError(f"tesseract could not run: {exc}") from exc


def list_languages(tessdata: str | Path | None = None, binary: str | None = None) -> set[str]:
    out = _call(binary or find_binary(), Path(tessdata) if tessdata else None, ["--list-langs"], 30)
    return {line.strip() for line in out.stdout.splitlines()[1:] if line.strip()}


def data_folder(tessdata: str | Path | None = None, binary: str | None = None) -> Path | None:
    """The folder the models are read from: ``tessdata``, else the one Tesseract names in
    ``--list-langs`` (``List of available languages in "/usr/share/.../tessdata/"``)."""
    if tessdata:
        return Path(tessdata)
    out = _call(binary or find_binary(), None, ["--list-langs"], 30)
    found = re.search(r'"([^"]+)"', (out.stdout or "").partition("\n")[0])
    return Path(found.group(1)) if found else None


def model_hashes(folder: Path | None, lang: str) -> str:
    """SHA-256 of each model's ``.traineddata`` (``ckb=…``, ``+`` between models), "" when unknown."""
    import hashlib

    parts = []
    for name in lang.split("+"):
        path = folder / f"{name}.traineddata" if folder else None
        if path is None or not path.is_file():
            return ""
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        parts.append(f"{name}={h.hexdigest()}")
    return "+".join(parts)


class Tesseract:
    """``recognize`` returns words with pixel boxes and confidences, in Tesseract's reading order."""

    name = "tesseract"

    def __init__(self, lang: str, tessdata: str | Path | None = None, binary: str | None = None) -> None:
        self.binary = binary or find_binary()
        self.tessdata = Path(tessdata) if tessdata else None
        if self.tessdata is not None and not self.tessdata.is_dir():
            raise OcrError(f"tessdata folder {self.tessdata} does not exist; {INSTALL}")
        self.version = self._version()
        available = list_languages(self.tessdata, self.binary)
        missing = [part for part in lang.split("+") if part not in available]
        if missing:
            raise OcrError(
                f"Tesseract has no model for {', '.join(missing)} (available: "
                f"{', '.join(sorted(available)) or 'none'}); {INSTALL}"
            )
        self.lang = lang
        self._data: tuple[str, str] | None = None

    @property
    def data(self) -> tuple[str, str]:
        """(tessdata folder, model hashes) for the OCR record, "" for what cannot be found."""
        if self._data is None:
            try:
                folder = data_folder(self.tessdata, self.binary)
                self._data = (str(folder) if folder else "", model_hashes(folder, self.lang))
            except OSError, OcrError, subprocess.SubprocessError:  # a record, never a reason to fail OCR
                self._data = ("", "")
        return self._data

    def _run(self, args: list[str], timeout: float = 30) -> subprocess.CompletedProcess:
        return _call(self.binary, self.tessdata, args, timeout)

    def _version(self) -> str:
        out = self._run(["--version"])
        match = re.search(r"tesseract\s+v?([\d.]+\S*)", out.stdout + out.stderr)
        return match.group(1) if match else "unknown"

    def recognize(self, image: Image.Image, psm: int = 3) -> list[OcrWord]:
        with tempfile.TemporaryDirectory(prefix="kurdpdf-ocr-") as tmp:  # removed also on error (FR-65)
            path = Path(tmp) / "page.png"
            image.save(path)
            out = self._run(
                [str(path), "stdout", "-l", self.lang, "--psm", str(psm), "-c", "tessedit_create_tsv=1"],
                timeout=TIMEOUT,
            )
        if out.returncode != 0:
            raise OcrError(f"tesseract failed: {(out.stderr or '').strip()[:300]}")
        return parse_tsv(out.stdout)


def parse_tsv(tsv: str) -> list[OcrWord]:
    """Words from Tesseract's TSV output. Bidi control marks Tesseract adds are dropped."""
    words = []
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        text = (row.get("text") or "").translate(_BIDI_MARKS).strip()
        if row.get("level") != "5" or not text:
            continue
        x, y, w, h = (int(row[k]) for k in ("left", "top", "width", "height"))
        words.append(
            OcrWord(
                text=text,
                bbox=(x, y, x + w, y + h),
                confidence=max(0.0, min(1.0, float(row["conf"]) / 100)),
                line=(int(row["block_num"]), int(row["par_num"]), int(row["line_num"])),
            )
        )
    return words
