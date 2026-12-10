"""Shared fixtures. PDFs are generated at test time; real PDFs are never committed (PRD FR-110, D-08).

Arabic-script fixtures need a Unicode font with the full Sorani alphabet. It is looked up in
``KURDPDF_TEST_FONT`` (a file) or under ``temp/fonts`` (the local research workspace). Tests that
need it are skipped with a clear reason when it is missing.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import pymupdf
import pytest

ROOT = Path(__file__).resolve().parent.parent
REAL_PDFS = ROOT / "temp-different-pdf-files"
FONT_CANDIDATES = ("NotoSansArabic-Regular.ttf", "NotoNaskhArabic-Regular.ttf", "KGoran.ttf")

SORANI_SAMPLE = "کوردستان وڵاتێکی جوانە و ژمارەی ڕۆژەکان زۆرە"


def pytest_configure(config):
    config.addinivalue_line("markers", "realpdf: uses local real PDFs in temp-different-pdf-files/ (never committed)")


def pytest_collection_modifyitems(config, items):
    if REAL_PDFS.is_dir():
        return
    skip = pytest.mark.skip(reason="real PDFs not present (temp-different-pdf-files/ is local only)")
    for item in items:
        if "realpdf" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(autouse=True)
def _isolated_atlas(tmp_path_factory, monkeypatch):
    """Tests never read or write the developer's own atlas, word list or config, and never use the
    system's Tesseract models unless they ask for them (``ckb_tessdata``)."""
    base = tmp_path_factory.getbasetemp()
    monkeypatch.setenv("KURDPDF_ATLAS", str(base / "no-user-atlas.json.gz"))
    monkeypatch.setenv("KURDPDF_LEXICON", str(base / "no-user-lexicon.tsv.gz"))
    monkeypatch.setenv("KURDPDF_LEXICON_KMR", str(base / "no-user-lexicon-kmr.tsv.gz"))
    (base / "no-tessdata").mkdir(exist_ok=True)
    monkeypatch.setenv("KURDPDF_TESSDATA", str(base / "no-tessdata"))


def _find_font() -> Path | None:
    if env := os.environ.get("KURDPDF_TEST_FONT"):
        p = Path(env)
        return p if p.is_file() else None
    base = ROOT / "temp" / "fonts"
    if not base.is_dir():
        return None
    for name in FONT_CANDIDATES:
        hits = sorted(base.rglob(name))
        if hits:
            return hits[0]
    return None


@pytest.fixture(scope="session")
def sorani_font() -> Path:
    font = _find_font()
    if font is None:
        pytest.skip("no Sorani reference font: set KURDPDF_TEST_FONT or create temp/fonts")
    return font


@pytest.fixture(scope="session")
def ckb_tessdata() -> Path:
    """A tessdata folder with a Central Kurdish model: ``KURDPDF_TEST_TESSDATA`` or temp/ocr/tessdata_best."""
    if shutil.which("tesseract") is None:
        pytest.skip("Tesseract is not installed (apt install tesseract-ocr)")
    folder = Path(os.environ.get("KURDPDF_TEST_TESSDATA") or ROOT / "temp" / "ocr" / "tessdata_best")
    if not any(folder.glob("ckb*.traineddata")):
        pytest.skip("no Central Kurdish Tesseract model: set KURDPDF_TEST_TESSDATA to a folder with ckb*.traineddata")
    return folder


@pytest.fixture
def latin_pdf(tmp_path) -> Path:
    path = tmp_path / "latin.pdf"
    doc = pymupdf.open()
    for text in ("Hello Kurdish world", "Second page"):
        doc.new_page().insert_text((72, 72), text, fontname="helv", fontsize=12)
    doc.save(path)
    return path


@pytest.fixture
def shaped_pdf(tmp_path, sorani_font) -> Path:
    """Sorani text shaped by PyMuPDF/HarfBuzz: subset font, presentation-form text layer (C3)."""
    path = tmp_path / "shaped.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    css = f"@font-face{{font-family:k;src:url({sorani_font.name});}}*{{font-family:k;font-size:16px;}}"
    page.insert_htmlbox(
        pymupdf.Rect(40, 40, 550, 300),
        f'<p dir="rtl">{SORANI_SAMPLE}</p>',
        css=css,
        archive=pymupdf.Archive(str(sorani_font.parent)),
    )
    doc.save(path)
    return path


@pytest.fixture
def unicode_pdf(tmp_path, sorani_font) -> Path:
    """Sorani text written character by character with an embedded font: logical ToUnicode (C1)."""
    path = tmp_path / "unicode.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_font(fontname="k", fontfile=str(sorani_font))
    page.insert_text((72, 100), SORANI_SAMPLE, fontname="k", fontsize=14)
    doc.save(path)
    return path


@pytest.fixture
def scanned_pdf(tmp_path, latin_pdf) -> Path:
    """One page that is only an image of text (C7)."""
    pix = pymupdf.open(latin_pdf)[0].get_pixmap(dpi=72)
    path = tmp_path / "scanned.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_image(page.rect, pixmap=pix)
    doc.save(path)
    return path


@pytest.fixture
def encrypted_pdf(tmp_path) -> Path:
    path = tmp_path / "locked.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "secret", fontname="helv")
    doc.save(path, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="pw123", owner_pw="owner")
    return path
