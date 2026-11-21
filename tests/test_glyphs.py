import pymupdf
import pytest

from kurdpdf.glyphs.faces import FontLoadError, cff_glyph_count, load_face
from kurdpdf.glyphs.fingerprint import FingerprintCache, outline_fingerprint


def fingerprints(loaded):
    return {outline_fingerprint(loaded.font, g, loaded.upem) for g in range(loaded.glyph_count)} - {None}


def test_load_errors():
    with pytest.raises(FontLoadError):
        load_face(None)
    with pytest.raises(FontLoadError):
        load_face(b"not a font program at all", "pfa")
    with pytest.raises(FontLoadError):
        cff_glyph_count(b"\x01\x00\x04")


def test_fingerprint_is_deterministic(sorani_font):
    a = load_face(sorani_font.read_bytes())
    b = load_face(sorani_font.read_bytes())
    gid = a.font.get_nominal_glyph(ord("ڵ"))
    assert gid
    fp = outline_fingerprint(a.font, gid, a.upem)
    assert fp and fp == outline_fingerprint(b.font, gid, b.upem)
    assert outline_fingerprint(a.font, a.font.get_nominal_glyph(ord(" ")), a.upem) is None
    assert outline_fingerprint(a.font, -1, a.upem) is None


def test_subset_fingerprints_match_full_font(shaped_pdf, sorani_font):
    """FR-22: a glyph keeps its fingerprint after the font is embedded (and possibly subset) in a PDF."""
    full = fingerprints(load_face(sorani_font.read_bytes()))
    doc = pymupdf.open(shaped_pdf)
    checked = 0
    for entry in doc[0].get_fonts(full=True):
        _n, ext, _t, data = doc.extract_font(entry[0])
        if not data:
            continue
        sub = fingerprints(load_face(data, ext))
        if sub & full:
            assert sub <= full
            checked += 1
    assert checked


def test_cache_draws_once(sorani_font):
    loaded = load_face(sorani_font.read_bytes())
    cache = FingerprintCache()
    gid = loaded.font.get_nominal_glyph(ord("ک"))
    assert cache.get("k", loaded.font, gid, loaded.upem) == cache.get("k", loaded.font, gid, loaded.upem)
    assert len(cache._cache) == 1
