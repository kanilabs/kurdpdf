"""The review folder: scan records, cropped renders, the review log and the labels.

Layout (default ``temp/review/``, which git ignores)::

    README.md            this layout, written when the folder is made
    scans/<file>.json    one per PDF: file, hashes, tool version, fonts, pages, glyphs, occurrences
    crops/<file>/N.png   renders of the text around some occurrences
    reviews.jsonl        append-only log of every decision, with what was known when it was made
    labels.json          the current decision per outline (what ``--review-labels`` reads)
    checks.json          the last ``kurdpdf review check``: does the engine alone agree?

``<file>`` is the first 16 hex digits of the PDF's SHA-256, so a renamed file keeps its records and
an edited file gets new ones. A key is the outline fingerprint, or ``nofp-<file>-<xref>-<gid>`` for
glyphs without an outline (recorded for review, never applied automatically).
"""

from __future__ import annotations

import json
import os
import re
import threading
import unicodedata
from datetime import UTC, datetime
from pathlib import Path

from .. import __version__

DEFAULT_DIR = Path("temp/review")
STATUSES = ("resolved", "ignore", "unsure")
MAX_CHARS = 16  # characters one glyph may stand for (ligatures such as الله)
MAX_NOTE = 2000
FILE_ID = re.compile(r"^[0-9a-f]{16}$")
CROP_NAME = re.compile(r"^[0-9]{1,6}\.png$")
ALLOWED_FORMAT = {"‌", "‍", "‎", "‏"}  # ZWNJ, ZWJ and direction marks may be labels

README = __doc__.split("\n\n", 1)[1]


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def parse_codepoints(text: str) -> str:
    """``U+0647 U+0651``, ``0647,0651``, ``\\u0647``, ``0x647`` or ``1607`` -> the characters.

    Hex is the default; a token of decimal digits only is hex too unless it starts with ``#``
    (``#1607``). Raises ValueError for a token that is no code point.
    """
    chars = []
    for token in re.split(r"(?:[\s,;]|(?<![uU])\+)+", text.strip()):
        if not token:
            continue
        t = token.lower()
        if t.startswith("#"):
            base, t = 10, t[1:]
        else:
            base = 16
            for prefix in ("u+", "\\u", "\\x", "0x", "u"):
                if t.startswith(prefix):
                    t = t[len(prefix) :]
                    break
        try:
            cp = int(t, base)
        except ValueError:
            raise ValueError(f"{token!r} is not a code point; write it like U+0647") from None
        if not 0 <= cp <= 0x10FFFF or 0xD800 <= cp <= 0xDFFF:
            raise ValueError(f"{token!r} is outside Unicode")
        chars.append(chr(cp))
    return "".join(chars)


def check_chars(chars: str) -> str:
    """The label as given; ValueError when it is too long or holds control characters."""
    if len(chars) > MAX_CHARS:
        raise ValueError(f"a glyph stands for at most {MAX_CHARS} characters")
    for c in chars:
        cat = unicodedata.category(c)
        if (cat in ("Cc", "Cs", "Cn", "Co") or (cat == "Cf" and c not in ALLOWED_FORMAT)) and c != " ":
            raise ValueError(f"U+{ord(c):04X} cannot be a label")
    return chars


def describe(chars: str) -> list[dict]:
    """Code point and Unicode name of each character."""
    return [{"cp": f"U+{ord(c):04X}", "name": unicodedata.name(c, ""), "char": c} for c in chars]


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def load_labels(path: str | Path) -> dict[str, str]:
    """Fingerprint -> characters of the outlines reviewed as ``resolved`` in a labels.json."""
    p = Path(path)
    if p.is_dir():
        p = p / "labels.json"
    data = json.loads(p.read_text(encoding="utf-8"))
    out = {}
    for label in data.get("labels", {}).values():
        fp, chars = label.get("fingerprint"), label.get("chars", "")
        if label.get("status") == "resolved" and fp and chars:
            out[fp] = check_chars(chars)
    return out


class ReviewStore:
    def __init__(self, root: str | Path = DEFAULT_DIR) -> None:
        self.root = Path(root)
        self.scans_dir = self.root / "scans"
        self.crops_dir = self.root / "crops"
        self.log_path = self.root / "reviews.jsonl"
        self.labels_path = self.root / "labels.json"
        self.checks_path = self.root / "checks.json"
        self._lock = threading.Lock()

    def init(self) -> None:
        self.scans_dir.mkdir(parents=True, exist_ok=True)
        self.crops_dir.mkdir(parents=True, exist_ok=True)
        readme = self.root / "README.md"
        if not readme.exists():
            readme.write_text("# KurdPDF glyph review\n\n" + README, encoding="utf-8")

    # -- scans ----------------------------------------------------------------------------------

    def scan_path(self, file_id: str) -> Path:
        if not FILE_ID.match(file_id):
            raise ValueError(f"bad file id {file_id!r}")
        return self.scans_dir / f"{file_id}.json"

    def crop_dir(self, file_id: str) -> Path:
        if not FILE_ID.match(file_id):
            raise ValueError(f"bad file id {file_id!r}")
        return self.crops_dir / file_id

    def crop_file(self, file_id: str, name: str) -> Path | None:
        """A crop's path, or None for names that are no crop (no path tricks get through)."""
        if not FILE_ID.match(file_id) or not CROP_NAME.match(name):
            return None
        path = self.crops_dir / file_id / name
        return path if path.is_file() else None

    def write_scan(self, record: dict) -> None:
        _write(self.scan_path(record["file"]["id"]), record)

    def scan(self, file_id: str) -> dict | None:
        path = self.scan_path(file_id)
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None

    def scans(self) -> list[dict]:
        if not self.scans_dir.is_dir():
            return []
        return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(self.scans_dir.glob("*.json"))]

    # -- decisions ------------------------------------------------------------------------------

    def labels(self) -> dict[str, dict]:
        if not self.labels_path.is_file():
            return {}
        return json.loads(self.labels_path.read_text(encoding="utf-8")).get("labels", {})

    def log(self, limit: int | None = None, key: str | None = None) -> list[dict]:
        """Review log entries, newest first."""
        if not self.log_path.is_file():
            return []
        rows = [json.loads(line) for line in self.log_path.read_text(encoding="utf-8").splitlines() if line.strip()]
        if key is not None:
            rows = [r for r in rows if r.get("key") == key]
        rows.reverse()
        return rows[:limit] if limit else rows

    def decide(self, key: str, status: str, chars: str, note: str, item: dict) -> dict | None:
        """Record a decision (``status`` in STATUSES) or, with status ``reset``, drop it.

        ``item`` is the aggregated item, kept with the label so that each label says where its
        outline was seen. Returns the new label (None after a reset).
        """
        if status not in (*STATUSES, "reset"):
            raise ValueError(f"status must be one of {', '.join(STATUSES)} or reset")
        chars = check_chars(chars) if status == "resolved" else ""
        if status == "resolved" and not chars:
            raise ValueError("give the characters or code points the glyph draws")
        if len(note) > MAX_NOTE:
            raise ValueError(f"the note is longer than {MAX_NOTE} characters")
        where = {
            "fingerprint": item.get("fingerprint"),
            "kind": item.get("kind"),
            "fonts": sorted({f["name"] for f in item.get("fonts", [])}),
            "classes": sorted({f["class"] for f in item.get("fonts", [])}),
            "gids": item.get("gids", []),
            "tounicode": item.get("unicodes", []),
            "files": [f["path"] for f in item.get("files", [])],
            "occurrences": item.get("count", 0),
            "examples": item.get("examples", [])[:5],
        }
        with self._lock:
            labels = self.labels()
            previous = labels.get(key)
            label = None
            if status == "reset":
                labels.pop(key, None)
            else:
                label = {
                    "status": status,
                    "chars": chars,
                    "codepoints": [d["cp"] for d in describe(chars)],
                    "names": [d["name"] for d in describe(chars)],
                    "note": note,
                    "reviewed_at": now(),
                    **where,
                }
                labels[key] = label
            entry = {
                "time": now(),
                "key": key,
                "action": status,
                "chars": chars,
                "codepoints": [d["cp"] for d in describe(chars)],
                "note": note,
                "previous": {"status": previous["status"], "chars": previous["chars"]} if previous else None,
                "kurdpdf": __version__,
                **where,
            }
            self.root.mkdir(parents=True, exist_ok=True)
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            _write(self.labels_path, {"version": 1, "updated": now(), "labels": labels})
        return label

    # -- checks ---------------------------------------------------------------------------------

    def checks(self) -> dict:
        if not self.checks_path.is_file():
            return {}
        return json.loads(self.checks_path.read_text(encoding="utf-8"))

    def write_checks(self, data: dict) -> None:
        _write(self.checks_path, data)

    # -- aggregation ----------------------------------------------------------------------------

    def items(self) -> tuple[dict[str, dict], list[dict]]:
        """Key -> item merged over every scan, and the scans' file summaries."""
        items: dict[str, dict] = {}
        files = []
        for scan in self.scans():
            f = scan["file"]
            fid = f["id"]
            fonts = {x["xref"]: x for x in scan.get("fonts", [])}
            files.append({**f, "scanned_at": scan.get("scanned_at"), "kurdpdf": scan.get("kurdpdf"), **scan["counts"]})
            for key, glyph in scan.get("glyphs", {}).items():
                it = items.setdefault(
                    key,
                    {
                        "key": key,
                        "fingerprint": glyph.get("fingerprint"),
                        "svg": glyph.get("svg", ""),
                        "advance": glyph.get("advance"),
                        "extents": glyph.get("extents"),
                        "kind": "uncertain",
                        "count": 0,
                        "fonts": [],
                        "gids": [],
                        "unicodes": [],
                        "glyph_names": [],
                        "files": [],
                        "pages": 0,
                        "engine": {},
                        "suggestions": {},
                        "examples": [],
                    },
                )
                if not it["svg"] and glyph.get("svg"):
                    it["svg"], it["advance"], it["extents"] = glyph["svg"], glyph.get("advance"), glyph.get("extents")
                for s in glyph.get("suggestions", []):
                    m = it["suggestions"].setdefault(s["chars"], {"chars": s["chars"], "score": 0.0, "reasons": []})
                    m["score"] += s["score"]
                    if s["reason"] not in m["reasons"] and len(m["reasons"]) < 4:
                        m["reasons"].append(s["reason"])
                for n in glyph.get("names", []):
                    if n not in it["glyph_names"]:
                        it["glyph_names"].append(n)
            per_key: dict[str, dict] = {}
            for occ in scan.get("occurrences", []):
                it = items.get(occ["key"])
                if it is None:
                    continue
                it["count"] += 1
                if occ["kind"] == "unresolved":
                    it["kind"] = "unresolved"
                if occ["engine"]:
                    it["engine"][occ["engine"]] = it["engine"].get(occ["engine"], 0) + 1
                if occ["gid"] not in it["gids"]:
                    it["gids"].append(occ["gid"])
                if occ["unicode"] and occ["unicode"] not in it["unicodes"]:
                    it["unicodes"].append(occ["unicode"])
                font = fonts.get(occ["xref"], {"name": "?", "class": "?"})
                fkey = (fid, occ["xref"])
                if not any((x["file"], x["xref"]) == fkey for x in it["fonts"]):
                    it["fonts"].append({"file": fid, "xref": occ["xref"], "name": font["name"], "class": font["class"]})
                pk = per_key.setdefault(occ["key"], {"count": 0, "pages": set()})
                pk["count"] += 1
                pk["pages"].add(occ["page"])
                if len(it["examples"]) < 8 and (occ.get("crop") or len(it["examples"]) < 3):
                    it["examples"].append(
                        {"file": f["path"], "page": occ["page"], "before": occ["before"], "after": occ["after"]}
                    )
            for key, pk in per_key.items():
                items[key]["files"].append({"id": fid, "path": f["path"], "count": pk["count"]})
                items[key]["pages"] += len(pk["pages"])
        for it in items.values():
            it["gids"].sort()
            it["suggestions"] = sorted(it["suggestions"].values(), key=lambda s: (-s["score"], s["chars"]))
        return items, files

    def occurrences(self, key: str, limit: int = 400) -> tuple[list[dict], int]:
        """The occurrences of one key across scans (crops first), and how many there are."""
        out = []
        for scan in self.scans():
            f = scan["file"]
            for occ in scan.get("occurrences", []):
                if occ["key"] == key:
                    out.append({**occ, "file": f["id"], "path": f["path"]})
        out.sort(key=lambda o: (o.get("crop") is None, o["path"], o["page"]))
        return out[:limit], len(out)
