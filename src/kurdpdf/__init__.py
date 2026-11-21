"""KurdPDF: convert Central Kurdish (Sorani, ckb) PDF text to TXT, Markdown, DOCX and JSON.

Glyphs are identified by their outlines through HarfBuzz instead of trusting the PDF's
ToUnicode map, which is often missing or wrong in Kurdish PDFs.
"""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("kurdpdf")
except PackageNotFoundError:  # running from a source tree without installation
    __version__ = "0.0.0"

from .errors import KurdPDFError  # noqa: E402
from .extract import KurdPDF  # noqa: E402
from .model import Document, FontClass, FontInfo, Page, PageMethod  # noqa: E402

__all__ = ["Document", "FontClass", "FontInfo", "KurdPDF", "KurdPDFError", "Page", "PageMethod", "__version__"]
