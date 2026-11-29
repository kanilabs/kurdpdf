"""Record the glyphs a PDF leaves unread (or only guessed) for review.

Each glyph whose source is None (unresolved) or ``wordlist`` (uncertain) becomes an occurrence:
file, page, font, glyph id, ToUnicode value, position, the line around it and, for a few per
outline, a cropped render. Occurrences of one outline share a key (its fingerprint), so one
decision settles them all. Suggestions come from what the engine knows but did not trust: the
PDF's map, the glyph name, the word list's choice and, with a word list, which letters make the
glyph's words known. The scan never uses review labels: the queue is what the engine alone misses.
"""

from __future__ import annotations

import hashlib
import shutil
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

import pymupdf

from .. import __version__
from ..errors import InputError
from ..extract import PUA_CANDIDATES, KurdPDF
from ..glyphs.charset import is_arabic_letter
from ..glyphs.faces import LoadedFace, load_face
from ..glyphs.fingerprint import EM
from ..glyphs.names import from_glyph_name
from ..glyphs.resolve import clean_unicode
from ..layout.order import drop_overdrawn
from ..model import Glyph
from .store import ReviewStore, now

CROPS_PER_KEY = 6  # rendered occurrences per outline and file
CONTEXT = 40  # characters of line context kept on each side
LINE_TOLERANCE = 0.35  # baseline difference, in font sizes, of glyphs on the same line
LINE_REACH = 18  # font sizes of line kept on each side of the glyph
SPACE_GAP = 0.25  # gap, in font sizes, read as a word space
WORDS_MAX = 300  # distinct words tried per outline
OTHER_UNREAD = "□"  # another unread glyph in the context
MARKS_ABOVE = "ًٌَُّْٚٔ"
MARKS_BELOW = "ٍِٕ"
PUNCT_STOP = set(".,:;!?()[]{}«»\"'،؛؟-–—/\\|")


def file_hash(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def shown_path(path: Path) -> str:
    """The path relative to the working folder when it is inside it, else absolute."""
    p = path.resolve()
    try:
        return str(p.relative_to(Path.cwd().resolve()))
    except ValueError:
        return str(p)


class _SvgPen:
    """Glyph outline as an SVG path in a 1000-unit em, y up (the page flips it)."""

    def __init__(self, upem: int) -> None:
        self.scale = EM / (upem or EM)
        self.parts: list[str] = []

    def _p(self, *pts) -> str:
        return " ".join(f"{round(x * self.scale)} {round(y * self.scale)}" for x, y in pts)

    def moveTo(self, p):  # noqa: N802 - pen protocol names
        self.parts.append("M" + self._p(p))

    def lineTo(self, p):  # noqa: N802
        self.parts.append("L" + self._p(p))

    def qCurveTo(self, *pts):  # noqa: N802
        self.parts.append("Q" + self._p(*pts))

    def curveTo(self, *pts):  # noqa: N802
        self.parts.append("C" + self._p(*pts))

    def closePath(self):  # noqa: N802
        self.parts.append("Z")

    endPath = closePath  # noqa: N815


def glyph_drawing(loaded: LoadedFace, gid: int) -> dict:
    """SVG path, advance and ink extents (1000-unit em) and glyph name of one glyph."""
    scale = EM / (loaded.upem or EM)
    pen = _SvgPen(loaded.upem)
    try:
        loaded.font.draw_glyph_with_pen(gid, pen)
    except OverflowError, ValueError:
        pass
    ext = loaded.font.get_glyph_extents(gid)
    extents = None
    if ext is not None:
        x0, top = ext.x_bearing * scale, ext.y_bearing * scale
        extents = [round(x0), round(top + ext.height * scale), round(x0 + ext.width * scale), round(top)]
    try:
        name = loaded.font.get_glyph_name(gid)
    except OverflowError, ValueError:
        name = None
    return {
        "svg": "".join(pen.parts),
        "advance": round(loaded.font.get_glyph_h_advance(gid) * scale),
        "extents": extents,  # x0, y0 (bottom), x1, y1 (top)
        "names": [name] if name else [],
    }


def _is_mark(g: Glyph) -> bool:
    if g.chars and not g.chars.isspace():
        return all(unicodedata.combining(c) for c in g.chars)
    return g.form == "mark" or (g.bbox[2] - g.bbox[0]) < 0.05 * (g.size or 10)


def _cx(g: Glyph) -> float:
    return (g.bbox[0] + g.bbox[2]) / 2


def context(g: Glyph, glyphs: list[Glyph]) -> tuple[str, str]:
    """Line text before and after ``g`` in reading order; other unread glyphs show as a box."""
    s = g.size or 10
    y = g.origin[1]
    line = [
        o
        for o in glyphs
        if not o.invisible
        and abs(o.origin[1] - y) <= LINE_TOLERANCE * max(s, o.size or s)
        and abs(_cx(o) - _cx(g)) <= LINE_REACH * s
        and (o.chars or o.source is None or o is g)
    ]
    arabic = sum(is_arabic_letter(c) for o in line for c in o.chars)
    latin = sum(c.isascii() and c.isalpha() for o in line for c in o.chars)
    rtl = arabic >= latin
    marks = [o for o in line if _is_mark(o)]
    bases = sorted((o for o in line if not _is_mark(o)), key=_cx, reverse=rtl)
    hung: dict[int, list[Glyph]] = defaultdict(list)
    for m in marks:
        x = _cx(m)
        inside = [b for b in bases if b.bbox[0] - 0.1 * s <= x <= b.bbox[2] + 0.1 * s]
        pool = inside or bases
        if pool:
            hung[id(min(pool, key=lambda b: abs(_cx(b) - x)))].append(m)
    if not bases:
        return "", ""

    def text(o: Glyph) -> str | None:
        if o is g:
            return None
        return o.chars if o.source is not None else OTHER_UNREAD

    pieces: list[str | None] = []
    prev = None
    for b in bases:
        if prev is not None:
            gap = (prev.bbox[0] - b.bbox[2]) if rtl else (b.bbox[0] - prev.bbox[2])
            if gap > SPACE_GAP * s and not (pieces and pieces[-1] and pieces[-1].endswith(" ")):
                pieces.append(" ")
        pieces.append(text(b))
        pieces.extend(text(m) for m in sorted(hung.get(id(b), []), key=lambda m: m.origin[0]))
        prev = b
    if None not in pieces:  # the glyph hangs on nothing in its line
        return "", ""
    i = pieces.index(None)
    before = "".join(p for p in pieces[:i] if p)
    after = "".join(p for p in pieces[i + 1 :] if p)
    return before[-CONTEXT:], after[:CONTEXT]


def _word_parts(before: str, after: str) -> tuple[str, str] | None:
    """The letters of the glyph's word before and after it, or None when another glyph is unread."""
    head = ""
    for c in reversed(before):
        if c.isspace() or c in PUNCT_STOP or c.isdigit():
            break
        head = c + head
    tail = ""
    for c in after:
        if c.isspace() or c in PUNCT_STOP or c.isdigit():
            break
        tail += c
    if OTHER_UNREAD in head + tail or not (head or tail):
        return None
    return head, tail


def _crop(page: pymupdf.Page, g: Glyph, out: Path) -> dict | None:
    s = g.size or 10
    cx, y = _cx(g), g.origin[1]
    rect = pymupdf.Rect(cx - 9 * s, y - 1.8 * s, cx + 9 * s, y + 0.9 * s) & page.rect
    if rect.is_empty:
        return None
    pix = page.get_pixmap(matrix=pymupdf.Matrix(3, 3), clip=rect, alpha=False)
    pix.save(str(out))
    x0, y0, x1, y1 = g.bbox
    if x1 - x0 < 0.3 * s:  # a mark with no advance: show a box round its pen position
        x0, x1 = x0 - 0.3 * s, x1 + 0.3 * s
    w, h = rect.width, rect.height
    return {
        "box": [
            round(max(0.0, (x0 - rect.x0) / w), 4),
            round(max(0.0, (y0 - rect.y0) / h), 4),
            round(min(1.0, (x1 - rect.x0) / w), 4),
            round(min(1.0, (y1 - rect.y0) / h), 4),
        ]
    }


def _suggestions(glyph: dict, values: Counter, engine: Counter, alts: Counter, words: set, lexicon) -> list[dict]:
    out: list[dict] = []
    total = sum(values.values()) or 1
    for value, n in values.most_common(3):
        out.append({"chars": value, "score": 0.2 * n / total, "reason": f"the PDF's ToUnicode map says {value!r}"})
    for name in glyph["names"]:
        chars, _ = from_glyph_name(name)
        if clean_unicode(chars):
            out.append({"chars": chars, "score": 0.5, "reason": f"glyph name {name!r}"})
    seen = sum(engine.values()) or 1
    for chars, n in engine.most_common(3):
        out.append({"chars": chars, "score": 0.3 * n / seen, "reason": "the word list chose it (uncertain)"})
    for chars, n in alts.most_common(5):
        out.append({"chars": chars, "score": 0.1 * n / seen, "reason": "another letter the word list weighed"})
    ext = glyph["extents"]
    if glyph["advance"] == 0 and ext is not None:
        if ext[1] > 0:
            why = "no advance, ink above the baseline: a mark"
            out += [{"chars": m, "score": 0.02, "reason": why} for m in MARKS_ABOVE]
        elif ext[3] < 0:
            why = "no advance, ink below the baseline: a mark"
            out += [{"chars": m, "score": 0.02, "reason": why} for m in MARKS_BELOW]
    if lexicon is not None and words and glyph["advance"] != 0:
        tried = sorted(words)[:WORDS_MAX]
        candidates = dict.fromkeys([*PUA_CANDIDATES, *engine, *alts])
        scored = []
        for cand in candidates:
            known = [h + cand + t for h, t in tried if lexicon.recognises(h + cand + t)]
            if known:
                scored.append((len(known), cand, known))
        scored.sort(key=lambda x: (-x[0], x[1]))
        for n, cand, known in scored[:6]:
            sample = "، ".join(known[:4])
            out.append(
                {
                    "chars": cand,
                    "score": round(n / len(tried), 4),
                    "reason": f"makes {n} of {len(tried)} words known ({sample})",
                }
            )
    return out


def scan_file(
    path: Path,
    store: ReviewStore,
    options: dict,
    *,
    pages: list[int] | None = None,
    uncertain: bool = True,
    rescan: bool = False,
) -> dict | None:
    """Scan one PDF into ``store``; None when it was scanned already with this version."""
    sha = file_hash(path)
    fid = sha[:16]
    old = store.scan(fid)
    if old is not None and not rescan and old.get("kurdpdf") == __version__ and old.get("pages_asked") == pages:
        return None
    opts = {k: v for k, v in options.items() if k not in ("ocr", "review_labels")}
    kp = KurdPDF(path, ocr="never", **opts)
    wanted = pages
    if pages:  # a range for a whole batch: each file keeps the pages it has
        with pymupdf.open(path) as pdf:
            count = pdf.page_count
        wanted = [n for n in pages if n <= count]
        if not wanted:
            raise InputError(f"none of the pages asked for exist (the file has {count})")
    doc = kp.extract(keep_glyphs=True, pages=wanted)
    lexicon = kp.lexicon

    crops = store.crop_dir(fid)
    shutil.rmtree(crops, ignore_errors=True)
    crops.mkdir(parents=True, exist_ok=True)
    fonts = {f.xref: f for f in doc.fonts}
    faces: dict[int, LoadedFace | None] = {}
    glyphs: dict[str, dict] = {}
    occurrences: list[dict] = []
    values: dict[str, Counter] = defaultdict(Counter)
    engine: dict[str, Counter] = defaultdict(Counter)
    alts: dict[str, Counter] = defaultdict(Counter)
    words: dict[str, set] = defaultdict(set)
    cropped: dict[str, set[int]] = defaultdict(set)
    page_rows = []
    n_crop = 0
    with pymupdf.open(path) as pdf:

        def face(xref: int | None) -> LoadedFace | None:
            if xref is None:
                return None
            if xref not in faces:
                try:
                    _n, ext, _t, data = pdf.extract_font(xref)
                    faces[xref] = load_face(data, ext)
                except Exception:
                    faces[xref] = None
            return faces[xref]

        for page in doc.pages:
            # copies of text drawn twice in place are dropped as in the page text (their spare marks
            # find no letter left to compose with, and are no glyph to review)
            visible = drop_overdrawn([g for g in page.glyphs or [] if not g.invisible])
            picked = [
                (g, "unresolved" if g.source is None else "uncertain")
                for g in visible
                if g.source is None or (uncertain and g.source == "wordlist")
            ]
            page_rows.append(
                {
                    "page": page.number,
                    "method": str(page.method.value),
                    "coverage": page.coverage,
                    "unresolved": sum(k == "unresolved" for _, k in picked),
                    "uncertain": sum(k == "uncertain" for _, k in picked),
                }
            )
            for g, kind in picked:
                key = g.fingerprint or f"nofp-{fid}-{g.font_xref}-{g.gid}"
                if key not in glyphs:
                    loaded = face(g.font_xref) if g.fingerprint else None
                    drawing = (
                        glyph_drawing(loaded, g.gid)
                        if loaded is not None
                        else {"svg": "", "advance": None, "extents": None, "names": []}
                    )
                    glyphs[key] = {"fingerprint": g.fingerprint, **drawing}
                before, after = context(g, visible)
                value = clean_unicode(g.unicode)
                if value:
                    values[key][value] += 1
                if kind == "uncertain":
                    engine[key][g.chars] += 1
                    for a in g.alternatives:
                        alts[key][a] += 1
                if (parts := _word_parts(before, after)) is not None:
                    words[key].add(parts)
                crop = None
                if len(cropped[key]) < CROPS_PER_KEY and page.number not in cropped[key]:
                    n_crop += 1
                    name = f"{n_crop}.png"
                    info = _crop(pdf[page.number - 1], g, crops / name)
                    if info is not None:
                        crop = {"name": name, **info}
                        cropped[key].add(page.number)
                occurrences.append(
                    {
                        "key": key,
                        "kind": kind,
                        "page": page.number,
                        "xref": g.font_xref,
                        "gid": g.gid,
                        "unicode": g.unicode,
                        "origin": [round(g.origin[0], 2), round(g.origin[1], 2)],
                        "bbox": [round(v, 2) for v in g.bbox],
                        "size": round(g.size, 2),
                        "engine": g.chars if kind == "uncertain" else "",
                        "alternatives": list(g.alternatives),
                        "before": before,
                        "after": after,
                        "crop": crop,
                    }
                )
    for key, glyph in glyphs.items():
        glyph["suggestions"] = _suggestions(glyph, values[key], engine[key], alts[key], words[key], lexicon)
    used = {o["xref"] for o in occurrences}
    record = {
        "kurdpdf": __version__,
        "scanned_at": now(),
        "pages_asked": pages,
        "word_list": {"name": lexicon.source, "words": len(lexicon)},
        "file": {
            "id": fid,
            "path": shown_path(path),
            "name": path.name,
            "sha256": sha,
            "bytes": path.stat().st_size,
            "pages": doc.page_count,
            "producer": doc.metadata.get("producer", ""),
            "creator": doc.metadata.get("creator", ""),
            "title": doc.metadata.get("title", ""),
        },
        "counts": {
            "scanned_pages": len(doc.pages),
            "glyphs": sum(p.glyph_count for p in doc.pages),
            "unresolved": sum(o["kind"] == "unresolved" for o in occurrences),
            "uncertain": sum(o["kind"] == "uncertain" for o in occurrences),
            "keys": len(glyphs),
        },
        "fonts": [
            {
                "xref": f.xref,
                "name": f.name,
                "class": str(f.font_class.value),
                "type": f.type,
                "program": f.program,
                "embedded": f.embedded,
                "to_unicode": f.to_unicode,
                "evidence": f.evidence,
                "pages": len(f.pages),
                "glyphs_used": f.glyphs_used,
                "has_review_items": f.xref in used,
            }
            for f in fonts.values()
        ],
        "pages": page_rows,
        "glyphs": glyphs,
        "occurrences": occurrences,
    }
    store.write_scan(record)
    return record
