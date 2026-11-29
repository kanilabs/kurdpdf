"""Human review of glyphs KurdPDF could not read.

``kurdpdf review scan`` records every unresolved glyph (and every glyph only the word list guessed)
with its outline, font, file, page, line context, a cropped render and suggestions. ``kurdpdf
review serve`` opens a local dashboard to give each outline its character. Decisions go to an
append-only log and to ``labels.json``, which ``--review-labels`` feeds back into resolution.
"""

from .store import ReviewStore, load_labels

__all__ = ["ReviewStore", "load_labels"]
