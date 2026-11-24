"""Near outline matches for fonts re-encoded when the PDF was made (glyphs/near.py)."""

import pytest
import uharfbuzz as hb

from kurdpdf.glyphs.atlas import build, shape
from kurdpdf.glyphs.faces import load_face
from kurdpdf.glyphs.fingerprint import outline_fingerprint
from kurdpdf.glyphs.near import MIN_VOTES, near_entries, outline, reference_loader


@pytest.fixture(scope="module")
def setup(sorani_font):
    atlas, problems = build([sorani_font])
    assert not problems
    face = load_face(sorani_font.read_bytes())
    # the same font with coordinates moved by up to a unit or two, as a re-encoding producer leaves it
    moved = hb.Font(face.face)
    moved.scale = (round(face.upem * 1.001), round(face.upem * 1.001))
    return atlas, face, moved


def _gid(face, text):
    return shape(face.font, text)[0][0]


def _intact(atlas, face, skip):
    """Glyphs of the font that kept their exact outlines: the votes for the reference font."""
    out = {}
    for gid in range(face.glyph_count):
        fp = outline_fingerprint(face.font, gid, face.upem)
        if gid not in skip and fp and atlas.lookup(fp) is not None:
            out[gid] = fp
        if len(out) == MIN_VOTES + 5:
            break
    return out


def test_reencoded_glyphs_borrow_the_reference_entry(setup):
    atlas, face, moved = setup
    targets = {_gid(face, t): want for t, want in (("ڕ", "ڕ"), ("ێ", "ێ"), ("ب", "ب"), ("ت", "ت"))}
    fps = _intact(atlas, face, targets)
    moved_fps = {}
    for gid in targets:
        fp = outline_fingerprint(moved, gid, face.upem)
        assert fp and atlas.lookup(fp) is None  # the exact fingerprint misses
        moved_fps[gid] = fp
    found = near_entries(
        atlas, [({**fps, **moved_fps}, lambda g: outline(moved, g, face.upem))], reference_loader(atlas)
    )
    for gid, want in targets.items():
        assert want in found[moved_fps[gid]].chars  # ب and ت differ by their dots: never confused
    assert atlas.lookup(moved_fps[next(iter(targets))]) is None  # the shared atlas is not changed
    assert atlas.with_entries(found).lookup(moved_fps[next(iter(targets))]) is not None


def test_no_reference_without_enough_exact_matches(setup):
    atlas, face, moved = setup
    gid = _gid(face, "ڕ")
    few = dict(list(_intact(atlas, face, {gid}).items())[: MIN_VOTES - 1])
    fps = {**few, gid: outline_fingerprint(moved, gid, face.upem)}
    draw = lambda g: outline(moved, g, face.upem)  # noqa: E731
    assert near_entries(atlas, [(fps, draw)], reference_loader(atlas)) == {}


def test_reference_file_missing_is_skipped(setup):
    atlas, face, moved = setup
    gid = _gid(face, "ڕ")
    fps = {**_intact(atlas, face, {gid}), gid: outline_fingerprint(moved, gid, face.upem)}
    assert near_entries(atlas, [(fps, lambda g: outline(moved, g, face.upem))], lambda font_id: None) == {}


def test_far_outline_does_not_match(setup):
    atlas, face, _ = setup
    bigger = hb.Font(face.face)
    bigger.scale = (round(face.upem * 1.05), round(face.upem * 1.05))  # another size: not the same glyph
    gid = _gid(face, "ڕ")
    fps = {**_intact(atlas, face, {gid}), gid: outline_fingerprint(bigger, gid, face.upem)}
    assert near_entries(atlas, [(fps, lambda g: outline(bigger, g, face.upem))], reference_loader(atlas)) == {}


def test_ligature_with_alef_maksura_keeps_its_tounicode_value():
    from kurdpdf.glyphs.atlas import Entry
    from kurdpdf.glyphs.resolve import _compatible

    liga = Entry({"لي": {"liga"}})  # the atlas shapes ligatures from pair letters only
    assert _compatible("لى", liga)  # تعالى keeps its alef maksura
    assert _compatible("لی", liga)
    assert not _compatible("لا", liga)
    assert not _compatible("ى", Entry({"ب": {"fina"}}))
