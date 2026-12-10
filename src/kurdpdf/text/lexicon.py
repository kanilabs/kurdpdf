"""The word lists: Sorani settles ambiguity classes (PRD FR-34, FR-54); Sorani and Kurmanji score how
many words of a page are known (``text/quality.py``).

KurdPDF does not ship a word list. ``kurdpdf lexicon import`` reads one the user has (the zimankit
lexicon bundle, a Parquet file with ``word``/``frequency`` columns, or a CSV/TSV/TXT list of words
with optional frequencies) and stores it as ``word<TAB>frequency`` in the user data folder, next to
the source's NOTICE file when it has one. Words are stored in zimankit's ``normalize_word`` form.

Without an imported list a small set of very common function words is used, enough to settle
frequent words such as ``لە`` / ``ڵە`` but nothing more. A bundle also gives the Kurmanji (Latin
script) table, stored beside the Sorani list as ``lexicon-kmr.tsv.gz``; plain lists are imported
for Kurmanji with ``--lang kmr``.
"""

from __future__ import annotations

import csv
import gzip
import io
import os
import tarfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from zimankit.skills_ckb.morphology import CkbAnalyzer
from zimankit.skills_ckb.orthography import normalize_word
from zimankit.skills_kmr.orthography import normalize_word as kmr_normalize_word

from ..config import user_data_dir
from ..errors import InputError

LEXICON_NAME = "lexicon-ckb.tsv.gz"
KMR_LEXICON_NAME = "lexicon-kmr.tsv.gz"
WORDS_MEMBER = "kurdish_words_ckb.parquet"
KMR_WORDS_MEMBER = "kurdish_words_kmr.parquet"
LANGS = ("ckb", "kmr")
MIN_STEM = 3  # letters a stem found by the morphological analyser needs to count
SKIP_TIERS = {"bronze"}  # the bundle's lowest tier is mostly unchecked web text
# The commonest Sorani function words, used only when no word list has been imported.
FALLBACK_WORDS = (
    "و لە کە بە بۆ ئەو ئەم یان لەگەڵ بەڵام هەروەها ئەوە ئەمە لەسەر لەناو دوای پێش هەموو زۆر چونکە "
    "ئێمە ئەوان من تۆ ئەگەر تا هەتا نییە هەیە بوو دەبێت دەکات کرد کراوە کردن خۆی ئێستا یەک دوو سێ "
    "زمان کورد کوردی کوردستان"
).split()


def user_lexicon_path(lang: str = "ckb") -> Path:
    """``$KURDPDF_LEXICON`` (``$KURDPDF_LEXICON_KMR`` for Kurmanji), else the per-user data directory."""
    if lang == "kmr":
        if env := os.environ.get("KURDPDF_LEXICON_KMR"):
            return Path(env)
        return user_data_dir() / KMR_LEXICON_NAME
    if env := os.environ.get("KURDPDF_LEXICON"):
        return Path(env)
    return user_data_dir() / LEXICON_NAME


def key(word: str, lang: str = "ckb") -> str:
    """Lookup form of a word: zimankit's word normalization (orthography, no case or marks)."""
    try:
        return kmr_normalize_word(word) if lang == "kmr" else normalize_word(word)
    except Exception:  # an odd token must not stop the lookup
        return word


@dataclass(slots=True)
class Lexicon:
    words: dict[str, int] = field(default_factory=dict)  # normalized word -> frequency
    source: str = "fallback"
    lang: str = "ckb"  # ckb (Arabic script) or kmr (Latin script)
    _analyzer: CkbAnalyzer | None = field(default=None, repr=False, compare=False)

    def __len__(self) -> int:
        return len(self.words)

    def frequency(self, word: str) -> int:
        """Frequency of ``word`` (0 when unknown); the raw form is tried before the normalized one."""
        return self.words.get(word) or self.words.get(key(word, self.lang), 0)

    def __contains__(self, word: str) -> bool:
        return self.frequency(word) > 0

    def recognises(self, word: str) -> bool:
        """True when the word is listed, or zimankit's analyser finds a listed stem in it (an
        inflected form such as کتێبەکانمان of کتێب)."""
        if self.frequency(word) > 0:
            return True
        if self.lang != "ckb":
            return False
        if self._analyzer is None:
            self._analyzer = CkbAnalyzer(_Analysed(self))
        try:
            best = self._analyzer.best(word)
        except Exception:  # an odd token must not stop the lookup
            return False
        return best is not None and best.lemma != word and len(best.lemma) >= MIN_STEM and best.lemma in self

    @classmethod
    def fallback(cls, lang: str = "ckb") -> Lexicon:
        words = FALLBACK_WORDS if lang == "ckb" else _kmr_function_words()
        n = len(words)
        return cls({key(w, lang): n - i for i, w in enumerate(words)}, "fallback", lang)

    @classmethod
    def load(cls, path: Path, lang: str = "ckb") -> Lexicon:
        words: dict[str, int] = {}
        try:
            with gzip.open(path, "rt", encoding="utf-8") as fh:
                for line in fh:
                    word, _, freq = line.rstrip("\n").partition("\t")
                    if word:
                        words[word] = int(freq or 1)
        except (OSError, ValueError, EOFError) as exc:
            raise InputError(
                f"cannot read word list {path}: {exc}", "Import it again with: kurdpdf lexicon import <file>"
            ) from exc
        return cls(words, str(path), lang)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        with gzip.open(tmp, "wt", encoding="utf-8") as fh:
            for word, freq in sorted(self.words.items(), key=lambda kv: (-kv[1], kv[0])):
                fh.write(f"{word}\t{freq}\n")
        tmp.replace(path)


@dataclass(slots=True)
class _Analysed:
    """The word list as zimankit's analyser expects it (no part-of-speech data)."""

    lexicon: Lexicon

    def __contains__(self, word: str) -> bool:
        return self.lexicon.frequency(word) > 0

    def freq(self, word: str) -> int:
        return self.lexicon.frequency(word)

    def pos_of(self, word: str) -> set[str]:
        return set()

    def gender_of(self, word: str) -> str | None:
        return None


def _kmr_function_words() -> list[str]:
    """zimankit's Kurmanji closed-class words, the Kurmanji fallback."""
    from importlib.resources import files

    try:
        text = files("zimankit.data").joinpath("kmr_function_words.tsv").read_text(encoding="utf-8")
    except OSError, ModuleNotFoundError:
        return []
    return [ln.split("\t", 1)[0] for ln in text.splitlines() if ln and not ln.startswith(("#", "word\t"))]


def load_lexicon(path: str | Path | None = None, lang: str = "ckb") -> Lexicon:
    """The given word list, else the imported one, else the built-in fallback.

    Loaded lists are cached per file and modification time, so a batch reads the file once.
    """
    if path is not None:
        p = Path(path)
        if not p.exists():
            raise InputError(f"word list not found: {p}", "Import one with: kurdpdf lexicon import <file>")
    else:
        p = user_lexicon_path(lang)
        if not p.exists():
            return Lexicon.fallback(lang)
    return _cached(str(p.resolve()), p.stat().st_mtime_ns, lang)


@lru_cache(maxsize=4)
def _cached(path: str, _mtime: int, lang: str = "ckb") -> Lexicon:
    return Lexicon.load(Path(path), lang)


# -- import --------------------------------------------------------------------------------------


def _from_rows(rows: Iterable[tuple[str, int]], lang: str = "ckb") -> dict[str, int]:
    words: dict[str, int] = {}
    for word, freq in rows:
        word = word.strip()
        if not word or any(ch.isspace() for ch in word):
            continue
        k = key(word, lang)
        if k:
            words[k] = words.get(k, 0) + max(int(freq), 1)
    return words


def _text_rows(fh: io.TextIOBase, delimiter: str) -> Iterator[tuple[str, int]]:
    for row in csv.reader(fh, delimiter=delimiter):
        if not row or row[0].startswith("#") or row[0].lower() == "word":
            continue
        freq = 1
        if len(row) > 1:
            try:
                freq = int(float(row[1]))
            except ValueError:
                pass
        yield row[0], freq


def _parquet_rows(data: bytes | Path) -> Iterator[tuple[str, int]]:
    try:
        import pyarrow.parquet as pq
    except ImportError:
        raise InputError(
            "reading Parquet word lists needs pyarrow",
            "Install it with: pip install 'kurdpdf[lexicon]' (or uv sync --extra lexicon)",
        ) from None
    table = pq.read_table(io.BytesIO(data) if isinstance(data, bytes) else data)
    cols = table.column_names
    if "word" not in cols:
        raise InputError(f"Parquet word list has no 'word' column (columns: {', '.join(cols)})")
    words = table.column("word").to_pylist()
    freqs = table.column("frequency").to_pylist() if "frequency" in cols else [1] * len(words)
    tiers = table.column("quality_tier").to_pylist() if "quality_tier" in cols else [None] * len(words)
    for word, freq, tier in zip(words, freqs, tiers, strict=True):
        if word and tier not in SKIP_TIERS:
            yield word, freq or 1


def _read_bundle(path: Path, lang: str = "ckb") -> tuple[dict[str, int], str | None]:
    """The word table of ``lang`` and NOTICE from a zimankit lexicon bundle (``.tar.zst``).

    Members are read by name into memory; nothing is extracted to disk.
    """
    from compression import zstd

    member_name = KMR_WORDS_MEMBER if lang == "kmr" else WORDS_MEMBER
    try:
        with zstd.open(path, "rb") as raw, tarfile.open(fileobj=raw, mode="r|") as tar:
            words_data = notice = None
            for member in tar:
                name = member.name.rsplit("/", 1)[-1]
                if not member.isfile() or name not in (member_name, "NOTICE"):
                    continue
                data = tar.extractfile(member).read()
                if name == member_name:
                    words_data = data
                else:
                    notice = data.decode("utf-8", "replace")
    except (OSError, tarfile.TarError, zstd.ZstdError) as exc:
        raise InputError(f"cannot read word list bundle {path}: {exc}") from exc
    if words_data is None:
        raise InputError(f"{path} has no {member_name}", "Pass a zimankit lexicon bundle or a word list file.")
    return _from_rows(_parquet_rows(words_data), lang), notice


def import_lexicon(src: Path, dest: Path | None = None, lang: str = "ckb") -> tuple[Path, int]:
    """Read a word list in any supported format and store it for KurdPDF. Returns (path, word count).

    ``lang`` is ckb (Sorani, the default) or kmr (Kurmanji); a bundle gives that language's table.
    """
    if lang not in LANGS:
        raise InputError(f"unknown word list language {lang!r}", f"Use one of: {', '.join(LANGS)}")
    if not src.is_file():
        raise InputError(f"word list not found: {src}")
    dest = dest or user_lexicon_path(lang)
    name = src.name.lower()
    notice = None
    if name.endswith(".tar.zst"):
        words, notice = _read_bundle(src, lang)
    elif name.endswith(".parquet"):
        words = _from_rows(_parquet_rows(src), lang)
    else:
        opener = gzip.open if name.endswith(".gz") else open
        base = name.removesuffix(".gz")
        delimiter = "," if base.endswith(".csv") else "\t"
        try:
            with opener(src, "rt", encoding="utf-8") as fh:
                words = _from_rows(_text_rows(fh, delimiter), lang)
        except (OSError, UnicodeDecodeError, csv.Error) as exc:
            raise InputError(f"cannot read word list {src}: {exc}") from exc
        sibling = src.with_name("NOTICE")
        notice = sibling.read_text(encoding="utf-8", errors="replace") if sibling.is_file() else None
    if not words:
        raise InputError(f"no words found in {src}")
    Lexicon(words, str(dest), lang).save(dest)
    notice_path = dest.with_name(dest.name.split(".")[0] + ".NOTICE")
    if notice:
        notice_path.write_text(notice, encoding="utf-8")
    elif notice_path.exists():
        notice_path.unlink()
    return dest, len(words)
