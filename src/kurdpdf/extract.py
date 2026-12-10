"""Extraction entry point: open, census, glyph runs, page text (PRD FR-70 to FR-73).

Pass 1 reads every page once for the font census and the document-local labels. Pass 2 traces
the pages again, resolves each glyph, rebuilds the reading order from positions and verifies the
result by shaping it back. Ambiguity classes are settled with the word list, and the zimankit
orthography rules make the ``text`` layer from the resolved one (phase 3).

OCR (phase 6) reads scanned pages, pages where glyph resolution covered too little, and single lines
with many unresolved glyphs (method ``mixed``). Without Tesseract these stay as before, with a warning.
"""

from __future__ import annotations

import functools
import hashlib
import json
import re
import subprocess
import unicodedata
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

import pymupdf

from .errors import InputError
from .glyphs.atlas import Atlas, default_atlas
from .glyphs.charset import SORANI_LETTERS, is_arabic_letter, is_presentation_form
from .glyphs.dots import DOTS, body_letters, collect_evidence, dot_font, unread_side
from .glyphs.faces import face_names
from .glyphs.fingerprint import FingerprintCache, outline_fingerprint
from .glyphs.gsub import Variable, check_font
from .glyphs.legacy import (
    MAC_LATIN,
    MAP_AGREE,
    MAP_MIN,
    LegacyTable,
    by_driver_order,
    by_glyph_order,
    driver_cover,
    driver_readings,
    driver_text,
    family_from_name,
    gid_order,
    identify,
    load_tables,
    mac_latin,
    map_agreement,
    on_driver,
)
from .glyphs.markpairs import composed_marks
from .glyphs.names import from_glyph_name
from .glyphs.near import near_entries, outline, reference_loader
from .glyphs.resolve import FontContext, Resolver, clean_unicode, document_labels, draws_nothing, normalize_value
from .glyphs.symbols import symbol_for
from .glyphs.verify import Verifier
from .layout.blocks import LineBox, attach_rules, line_boxes, structure
from .layout.order import order_page
from .layout.tables import find_frames, find_grids, find_rules
from .model import Document, ExtractionWarning, FontClass, FontInfo, Page, PageMethod
from .ocr import OcrError, Provider, latin_provider
from .ocr import provider as ocr_provider
from .ocr.preprocess import parse_chains
from .ocr.run import info as ocr_info
from .ocr.run import read_lines, read_page
from .pdf.census import classify_font, draws_words, has_symbol_cmap, reads_as_latin
from .pdf.document import open_pdf
from .pdf.runs import PdfFont, load_pdf_font, page_glyphs, split_subset
from .text.ambiguity import MIN_HITS, choose_letters, settle
from .text.language import parse_language
from .text.lexicon import Lexicon, load_lexicon
from .text.orthography import Orthography, sorani_rank, zimankit_version
from .text.quality import LATIN_AGREE, known_ratio, known_words, latin_agreement

SCANNED_IMAGE_SHARE = 0.5  # image area / page area above which a text-less page counts as scanned
NEEDS_RECOVERY = {FontClass.C2, FontClass.C3, FontClass.C4, FontClass.C5, FontClass.C6}
MIN_COVERAGE = 0.6  # below this the resolved layer is not used and the page stays raw (FR-25)
UNREAD_FONTS = 3  # fonts named in a low-coverage warning
MIN_VERIFICATION = 0.8  # shape-back score below which a line or page is reported (FR-51)
MIN_KNOWN_WORDS = 0.5  # known-word share below which a page is reported (text/quality.py)
MIN_LINE_GLYPHS = 5  # shorter lines are too noisy to report on their own
_ARABIC_LETTER = re.compile("[\u0621-\u064a\u0671-\u06d5]")  # a letter of the Arabic block
MARK_PAIR_CLASSES = {FontClass.C1, FontClass.C2, FontClass.C3}  # fonts whose own marks are read (not legacy)
OCR_MODES = ("auto", "always", "never")  # FR-60
REGION_UNRESOLVED = 0.1  # a line with more unresolved glyphs than this share is read by OCR ...
REGION_MIN_GLYPHS = 2  # ... when it has at least this many (a dropped glyph breaks its word)
PAGE_OCR_SHARE = 0.5  # when more lines than this share need OCR, the whole page is read instead
LOW_OCR_CONFIDENCE = 0.6  # mean OCR confidence below which a page is reported
THIN_SAMPLE = 2 * MIN_HITS  # glyphs of a group in the probe sample below which it gets a second sample
PROBE_PAGES = 40  # pages read to choose the letters of a broken ToUnicode map (spread over the document)
# Kurdish letters without Arabic presentation forms, which fonts draw from the Private Use Area (ڵ ێ ڕ
# in their joining forms, ە after a joining letter, the ڵا ligature): tried first for such glyphs
PUA_CANDIDATES = tuple(dict.fromkeys(("ه", "ە", "ێ", "ڵ", "ڕ", "ۆ", "ڤ", "ڵا", "لا", *SORANI_LETTERS)))
PUA_CLASSES = {FontClass.C1, FontClass.C2, FontClass.C3}
UNKNOWN_FOUND = 10  # atlas-read glyphs a U+FFFD font needs before its unread glyphs get word-list variables
DRIVER_KNOWN = 3  # listed words (3+ letters) a reading of a driver-downloaded font needs ...
DRIVER_SHARE = 0.25  # ... and their share of its words, with an imported word list (it lists rare junk too)
_LETTER_RUN = re.compile(r"[^\W\d_]{3,}")
MAP_WORDS = 3  # more listed words a family table's reading of a Unicode font needs than its map's ...
MAP_RATIO = 1.25  # ... and how many times as many
_STAND_INS = str.maketrans("ثضطذظؤةىيك", "پچگژڤۆەییک")  # Arabic-keyboard stand-ins and shapes, in the map's favour
_HARAKAT = re.compile("[\u064b-\u0652]")
OCR_REPLACES = {"scanned", "low-coverage", "invisible-text"}  # page warnings a successful page OCR answers


def _image_share(page: pymupdf.Page) -> tuple[int, float]:
    infos = page.get_image_info()
    area = abs(page.rect)
    covered = sum(abs(pymupdf.Rect(i["bbox"]) & page.rect) for i in infos)
    return len(infos), (covered / area if area else 0.0)


def _ink_widths(f: PdfFont) -> list[float]:
    """Ink widths in em of the distinct outlined glyphs the font draws."""
    if f.face is None or not f.face.upem:
        return []
    widths = []
    for gid in f.gids:
        try:
            ext = f.face.font.get_glyph_extents(gid)
        except OverflowError, ValueError:
            continue
        if ext is not None and ext.width:
            widths.append(abs(ext.width) / f.face.upem)
    return widths


def _font_info(f: PdfFont) -> FontInfo:
    tag, name = split_subset(f.basefont)
    internal = None
    if f.face is not None:
        names = sorted(face_names(f.face))
        internal = names[0] if names else None
    cls, evidence = classify_font(
        "".join(f.chars),
        name=f"{f.basefont} {internal or ''}",
        embedded=f.embedded,
        loadable=f.face is not None,
        symbol_cmap=has_symbol_cmap(f.unicodes),
        font_type=f.type,
    )
    if cls == FontClass.C3 and (ink := draws_words(_ink_widths(f), "".join(f.chars), f.unicodes)):
        cls = FontClass.C5
        evidence = (
            f"each glyph draws a whole word (median ink {ink:.1f} em) and its map gives presentation "
            "forms in sequence: a Quran page font, whose codes name no letters"
        )
    if f.load_error and cls not in (FontClass.UNUSED, FontClass.LATIN):
        evidence += f"; {f.load_error}"
    return FontInfo(
        xref=f.xref,
        name=name,
        subset_tag=tag,
        internal_name=internal,
        type=f.type,
        encoding=f.encoding,
        program=f.program,
        embedded=f.embedded,
        to_unicode=f.to_unicode,
        loadable=f.face is not None,
        glyph_count=f.face.glyph_count if f.face else 0,
        upem=f.face.upem if f.face else 0,
        tables=f.face.tables if f.face else [],
        font_class=cls,
        evidence=evidence,
        pages=sorted(f.pages),
        glyphs_used=len(f.gids),
        distinct_fingerprints=len(f.fingerprints),
    )


def _family(basefont: str) -> str:
    name = split_subset(basefont)[1]
    return name.split(",")[0].split("-")[0].lower()


def _private_use(value: str) -> bool:
    return bool(value) and all("\ue000" <= c <= "\uf8ff" for c in value)


def _pua_variables(
    fonts: dict[int, PdfFont],
    infos: list[FontInfo],
    gid_labels: dict[int, dict[int, Counter]],
    cache: FingerprintCache,
) -> list[tuple[Variable, list[tuple[int, int, str]]]]:
    """Word-list variables for the glyphs ToUnicode maps send to the Private Use Area, each with
    its (font xref, glyph id, form) members.

    Unicode fonts that predate the Kurdish letters' presentation forms draw them from private code
    points of their own. Without an atlas entry, cmap or glyph name the word list decides them. The
    weights of one family share their private code points, so a code point is one variable there.
    Symbol-font glyphs (``symbols.symbol_for``: bullets, boxes) are signs, not letters.
    """
    pooled: dict[tuple[str, str], list[tuple[int, int, str]]] = {}
    for fi in infos:
        font = fonts[fi.xref]
        if fi.font_class not in PUA_CLASSES or font.face is None:
            continue
        for gid, counter in sorted(gid_labels.get(fi.xref, {}).items()):
            value = counter.most_common(1)[0][0]
            if _private_use(value) and not symbol_for(cache.get(fi.xref, font.face.font, gid, font.face.upem)):
                pooled.setdefault((_family(font.basefont), value), []).append((fi.xref, gid, ""))
    return [(Variable({}, PUA_CANDIDATES, True), members) for _, members in sorted(pooled.items())]


def _unknown_variables(
    resolver: Resolver, fonts: dict[int, PdfFont], gid_labels: dict[int, dict[int, Counter]], cache: FingerprintCache
) -> list[tuple[Variable, list[tuple[int, int, str]]]]:
    """Word-list variables for the glyphs of C2 fonts whose map gives U+FFFD and that nothing else
    resolves: no atlas entry, document label, cmap or glyph name. A producer that added the Kurdish
    letters from another design (002's ۆ پ چ گ ک beside atlas-matched Arabic letters) leaves them
    so. Each glyph is its own variable; marks (no advance, or ``dots.unread_side``), dot fonts and fonts the
    atlas reads fewer than ``UNKNOWN_FOUND`` glyphs of are left out. The fonts that pass also fold
    their unread marks into letters (``FontContext.unread_marks``, ``dots.compose_unread_marks``).
    """
    out = []
    for x, ctx in resolver.fonts.items():
        face = fonts[x].face
        if ctx.font_class != FontClass.C2 or face is None or ctx.legacy is not None or ctx.dots is not None:
            continue
        found, unknown = 0, []
        for gid, counter in sorted(gid_labels.get(x, {}).items()):
            fp = cache.get(x, face.font, gid, face.upem) if gid > 0 else None
            if fp is None or counter.most_common(1)[0][0] != "\ufffd" or draws_nothing(face, gid) or symbol_for(fp):
                continue
            if resolver.atlas.lookup(fp) is not None:
                found += 1
            elif fp in resolver.labels or gid in ctx.self_map():
                continue
            elif clean_unicode(from_glyph_name(ctx.glyph_name(gid))[0]) or face.font.get_glyph_h_advance(gid) <= 0:
                continue
            elif unread_side(face, gid) is not None:  # a mark: composed by its ink (dots.compose_unread_marks)
                continue
            else:
                unknown.append(gid)
        if found >= UNKNOWN_FOUND:  # an Arabic font the atlas reads, not a symbol font (Wingdings bullets)
            ctx.unread_marks = True
            out += [(Variable({}, PUA_CANDIDATES, True), [(x, gid, "")]) for gid in unknown]
    return out


def _mark_pairs(
    fonts: dict[int, PdfFont], classes: dict[int, FontClass], gid_labels: dict[int, dict[int, Counter]]
) -> dict[int, dict[int, str]]:
    """Shadda pairs drawn as one glyph that no map value names (``markpairs``)."""
    faces = {x: f.face for x, f in fonts.items() if f.face is not None and classes.get(x) in MARK_PAIR_CLASSES}
    unread = {
        x: [gid for gid, values in gid_labels.get(x, {}).items() if not any(clean_unicode(v) for v in values)]
        for x in faces
    }
    return composed_marks(faces, {x: gids for x, gids in unread.items() if gids})


def _map_letters(good: set[int], labels: dict[int, Counter]) -> dict[int, tuple[str, str]]:
    """glyph id -> (letter, form) of the map values a demoted font's joining-form check passed."""
    out = {}
    for gid in good:
        if gid in labels and labels[gid]:
            value, form = normalize_value(clean_unicode(labels[gid].most_common(1)[0][0]))
            if len(value) == 1 and is_arabic_letter(value):
                out[gid] = (value, form)
    return out


def _check_maps(fonts: dict[int, PdfFont], infos: list[FontInfo], gid_labels: dict[int, dict[int, Counter]]):
    """Demote C1 fonts whose ToUnicode values contradict their own GSUB joining forms to C2."""
    checks = {}
    for fi in infos:
        font = fonts[fi.xref]
        if fi.font_class != FontClass.C1 or font.face is None or fi.xref not in gid_labels:
            continue
        family = _family(font.basefont)
        siblings = [
            f.face for f in fonts.values() if f.face is not None and f.xref != fi.xref and _family(f.basefont) == family
        ]
        check = check_font(font.face, siblings, gid_labels[fi.xref])
        if check is not None and check.wrong:
            fi.font_class = FontClass.C2
            fi.evidence = f"{fi.evidence}; {check.evidence}"
            checks[fi.xref] = check
    return checks


def _readable_maps(fonts: dict[int, PdfFont], infos: list[FontInfo], gid_labels: dict[int, dict[int, Counter]]):
    """C2 fonts distrusted only for their U+FFFD and private-use values, whose other values pass the
    joining-form check (or give it too little to check): those values name the glyphs drawn."""
    readable = set()
    for fi in infos:
        font = fonts[fi.xref]
        if fi.font_class != FontClass.C2 or font.face is None:
            continue
        check = check_font(font.face, [], gid_labels[fi.xref]) if fi.xref in gid_labels else None
        if check is None or not check.wrong:
            readable.add(fi.xref)
    return readable


def _near_atlas(atlas: Atlas, fonts: dict[int, PdfFont], classes: dict[int, FontClass], cache: FingerprintCache):
    """The atlas plus near matches for glyphs of Arabic-script fonts whose outlines were re-encoded
    (``glyphs/near.py``)."""
    if not atlas.glyphs:
        return atlas
    work = []
    for x, f in fonts.items():
        if f.face is None or classes.get(x) not in PUA_CLASSES:
            continue
        face = f.face
        fps = {gid: cache.get(x, face.font, gid, face.upem) for gid in f.gids if gid >= 0}
        work.append((fps, lambda gid, face=face: outline(face.font, gid, face.upem)))
    extra = near_entries(atlas, work, reference_loader(atlas))
    return atlas.with_entries(extra) if extra else atlas


def _fingerprinter(face) -> Callable[[int], str | None]:
    """Outline fingerprints of a face's glyphs by glyph ID."""
    return lambda gid: outline_fingerprint(face.font, gid, face.upem)


def _known_words(lexicon: Lexicon | None) -> Callable[[str], tuple | None]:
    """A score for a candidate reading of a font: (identified as Sorani, listed words, Sorani score),
    or None when fewer than ``DRIVER_KNOWN`` of its words of three letters or more are listed (and,
    with an imported list, fewer than ``DRIVER_SHARE`` of them). Kashida is left out of the words.
    Lookups fold ة into ە and ي into ی, so Ali-A's reading of an Ali-K font is listed as often:
    zimankit's identification of the text as written chooses between them (``sorani_rank``)."""
    lexicon = lexicon or Lexicon.fallback()

    def score(text: str) -> tuple | None:
        words = _LETTER_RUN.findall(text.replace("\u0640", ""))
        known = sum(lexicon.frequency(w) > 0 for w in words)
        if known < DRIVER_KNOWN or (lexicon.source != "fallback" and known < DRIVER_SHARE * len(words)):
            return None
        is_ckb, rank = sorani_rank(text)
        return is_ckb, known, rank

    return score


def _legacy_tables(
    fonts: dict[int, PdfFont],
    infos: list[FontInfo],
    labels: dict[tuple[int, str], Counter] | None = None,
    gid_labels: dict[int, dict[int, Counter]] | None = None,
    lexicon: Callable[[], Lexicon] | None = None,
) -> dict[int, LegacyTable]:
    """Family tables for legacy fonts (FR-37), identified by outline fingerprints, else by name.

    A font with a bad map (C2) or an opaque one (C5) whose outlines match a family is a legacy font
    and becomes C4 (a PUA ToUnicode map makes an Ali-K font look like C2). So does a Unicode font
    (C1) whose outlines match a family when its ToUnicode letters disagree with the family table
    (``legacy.map_agreement``): Ali-K fonts are also written with Arabic letters in the wrong
    order. A name alone is trusted only for fonts already classed C4. A font whose glyph IDs
    follow one of the family's glyph orders (``legacy.gid_order``) gets a table that reads glyphs
    without a known outline by their glyph ID. A C4 font no fingerprint or name identifies gets
    the table whose glyph order it follows and whose reading of its text is most Sorani
    (``legacy.by_glyph_order``). An opaque font a Windows printer driver downloaded by glyph index
    (``legacy.driver_readings``) gets the table and glyph order whose reading of it the word list knows
    best (``legacy.by_driver_order``, ``_known_words``).
    """
    tables = load_tables()
    found: dict[int, LegacyTable] = {}
    by_font: dict[int, dict[str, Counter]] = {}
    for (x, fp), counter in (labels or {}).items():
        by_font.setdefault(x, {})[fp] = counter
    waiting: list[tuple] = []  # driver fonts no reading of their own confirmed
    confirmed: dict[tuple, tuple[LegacyTable, dict[int, int]]] = {}  # family orders read in other driver fonts
    bases: dict[str, int] = {}  # family -> the base its driver fonts wrote glyph IDs in
    for fi in infos:
        font = fonts[fi.xref]
        if fi.font_class == FontClass.LATIN:
            table = _named_subset(font, fi, tables)
            if table is not None:
                fi.font_class = FontClass.C4
                fi.evidence += f"; legacy table {table.family} v{table.version} (by name, every outline in the table)"
                found[fi.xref] = table
            continue
        if fi.font_class not in (FontClass.C1, FontClass.C2, FontClass.C4, FontClass.C5):
            continue
        table, how = identify(font.fingerprints, f"{font.basefont} {fi.internal_name or ''}", tables)
        if fi.font_class == FontClass.C1:
            if how != "fingerprint":
                continue
            share, total = map_agreement(table, by_font.get(fi.xref, {}))
            if total >= MAP_MIN and share < MAP_AGREE:
                fi.evidence += (
                    f"; ToUnicode agrees with the {table.family} outlines for only {share:.0%} of {total} glyphs"
                )
            elif share < 1 and font.face is not None and lexicon is not None:
                mapped, read = _map_and_table_words(font, table, lexicon())
                if read < mapped + MAP_WORDS or read < MAP_RATIO * mapped:
                    continue
                fi.evidence += (
                    f"; ToUnicode agrees with the {table.family} outlines for {share:.0%} of {total} glyphs "
                    f"and the word list knows {read} words of the table's reading, {mapped} of the map's"
                )
            else:
                continue
        drawn = (gid_labels or {}).get(fi.xref)
        fingerprint = _fingerprinter(font.face) if font.face is not None else None
        # printer-driver fonts: C5 without a map, or C2 with a U+FFFD map whose name names a legacy
        # family, read only by that family's orders (ڕیشەی وشە's K-Dylan-Avesta; its Times New Roman
        # fonts are downloaded the same way and any order covers their glyph IDs)
        if fi.font_class == FontClass.C5 and table is None:
            families = tables
        elif fi.font_class == FontClass.C2 and how == "name":
            families = {table.family: table}
        else:
            families = {}
        readings = driver_readings(font.face) if families and font.face else []
        if readings and fingerprint and drawn:
            score = _known_words(lexicon() if lexicon else None)
            for reading in readings:
                table, order = by_driver_order(families, reading[1], drawn, fingerprint, font.sample, score)
                if table is not None:
                    base, driver = reading
                    break
            if table is None:
                waiting.append((fi, readings, drawn, fingerprint, families))
                continue
            fi.font_class = FontClass.C4
            fi.evidence += (
                f"; glyph names give the original glyph IDs; legacy table {table.family} v{table.version} "
                "(by glyph order)"
            )
            found[fi.xref] = replace(table, order=on_driver(order, driver))
            confirmed.setdefault((table.family, id(order)), (table, order))
            bases.setdefault(table.family, base)
            continue
        if table is None and fi.font_class == FontClass.C4 and fingerprint and drawn:
            table, order, agree, total = by_glyph_order(tables, drawn, fingerprint, font.chars, sorani_rank)
            if table is not None:
                fi.evidence += f"; legacy table {table.family} v{table.version} (by glyph order, {agree}/{total})"
                found[fi.xref] = replace(table, order=order)
                continue
        if table is None or (how == "name" and fi.font_class != FontClass.C4):
            if fi.font_class == FontClass.C4:
                fi.evidence += "; no legacy table matched"
            continue
        fi.font_class = FontClass.C4
        fi.evidence += f"; legacy table {table.family} v{table.version} (by {how})"
        if table.orders and fingerprint and drawn:
            order, agree, total = gid_order(table, drawn, fingerprint)
            if order is not None:
                table = replace(table, order=order)
                fi.evidence += f"; glyph IDs in the family order ({agree}/{total})"
        found[fi.xref] = table
    for fi, readings, drawn, fingerprint, families in waiting:
        usable = {k: v for k, v in confirmed.items() if v[0].family in families}
        # names of only two digits read both ways: the base the family's other fonts used first
        known = {bases[f] for f in families if f in bases}
        for _, driver in sorted(readings, key=lambda r: r[0] not in known):
            if _driver_fallback(fi, fonts[fi.xref], driver, drawn, fingerprint, usable, found):
                break
    return found


def _map_and_table_words(font: PdfFont, table: LegacyTable, lexicon: Lexicon) -> tuple[int, int]:
    """Listed words of a font's text read through its ToUnicode map and through its family table:
    (map, table). A small Ali-K font with an Arabic map that is right for most letters but gives
    marks for ن and the wrong letter for خ ک ش (005's Ali_K_Samik headings) is too small for
    ``map_agreement`` to decide. The map's stand-ins (ث for پ, ة for ە, ى ك) count as the Kurdish letter
    and its harakat are left out, presentation forms are read as their letters; glyphs the table
    does not know (its marks too) are left out the same way, so neither reading is cut into short
    pieces the other is not (032's Zanest title drawn out of order). Each text is also read
    reversed (visual order) and the better direction counts."""
    fingerprint = _fingerprinter(font.face)
    table_text = []
    for gid in font.sample:
        fp = fingerprint(gid)
        slot = table.fingerprints.get(fp) if fp else None
        table_text.append(" " if fp is None else table.slots.get(slot, ("",))[0])
    mapped = "".join(unicodedata.normalize("NFKC", c) if is_presentation_form(c) else c for c in "".join(font.chars))
    mapped = _HARAKAT.sub("", mapped.translate(_STAND_INS))

    def known(text: str) -> int:
        text = text.replace("\u0640", "")
        return max(sum(lexicon.frequency(w) > 0 for w in _LETTER_RUN.findall(t)) for t in (text, text[::-1]))

    return known(mapped), known("".join(table_text))


def _named_subset(font: PdfFont, fi: FontInfo, tables: dict[str, LegacyTable]) -> LegacyTable | None:
    """The family table of a font the census read as Latin whose name hints a legacy family and
    whose every drawn outline that table holds, at least one an Arabic letter: a subset too small
    to reach ``MIN_VOTES`` (a producer splits one design into "+1", "+2" subsets; MettinRegular+2
    draws only ڕ, mapped to ˙). A real Latin font shares no outline with the family."""
    family = family_from_name(f"{font.basefont} {fi.internal_name or ''}", tables)
    if family is None or not font.fingerprints:
        return None
    table = tables[family]
    slots = [table.fingerprints.get(fp) for fp in font.fingerprints]
    if any(s is None for s in slots):
        return None
    if not any(_ARABIC_LETTER.search(table.slots[s][0]) for s in slots if s in table.slots):
        return None
    return table


def _driver_fallback(fi, font, driver, drawn, fingerprint, confirmed, found) -> bool:
    """A driver font whose own text confirmed no family (``by_driver_order``). A Latin font in the
    Macintosh glyph order (``mac_latin``) whose reading looks Latin is read through ``MAC_LATIN``.
    Any other takes a family order another driver font of the document confirmed, when that order
    reads it (``driver_cover``): running heads, names and signatures hold too few listed words of
    their own. The order confirmed first wins. True when the font was read."""
    if mac_latin(driver, drawn, fingerprint):
        order = {orig: orig for orig in driver.values()}
        text = driver_text(MAC_LATIN, order, driver, fingerprint, font.sample)
        if reads_as_latin(text):
            fi.font_class = FontClass.LATIN
            fi.evidence += "; glyph names give the original glyph IDs; Latin in the Macintosh glyph order"
            found[fi.xref] = replace(MAC_LATIN, order=on_driver(order, driver))
            return True
    for table, order in confirmed.values():
        if driver_cover(table, order, driver, drawn, fingerprint):
            fi.font_class = FontClass.C4
            fi.evidence += (
                f"; glyph names give the original glyph IDs; legacy table {table.family} v{table.version} "
                "(the glyph order another driver font of the document confirmed)"
            )
            found[fi.xref] = replace(table, order=on_driver(order, driver))
            return True
    return False


@dataclass(slots=True)
class _PageScan:
    """What pass 1 keeps of a page; the glyphs themselves are traced again in pass 2."""

    number: int
    width: float
    height: float
    raw: str
    images: int
    image_share: float
    visible: int
    any_glyphs: bool
    warnings: list[ExtractionWarning] = field(default_factory=list)
    fonts: frozenset[int] = frozenset()  # xrefs of the fonts that draw visible glyphs


@functools.lru_cache(maxsize=16)
def _sha256(path: str, _mtime: int, _size: int) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _file_record(path: str | Path, count_key: str, count: int) -> dict:
    """{path, sha256, <count_key>: count} for a data file behind the text, for ``Document.tools``."""
    p = Path(path)
    try:
        st = p.stat()
        sha = _sha256(str(p.resolve()), st.st_mtime_ns, st.st_size)
    except OSError:  # gone since it was loaded: the path and count still say what was used
        sha = ""
    return {"path": str(p), "sha256": sha, count_key: count}


@functools.cache
def _source_commit() -> str:
    """The git commit KurdPDF runs from, with ``-dirty`` for local changes; "" for an installed package."""
    root = Path(__file__).resolve().parents[2]
    if not (root / ".git").exists() or not (root / "pyproject.toml").is_file():
        return ""
    try:
        head = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=5)
        status = subprocess.run(
            ["git", "-C", str(root), "status", "--porcelain", "--untracked-files=no"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except OSError, subprocess.SubprocessError:
        return ""
    if head.returncode != 0:
        return ""
    return head.stdout.strip() + ("-dirty" if status.returncode == 0 and status.stdout.strip() else "")


def _unread_fonts(glyphs, resolver: Resolver, fonts: dict[int, PdfFont]) -> str:
    """'; unread glyphs in NAME (C4, no table) ...' for a low-coverage warning: the fonts holding
    most of the page's unresolved glyphs, with their class and whether a legacy table read them."""
    unread = Counter(g.font_xref for g in glyphs if g.source is None and not g.invisible and g.font_xref is not None)
    total = sum(unread.values())
    if not total:
        return ""
    parts = []
    for xref, count in unread.most_common(UNREAD_FONTS):
        ctx, font = resolver.fonts.get(xref), fonts.get(xref)
        name = split_subset(font.basefont)[1] if font is not None else str(xref)
        cls = ctx.font_class.value if ctx is not None else "?"
        table = ", no table" if ctx is not None and ctx.font_class is FontClass.C4 and ctx.legacy is None else ""
        parts.append(f"{name} ({cls}{table}) {count / total:.0%}")
    return "; unread glyphs in " + ", ".join(parts)


class KurdPDF:
    """Extract Central Kurdish text from a PDF.

    >>> result = KurdPDF("book.pdf").extract()      # doctest: +SKIP
    >>> result.fonts[0].font_class                  # doctest: +SKIP
    """

    def __init__(
        self,
        path: str | Path,
        password: str | None = None,
        *,
        max_pages: int | None = None,
        max_file_mb: float | None = None,
        atlas: Atlas | str | Path | None = None,
        mark_unresolved: bool = False,
        orthography: Orthography | bool | None = True,
        lexicon: Lexicon | str | Path | None = None,
        kmr_lexicon: Lexicon | str | Path | None = None,
        min_verification: float = MIN_VERIFICATION,
        min_known_words: float = MIN_KNOWN_WORDS,
        min_coverage: float = MIN_COVERAGE,
        ocr: str = "auto",
        ocr_lang: str = "auto",
        tessdata: str | Path | None = None,
        ocr_preprocess: str | list[str] | None = None,
        ocr_provider: Provider | None = None,
        tables: bool = True,
        review_labels: dict[str, str] | str | Path | None = None,
        language: str = "auto",
    ) -> None:
        if ocr not in OCR_MODES:
            raise ValueError(f"ocr must be one of {', '.join(OCR_MODES)}, not {ocr!r}")
        self.path = Path(path)
        self._password = password
        self._limits = {"max_pages": max_pages, "max_file_mb": max_file_mb}
        self._atlas_arg = atlas
        self._atlas: Atlas | None = None
        self.mark_unresolved = mark_unresolved
        self.tables = tables  # ruled tables become table blocks with cells
        # outlines a person read in ``kurdpdf review``: fingerprint -> characters, or a labels.json
        self._labels_path = ""
        if review_labels is not None and not isinstance(review_labels, dict):
            from .review.store import load_labels

            self._labels_path = str(review_labels)
            review_labels = load_labels(review_labels)
        self.review_labels = review_labels
        # True: the default rules; False or None: no text layer, the resolved layer is the best one
        self.orthography = Orthography() if orthography is True else (orthography or None)
        # auto: identify each line; ckb/fa/ar: every Arabic-script line is that language; off: none
        self.language = parse_language(language)
        if self.orthography is not None:
            self.orthography = replace(self.orthography, language="auto" if self.language == "off" else self.language)
        self._lexicon_arg = lexicon
        self._lexicon: Lexicon | None = None
        self._kmr_arg = kmr_lexicon
        self._kmr: Lexicon | None = None
        self.min_verification = min_verification
        self.min_known_words = min_known_words  # known-word share below which a page is reported
        self.min_coverage = min_coverage  # resolved share below which a page is OCR'd or withheld
        self.ocr = ocr
        self.ocr_lang = ocr_lang
        self.tessdata = tessdata
        # "auto" tries several chains per page (``preprocess.AUTO``); lines use the first
        self.ocr_chains = parse_chains(ocr_preprocess)
        self.ocr_chain = self.ocr_chains[0]
        self._provider: Provider | None = ocr_provider
        # Latin-script model for weak lines: only beside a provider KurdPDF made itself and chose
        # (``--ocr-lang auto``); False once looked for and not found
        self._latin: Provider | None | bool = None if ocr_provider is None and ocr_lang == "auto" else False
        self._ocr_down = False  # provider creation failed once; not tried again
        self._ocr_notes: list[ExtractionWarning] = []

    @property
    def atlas(self) -> Atlas:
        if self._atlas is None:
            arg = self._atlas_arg
            self._atlas = arg if isinstance(arg, Atlas) else Atlas.load(arg) if arg else default_atlas()
        return self._atlas

    @property
    def lexicon(self) -> Lexicon:
        if self._lexicon is None:
            arg = self._lexicon_arg
            self._lexicon = arg if isinstance(arg, Lexicon) else load_lexicon(arg)
        return self._lexicon

    @property
    def kmr_lexicon(self) -> Lexicon:
        """The Kurmanji word list; used only to score pages (``known_word_ratio``)."""
        if self._kmr is None:
            arg = self._kmr_arg
            self._kmr = arg if isinstance(arg, Lexicon) else load_lexicon(arg, "kmr")
        return self._kmr

    def _scoring_list(self, lang: str) -> Lexicon | None:
        """The word list that scores ``lang``, None when there is only the built-in fallback."""
        lexicon = self.lexicon if lang == "ckb" else self.kmr_lexicon if lang == "kmr" else None
        return lexicon if lexicon is not None and lexicon.source != "fallback" else None

    def _known_words(self, page: Page) -> None:
        """The page's known-word share, and a warning when it is low."""
        text = page.text if page.text is not None else page.resolved
        if not text or not page.line_languages:
            return
        try:
            counts = known_words(text.split("\n"), page.line_languages, self._scoring_list)
        except Exception as exc:  # a score, never a reason to lose the text
            page.warnings.append(ExtractionWarning("known-words-failed", f"word scoring failed: {exc}", page.number))
            return
        page.known_words = {lang: [k, n] for lang, (k, n) in sorted(counts.items())}
        page.known_word_ratio = known_ratio(counts)
        if page.known_word_ratio is not None and page.known_word_ratio < self.min_known_words:
            page.warnings.append(
                ExtractionWarning(
                    "low-known-words",
                    f"only {page.known_word_ratio:.0%} of the words are in the word lists "
                    f"(below {self.min_known_words:.0%}); the text may be misread",
                    page.number,
                )
            )

    def _latin_agreement(self, page: Page, glyphs, classes) -> None:
        """Latin letters of trusted fonts against the engine's characters, and a warning on a mismatch."""
        score, compared = latin_agreement(glyphs, classes)
        page.latin_agreement = score
        if score is not None and score < LATIN_AGREE:
            page.warnings.append(
                ExtractionWarning(
                    "latin-mismatch",
                    f"{1 - score:.0%} of {compared} Latin characters differ from what the PDF reports; "
                    "the text may have been changed",
                    page.number,
                )
            )

    def _ocr(self) -> Provider | None:
        """The OCR provider, created on first use; None and one warning when it cannot run (FR-65)."""
        if self._provider is None and not self._ocr_down:
            try:
                self._provider, note = ocr_provider(self.ocr_lang, self.tessdata)
            except OcrError as exc:
                self._ocr_down = True
                self._ocr_notes.append(ExtractionWarning("ocr-unavailable", f"OCR is not available: {exc}"))
                return None
            if note:
                self._ocr_notes.append(ExtractionWarning("ocr-model", note))
        return self._provider

    def _latin_ocr(self) -> Provider | None:
        if self._latin is None:
            try:
                self._latin = latin_provider(self.tessdata) or False
            except OcrError:  # the Latin retry is optional
                self._latin = False
        return self._latin or None

    def _read_ocr_page(self, prov: Provider, pdf_page):
        """``read_page`` with each preprocessing chain, keeping the reading with most known words
        (then the higher confidence); one chain unless ``--ocr-preprocess auto``."""
        best = None
        for chain in self.ocr_chains:
            lines, info = read_page(prov, pdf_page, chain, self._latin_ocr())
            if len(self.ocr_chains) == 1:
                return lines, info
            texts = [ln.text for ln in lines]
            ratio = known_ratio(known_words(texts, ["ckb"] * len(texts), self._scoring_list))
            score = (ratio if ratio is not None else -1.0, info.confidence)
            if best is None or score > best[0]:
                best = (score, lines, info)
        _, lines, info = best
        info.preprocessing = f"auto: {info.preprocessing}"
        return lines, info

    def extract(
        self,
        *,
        keep_glyphs: bool = False,
        pages: list[int] | None = None,
        progress: Callable[[int, int], None] | None = None,
    ) -> Document:
        """Run extraction once. ``pages`` is a list of 1-based page numbers (default: all).

        ``progress(done, total)`` is called with 0 before the first page and after each page.
        """
        doc = open_pdf(self.path, self._password, **self._limits)
        try:
            return self._extract(doc, keep_glyphs, pages, progress)
        finally:
            doc.close()

    def fonts(self) -> list[FontInfo]:
        """Font census only (the same data as ``extract().fonts``)."""
        doc = open_pdf(self.path, self._password, **self._limits)
        try:
            fonts, _scans, _labels, gid_labels, _dots = self._census(
                doc, list(range(1, doc.page_count + 1)), FingerprintCache()
            )
            infos = [_font_info(f) for f in fonts.values()]
            _check_maps(fonts, infos, gid_labels)
            _legacy_tables(fonts, infos, _labels, gid_labels, lambda: self.lexicon)
            return infos
        finally:
            doc.close()

    def _numbers(self, doc: pymupdf.Document, wanted: list[int] | None) -> list[int]:
        if not wanted:
            return list(range(1, doc.page_count + 1))
        bad = [n for n in wanted if not 1 <= n <= doc.page_count]
        if bad:
            raise InputError(f"{self.path}: page(s) {bad} out of range 1-{doc.page_count}")
        return sorted(set(wanted))

    def _census(self, doc: pymupdf.Document, numbers: list[int], cache: FingerprintCache):
        """Pass 1: fonts, per-page facts, ToUnicode values seen per fingerprint, and the dots that
        unmapped bodies of dot fonts carry (``glyphs/dots.py``)."""
        fonts: dict[int, PdfFont] = {}
        dots: dict[str, Counter] = {}
        extents: dict = {}
        scans: list[_PageScan] = []
        labels: dict[tuple[int, str], Counter] = {}
        gid_labels: dict[int, dict[int, Counter]] = {}
        for n in numbers:
            page = doc[n - 1]
            warn: list[ExtractionWarning] = []
            try:
                for entry in page.get_fonts(full=True):
                    if entry[0] not in fonts:
                        fonts[entry[0]] = load_pdf_font(doc, entry)
                glyphs, unmatched = page_glyphs(page, fonts, cache)
                raw = page.get_text("text")
            except Exception as exc:  # one broken page must not stop the document (FR-57)
                warn.append(ExtractionWarning("page-failed", f"page could not be read: {exc}", n))
                glyphs, unmatched, raw = [], set(), ""
            if any(g.unicode in DOTS for g in glyphs):
                faces = {x: f.face for x, f in fonts.items()}
                collect_evidence(glyphs, faces, clean_unicode, dots, extents)
            for name in sorted(unmatched):
                warn.append(ExtractionWarning("font-unmatched", f"no font program matched span font {name!r}", n))
            visible = 0
            for g in glyphs:
                if g.invisible:
                    continue
                visible += 1
                if g.unicode and g.font_xref is not None:
                    gid_labels.setdefault(g.font_xref, {}).setdefault(g.gid, Counter())[g.unicode] += 1
                    if g.fingerprint:
                        labels.setdefault((g.font_xref, g.fingerprint), Counter())[g.unicode] += 1
            images, share = _image_share(page)
            scans.append(
                _PageScan(
                    n,
                    round(page.rect.width, 2),
                    round(page.rect.height, 2),
                    raw,
                    images,
                    share,
                    visible,
                    bool(glyphs),
                    warn,
                    frozenset(g.font_xref for g in glyphs if not g.invisible and g.font_xref is not None),
                )
            )
        self._dot_sample(doc, numbers, fonts, cache, dots, extents)
        return fonts, scans, labels, gid_labels, dots

    def _dot_sample(self, doc, numbers, fonts, cache, dots: dict[str, Counter], extents: dict) -> None:
        """Add the dots that bodies carry on pages spread over the whole document when only some
        pages are converted: one page seldom shows enough to tell a feh from a tooth. Producers
        embed a subset per page; the evidence is pooled by fingerprint, so other pages' subsets
        count. Their fonts are loaded apart and never join the census."""
        if len(numbers) >= doc.page_count or not any(dot_font(f.chars) for f in fonts.values()):
            return
        others: dict[int, PdfFont] = dict(fonts)
        step = max(1, doc.page_count / PROBE_PAGES)
        wanted = set(numbers)
        for n in sorted({int(i * step) + 1 for i in range(min(doc.page_count, PROBE_PAGES))} - wanted):
            try:
                page = doc[n - 1]
                for entry in page.get_fonts(full=True):
                    if entry[0] not in others:
                        others[entry[0]] = load_pdf_font(doc, entry)
                glyphs, _ = page_glyphs(page, others, cache, collect=False)
            except Exception:  # evidence only; a broken page is reported when it is converted
                continue
            if any(g.unicode in DOTS for g in glyphs):
                collect_evidence(glyphs, {x: f.face for x, f in others.items()}, clean_unicode, dots, extents)

    def _extract(
        self,
        doc: pymupdf.Document,
        keep_glyphs: bool,
        wanted: list[int] | None,
        progress: Callable[[int, int], None] | None = None,
    ) -> Document:
        numbers = self._numbers(doc, wanted)
        if progress:
            progress(0, len(numbers))
        cache = FingerprintCache()
        fonts, scans, label_counts, gid_labels, dot_counts = self._census(doc, numbers, cache)
        infos = [_font_info(f) for f in fonts.values()]
        checks = _check_maps(fonts, infos, gid_labels)
        readable = _readable_maps(fonts, infos, gid_labels) - checks.keys()
        legacy = _legacy_tables(fonts, infos, label_counts, gid_labels, lambda: self.lexicon)
        classes = {fi.xref: fi.font_class for fi in infos}
        atlas = _near_atlas(self.atlas, fonts, classes, cache)
        # dots may sit on bodies drawn from a sibling subset whose map has no dot symbols
        bodies = body_letters(dot_counts) if any(dot_font(f.chars) for f in fonts.values()) else None
        contexts = {
            x: FontContext(
                x,
                classes[x],
                f.face,
                map_check=checks.get(x),
                map_readable=x in readable,
                legacy=legacy.get(x),
                dots=bodies,
            )
            for x, f in fonts.items()
        }
        for x, pairs in _mark_pairs(fonts, classes, gid_labels).items():
            contexts[x].mark_pairs = pairs
        for x, check in checks.items():
            contexts[x].map_letters = _map_letters(check.good, gid_labels.get(x, {}))
        resolver = Resolver(atlas, document_labels(label_counts, classes), contexts, self.review_labels)
        verifier = Verifier(atlas, {x: f.face for x, f in fonts.items()})

        warnings: list[ExtractionWarning] = []
        pua = _pua_variables(fonts, infos, gid_labels, cache)
        pua += _unknown_variables(resolver, fonts, gid_labels, cache)
        self._choose_letters(doc, scans, fonts, cache, resolver, infos, warnings, pua)
        self._ocr_notes = []
        out_pages: list[Page] = []
        laid_out: list[tuple[Page, list[LineBox]]] = []
        for scan in scans:
            page = Page(
                number=scan.number,
                method=PageMethod.RAW,
                width=scan.width,
                height=scan.height,
                glyph_count=scan.visible,
                image_count=scan.images,
                raw=scan.raw,
                warnings=scan.warnings,
            )
            boxes = None
            if self.ocr == "always" and (scan.images or scan.any_glyphs):
                boxes = self._ocr_page(doc, page, "--ocr always")
            if boxes is not None:
                pass
            elif not scan.visible:
                page.method = PageMethod.NO_TEXT
                if scan.image_share >= SCANNED_IMAGE_SHARE:
                    page.warnings.append(
                        ExtractionWarning(
                            "scanned", "page is an image without a text layer; OCR is needed", scan.number
                        )
                    )
                elif scan.any_glyphs:
                    page.warnings.append(
                        ExtractionWarning(
                            "invisible-text", "page has only invisible text (an existing OCR layer?)", scan.number
                        )
                    )
                if keep_glyphs and scan.any_glyphs:
                    page.glyphs, _ = page_glyphs(doc[scan.number - 1], fonts, cache, collect=False)
                if self.ocr == "auto" and scan.image_share >= SCANNED_IMAGE_SHARE:
                    boxes = self._ocr_page(doc, page, f"scanned: images cover {scan.image_share:.0%} of the page")
            elif not any(w.code == "page-failed" for w in scan.warnings):
                boxes = self._resolve_page(doc, page, fonts, cache, resolver, verifier, keep_glyphs)
                why = next((w for w in page.warnings if w.code in ("low-coverage", "resolve-failed")), None)
                if boxes is None and self.ocr == "auto" and why is not None:
                    boxes = self._ocr_page(doc, page, f"{why.code}: {why.message}")
                if page.method is PageMethod.RAW and why is not None and why.code == "low-coverage":
                    self._withhold(page)
            if boxes:
                laid_out.append((page, boxes))
            out_pages.append(page)
            warnings.extend(page.warnings)
            if progress:
                progress(len(out_pages), len(scans))

        try:
            structure(laid_out)
        except Exception as exc:  # structure only groups lines; the text layers stay without it
            warnings.append(ExtractionWarning("structure-failed", f"paragraph detection failed: {exc}"))
        for fi in infos:
            if fi.font_class in NEEDS_RECOVERY:
                warnings.append(
                    ExtractionWarning(
                        f"font-{fi.font_class.value.lower()}",
                        f"{fi.name}: class {fi.font_class.value} ({fi.evidence})",
                    )
                )
        meta = {k: v for k, v in (doc.metadata or {}).items() if v}
        warnings.extend(self._ocr_notes)
        tools = self._tools(any(p.ocr for p in out_pages))
        return Document(
            path=str(self.path),
            page_count=doc.page_count,
            metadata=meta,
            fonts=infos,
            pages=out_pages,
            warnings=warnings,
            tools=tools,
        )

    def _tools(self, ocr_used: bool) -> dict:
        """Versions, data files and settings behind the text, so a run can be repeated."""
        from . import __version__

        tools: dict = {"kurdpdf": __version__}
        if commit := _source_commit():
            tools["commit"] = commit
        if self.orthography:
            tools["zimankit"] = zimankit_version()
        if self._provider is not None and ocr_used:
            tools["ocr"] = f"{self._provider.name} {self._provider.version} ({self._provider.lang})"
        if self._lexicon is not None:
            tools["lexicon"] = f"{self._lexicon.source} ({len(self._lexicon)} words)"
        if self._kmr is not None:
            tools["lexicon-kmr"] = f"{self._kmr.source} ({len(self._kmr)} words)"
        data: dict = {}
        if self._atlas is not None:
            data["atlas"] = [_file_record(path, "entries", n) for path, n in self._atlas.sources]
        for key, lexicon in (("lexicon", self._lexicon), ("lexicon-kmr", self._kmr)):
            if lexicon is not None and lexicon.source != "fallback":
                data[key] = _file_record(lexicon.source, "words", len(lexicon))
        if self.review_labels is not None:
            if self._labels_path:
                data["review-labels"] = _file_record(self._labels_path, "labels", len(self.review_labels))
            else:  # given as a dict: its content's hash
                blob = json.dumps(self.review_labels, sort_keys=True, ensure_ascii=False).encode()
                data["review-labels"] = {
                    "path": "",
                    "sha256": hashlib.sha256(blob).hexdigest(),
                    "labels": len(self.review_labels),
                }
        tools["data"] = data
        tools["config"] = {
            "orthography": dict(self.orthography.rules) if self.orthography else False,
            "language": self.language,
            "min_verification": self.min_verification,
            "min_known_words": self.min_known_words,
            "min_coverage": self.min_coverage,
            "ocr": self.ocr,
            "ocr_lang": self.ocr_lang,
            "ocr_preprocess": "auto" if len(self.ocr_chains) > 1 else ",".join(self.ocr_chain),
            "tessdata": str(self.tessdata) if self.tessdata else "",
            "tables": self.tables,
            "mark_unresolved": self.mark_unresolved,
        }
        return tools

    def _text_layer(self, page: Page) -> None:
        """The text layer and the languages of the page's lines (FR-54)."""
        if not page.resolved:
            return
        found: list[str] = []
        if self.orthography is not None:
            try:
                page.text, found = self.orthography.page_lines(page.resolved, lambda: self.lexicon)
            except Exception as exc:  # the text layer is optional; the resolved layer stays
                page.warnings.append(
                    ExtractionWarning("orthography-failed", f"orthography rules failed: {exc}", page.number)
                )
        elif self.language != "off":
            try:
                found = Orthography(language=self.language).languages(page.resolved, lambda: self.lexicon)
            except Exception as exc:  # language ID only tags the text
                page.warnings.append(
                    ExtractionWarning("language-failed", f"language identification failed: {exc}", page.number)
                )
        page.languages = {}
        for lang in found:
            if lang:
                page.languages[lang] = page.languages.get(lang, 0) + 1
        page.line_languages = found if self.language != "off" else []
        self._known_words(page)

    @staticmethod
    def _withhold(page: Page) -> None:
        """A page too little of which was read gives no text rather than its raw layer: the raw
        text of legacy and unmatched fonts is mojibake. The raw layer stays (``--layer raw``)."""
        page.resolved = page.text = ""
        page.warnings.append(
            ExtractionWarning(
                "text-withheld",
                "the page's text was left out of the resolved and text layers; run OCR (--ocr auto with "
                "Tesseract) or use --layer raw for the PDF's own text",
                page.number,
            )
        )

    def _ocr_page(self, doc, page: Page, reason: str = "") -> list[LineBox] | None:
        """Whole-page OCR (FR-60). The resolved and text layers come from OCR; raw is kept.

        Returns the line boxes for paragraph detection, or None when OCR could not run.
        """
        prov = self._ocr()
        if prov is None:
            return None
        n = page.number
        try:
            lines, info = self._read_ocr_page(prov, doc[n - 1])
        except Exception as exc:  # OcrError, a timeout or an image that will not render
            page.warnings.append(ExtractionWarning("ocr-failed", f"OCR failed: {exc}", n))
            return None
        info.reason = reason
        page.ocr, page.method = info, PageMethod.OCR
        page.coverage = page.verification = None
        page.text, page.languages, page.line_languages = None, {}, []
        page.warnings = [w for w in page.warnings if w.code not in OCR_REPLACES]
        page.resolved = "\n".join(ln.text for ln in lines)
        self._text_layer(page)
        if not lines:
            page.warnings.append(ExtractionWarning("ocr-empty", "OCR found no text on the page", n))
        elif info.confidence < LOW_OCR_CONFIDENCE:
            page.warnings.append(
                ExtractionWarning(
                    "low-ocr-confidence", f"mean OCR confidence is {info.confidence:.0%}; the text may be wrong", n
                )
            )
        return [
            LineBox(
                ln.text,
                ln.bbox[3],
                ln.bbox[0],
                ln.bbox[2],
                ln.bbox[1],
                ln.bbox[3],
                round(ln.bbox[3] - ln.bbox[1], 2),
                ln.rtl,
            )
            for ln in lines
        ]

    @staticmethod
    def _weak_lines(lines) -> tuple[list[int], list[tuple[float, float, float, float]], int]:
        """Indexes and boxes of the lines with too many unresolved glyphs, and the number of lines with glyphs."""
        weak, boxes, total = [], [], 0
        for i, line in enumerate(lines):
            glyphs = [g for it in line.items for g in it.glyphs if not g.invisible and g.source != "blank"]
            if not glyphs:
                continue
            total += 1
            bad = sum(g.source is None for g in glyphs)
            if bad >= REGION_MIN_GLYPHS and bad / len(glyphs) > REGION_UNRESOLVED:
                weak.append(i)
                boxes.append(
                    (
                        min(g.bbox[0] for g in glyphs),
                        min(g.bbox[1] for g in glyphs),
                        max(g.bbox[2] for g in glyphs),
                        max(g.bbox[3] for g in glyphs),
                    )
                )
        return weak, boxes, total

    def _ocr_lines(self, doc, page: Page, lines, weak: list[int], boxes) -> set[int]:
        """Read the weak lines by OCR and put the result in their text (FR-60).

        Returns the indexes of the lines that now hold OCR text.
        """
        prov = self._ocr() if weak else None
        if prov is None:
            return set()
        try:
            found = read_lines(prov, doc[page.number - 1], boxes, self.ocr_chain)
        except Exception as exc:  # the resolved text of these lines stays
            page.warnings.append(ExtractionWarning("ocr-failed", f"OCR of single lines failed: {exc}", page.number))
            return set()
        done = {i: ln for i, ln in zip(weak, found, strict=True) if ln is not None}
        for i, ln in done.items():
            lines[i].text, lines[i].rtl = ln.text, ln.rtl
        if done:
            page.ocr = ocr_info(prov, self.ocr_chain, list(done.values()), len(weak))
            page.ocr.reason = f"{len(weak)} line(s) with mostly unresolved glyphs"
        return set(done)

    def _verify(self, page: Page, lines, verifier: Verifier) -> None:
        """Shape-back score for the page, and a warning for lines below the threshold (FR-50, FR-51)."""
        matched = total = low = 0
        try:
            for line in lines:
                m, t = verifier.line(line)
                matched += m
                total += t
                if t >= MIN_LINE_GLYPHS and m / t < self.min_verification:
                    low += 1
        except Exception as exc:  # verification is a check, never a reason to lose the text
            page.warnings.append(
                ExtractionWarning("verify-failed", f"shape-back verification failed: {exc}", page.number)
            )
            return
        page.verification = round(matched / total, 4) if total else None
        if low:
            page.warnings.append(
                ExtractionWarning(
                    "low-verification",
                    f"{low} line(s) scored below {self.min_verification:.2f} when shaped back; their text may be wrong",
                    page.number,
                )
            )

    def _grids(self, pdf_page, page: Page) -> list:
        """Ruled grids on the page; a failure only means no tables on it."""
        if not self.tables:
            return []
        try:
            return find_grids(pdf_page)
        except Exception as exc:
            page.warnings.append(ExtractionWarning("tables-failed", f"table detection failed: {exc}", page.number))
            return []

    @staticmethod
    def _frames(pdf_page, page: Page) -> list:
        """Drawn frames on the page; a failure only means the page is read without them."""
        try:
            return find_frames(pdf_page)
        except Exception as exc:
            page.warnings.append(ExtractionWarning("frames-failed", f"frame detection failed: {exc}", page.number))
            return []

    @staticmethod
    def _rules(pdf_page, page: Page) -> list:
        """Footnote separator candidates; a failure only means no footnotes on the page."""
        try:
            return find_rules(pdf_page)
        except Exception as exc:
            page.warnings.append(ExtractionWarning("rules-failed", f"rule detection failed: {exc}", page.number))
            return []

    def _choose_letters(
        self,
        doc,
        scans,
        fonts,
        cache,
        resolver: Resolver,
        infos,
        warnings,
        pua: list[tuple[Variable, list[tuple[int, int, str]]]],
    ) -> None:
        """Letters for the glyph groups of broken ToUnicode maps and for private-use glyphs, chosen
        with the word list (FR-34).

        A sample of pages is resolved and ordered with every group drawn as its likeliest letter;
        ``choose_letters`` then keeps the letters the document's words support, and pass 2 uses them.
        Groups left without a letter that the sample drew fewer than ``THIN_SAMPLE`` times get a
        second sample (``_pages_for``): up to ``PROBE_PAGES`` more pages that use their fonts, since a
        rare glyph in one subset per page (004's ڵ under U+E007, 26 subsets) may barely show in the
        first. Only those groups take its choices.
        """
        variables: list[Variable] = []
        var_of: dict[tuple[int, int], int] = {}
        members: list[list[tuple[int, int, str]]] = []  # variable -> (font xref, glyph id, form)
        groups = [
            (var, [(x, gid, form) for gid, form in var.forms.items()])
            for x, ctx in resolver.fonts.items()
            for var in (ctx.map_check.variables if ctx.map_check else [])
        ]
        for var, pairs in groups + pua:
            for x, gid, _ in pairs:
                var_of[(x, gid)] = len(variables)
            members.append(pairs)
            variables.append(var)
        if not variables:
            return
        names = {fi.xref: fi.name for fi in infos}
        targets = {x for pairs in members for x, _, _ in pairs}
        if self.lexicon.source == "fallback":
            for x in sorted(targets):
                warnings.append(
                    ExtractionWarning(
                        "wordlist-needed",
                        f"{names.get(x, x)}: letters its ToUnicode map leaves open can be chosen with a word list; "
                        "import one with: kurdpdf lexicon import <file>",
                    )
                )
            return
        pages = [s.number for s in scans if s.fonts & targets]
        if len(pages) < PROBE_PAGES and len(scans) < doc.page_count:
            pages = sorted(pages + self._pages_using(doc, targets, {s.number for s in scans}))
        step = max(1, len(pages) / PROBE_PAGES)
        sample = sorted({pages[int(i * step)] for i in range(min(len(pages), PROBE_PAGES))})
        for var, pairs in zip(variables, members, strict=True):  # first candidates while the sample is read
            for x, gid, form in pairs:
                ctx = resolver.fonts[x]
                ctx.choices = ctx.choices or {}
                ctx.choices[gid] = (var.candidates[0], form)
                ctx._dotted.clear()  # dotted siblings may stand on the chosen letters
        ordered = []
        seen: Counter = Counter()  # variable -> glyphs drawn in the sample
        try:
            for n in sample:
                glyphs, _ = page_glyphs(doc[n - 1], fonts, cache, collect=False)
                resolver.resolve_page(glyphs)
                seen.update(v for g in glyphs if (v := var_of.get((g.font_xref, g.gid))) is not None)
                ordered.append(order_page(glyphs))
            chosen = choose_letters(ordered, var_of, variables, self.lexicon)
            missing = [v for v in range(len(variables)) if v not in chosen and seen[v] < THIN_SAMPLE]
            more = self._pages_for(doc, scans, {x for v in missing for x, _, _ in members[v]}, set(sample))
            if more:
                for n in more:
                    glyphs, _ = page_glyphs(doc[n - 1], fonts, cache, collect=False)
                    resolver.resolve_page(glyphs)
                    ordered.append(order_page(glyphs))
                again = choose_letters(ordered, var_of, variables, self.lexicon)
                chosen.update({v: again[v] for v in missing if v in again})
        except Exception as exc:  # the groups then stay unresolved, as without a word list
            warnings.append(ExtractionWarning("wordlist-failed", f"choosing letters with the word list failed: {exc}"))
            chosen = {}
        for x in targets:
            resolver.fonts[x].choices = {}
            resolver.fonts[x]._dotted.clear()
        for v, letter in chosen.items():
            for x, gid, form in members[v]:
                resolver.fonts[x].choices[gid] = (letter, form)

    @staticmethod
    def _pages_for(doc, scans, xrefs: set[int], skip: set[int]) -> list[int]:
        """Up to ``PROBE_PAGES`` pages (not in ``skip``) that use one of the fonts, spread over them:
        pages already scanned by their fonts, the rest of the document by its font lists."""
        if not xrefs:
            return []
        known = {s.number: s.fonts for s in scans}
        pages = []
        for n in range(1, doc.page_count + 1):
            if n in skip:
                continue
            if n in known:
                if known[n] & xrefs:
                    pages.append(n)
                continue
            try:
                if any(entry[0] in xrefs for entry in doc[n - 1].get_fonts()):
                    pages.append(n)
            except Exception:  # evidence only; a broken page is reported when it is converted
                continue
        step = max(1, len(pages) / PROBE_PAGES)
        return sorted({pages[int(i * step)] for i in range(min(len(pages), PROBE_PAGES))})

    @staticmethod
    def _pages_using(doc, xrefs: set[int], skip: set[int]) -> list[int]:
        """Pages spread over the document (not in ``skip``) that use one of the fonts: when only
        some pages are converted, they show the word list enough of the fonts' words."""
        step = max(1, doc.page_count / PROBE_PAGES)
        out = []
        for n in sorted({int(i * step) + 1 for i in range(min(doc.page_count, PROBE_PAGES))} - skip):
            try:
                if any(entry[0] in xrefs for entry in doc[n - 1].get_fonts()):
                    out.append(n)
            except Exception:  # evidence only; a broken page is reported when it is converted
                continue
        return out

    def _resolve_page(
        self, doc, page: Page, fonts, cache, resolver: Resolver, verifier: Verifier, keep_glyphs: bool
    ) -> list[LineBox] | None:
        """Pass 2 for one page: resolve glyphs, order them, verify, choose the page method.

        Returns the line boxes behind ``page.resolved`` for paragraph detection, or None.
        """
        n = page.number
        try:
            glyphs, _ = page_glyphs(doc[n - 1], fonts, cache, collect=False)
            stats = resolver.resolve_page(glyphs)
            pdf_page = doc[n - 1]
            lines = order_page(glyphs, self.mark_unresolved, self._grids(pdf_page, page), self._frames(pdf_page, page))
        except Exception as exc:  # keep the raw layer when recovery fails on one page (FR-57)
            page.warnings.append(ExtractionWarning("resolve-failed", f"glyph resolution failed: {exc}", n))
            return None
        page.sources = dict(stats.sources.most_common())
        page.coverage = round(1 - stats.unresolved / stats.countable, 4) if stats.countable else None
        if keep_glyphs:
            page.glyphs = glyphs
        if page.coverage is not None and page.coverage < self.min_coverage:
            page.method = PageMethod.RAW
            page.warnings.append(
                ExtractionWarning(
                    "low-coverage",
                    f"only {page.coverage:.0%} of the glyphs could be resolved (below {self.min_coverage:.0%})"
                    + _unread_fonts(glyphs, resolver, fonts),
                    n,
                )
            )
            return None
        if any(g.alternatives for g in glyphs):
            settled = settle(lines, self.lexicon)
            if settled.glyphs:
                page.sources = dict(
                    Counter(
                        g.source for g in glyphs if not g.invisible and g.source not in (None, "blank")
                    ).most_common()
                )
            if settled.undecided:
                page.warnings.append(
                    ExtractionWarning(
                        "ambiguous",
                        f"{settled.undecided} word(s) with glyphs that draw more than one letter "
                        "were not found in the word list; the Sorani default was kept",
                        n,
                    )
                )
        read: set[int] = set()
        if self.ocr == "auto":
            weak, weak_boxes, total = self._weak_lines(lines)
            if weak and len(weak) > PAGE_OCR_SHARE * total:
                ocr_boxes = self._ocr_page(doc, page, f"{len(weak)} of {total} lines with mostly unresolved glyphs")
                if ocr_boxes is not None:
                    return ocr_boxes
            read = self._ocr_lines(doc, page, lines, weak, weak_boxes)
        boxes = line_boxes(lines)
        attach_rules(boxes, self._rules(doc[n - 1], page))
        page.resolved = "\n".join(b.text for b in boxes)
        self._verify(page, [ln for i, ln in enumerate(lines) if i not in read], verifier)
        self._latin_agreement(page, glyphs, {x: ctx.font_class for x, ctx in resolver.fonts.items()})
        self._text_layer(page)
        only_map = set(page.sources) <= {"tounicode"} and not stats.replaced and not stats.partial
        page.method = PageMethod.UNICODE if only_map else PageMethod.RECOVERED
        unresolved = stats.unresolved
        if read:
            page.method = PageMethod.MIXED
            covered = [
                g for i in read for it in lines[i].items for g in it.glyphs if not g.invisible and g.source != "blank"
            ]
            page.sources["ocr"] = len(covered)
            unresolved -= sum(g.source is None for g in covered)
        if unresolved:
            page.warnings.append(
                ExtractionWarning(
                    "unresolved",
                    f"{unresolved} glyph(s) could not be resolved"
                    + (" and are marked U+FFFD" if self.mark_unresolved else " and were left out"),
                    n,
                )
            )
        if stats.replaced:
            page.warnings.append(
                ExtractionWarning(
                    "tounicode-corrected", f"{stats.replaced} ToUnicode value(s) contradicted the glyph outline", n
                )
            )
        return boxes
