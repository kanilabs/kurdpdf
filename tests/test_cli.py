import json
import shutil

import pytest

from kurdpdf.cli import _normalize_argv, main


def test_help_levels(capsys):
    with pytest.raises(SystemExit) as e:
        main(["-h"])
    assert e.value.code == 0
    out = capsys.readouterr().out
    assert "quick start:" in out and "exit codes:" in out and "uv tool install kurdpdf" in out
    with pytest.raises(SystemExit):
        main(["convert", "-h"])
    assert "Example: --format" in " ".join(capsys.readouterr().out.split())
    assert main(["--raw", "manual"]) == 0
    assert "# KurdPDF manual" in capsys.readouterr().out


def test_no_command_prints_help(capsys):
    assert main([]) == 2


def test_shortcut():
    assert _normalize_argv(["a.pdf"]) == ["convert", "a.pdf"]
    assert _normalize_argv(["--raw", "a.pdf", "--format", "json"]) == ["--raw", "convert", "a.pdf", "--format", "json"]
    assert _normalize_argv(["--view", "console", "inspect", "a.pdf"]) == ["--view", "console", "inspect", "a.pdf"]
    assert _normalize_argv(["-h"]) == ["-h"]


def test_convert_writes_and_refuses_overwrite(latin_pdf, tmp_path):
    out = tmp_path / "out"
    assert main(["--raw", str(latin_pdf), "--format", "txt,json", "--out", str(out)]) == 0
    assert (out / "latin.txt").read_text(encoding="utf-8").startswith("Hello Kurdish world")
    assert json.loads((out / "latin.json").read_text(encoding="utf-8"))["document"]["page_count"] == 2
    assert main(["--raw", "convert", str(latin_pdf), "--out", str(out)]) == 5
    assert main(["--raw", "convert", str(latin_pdf), "--out", str(out), "--overwrite"]) == 0


def test_batch_continues_after_failure(latin_pdf, tmp_path):
    bad = tmp_path / "bad.pdf"
    bad.write_text("nope")
    assert main(["--raw", "convert", str(bad), str(latin_pdf), "--out", str(tmp_path / "o")]) == 1
    assert (tmp_path / "o" / "latin.txt").exists()


def test_folder_input(latin_pdf, tmp_path):
    assert main(["--raw", "convert", str(latin_pdf.parent), "--out", str(tmp_path / "o2")]) == 0
    assert (tmp_path / "o2" / "latin.txt").exists()


def test_input_errors_exit_3(tmp_path, capsys):
    f = tmp_path / "x.pdf"
    f.write_text("hi")
    assert main(["--raw", "inspect", str(f)]) == 3
    err = " ".join(capsys.readouterr().err.split())  # the console wraps long temp paths
    assert "not a PDF" in err and "fix:" in err


def test_password_from_env_never_printed(encrypted_pdf, monkeypatch, capsys):
    monkeypatch.setenv("KURDPDF_PASSWORD", "pw123")
    assert main(["--raw", "inspect", str(encrypted_pdf), "--json"]) == 0
    captured = capsys.readouterr()
    assert "pw123" not in captured.out + captured.err


def test_inspect_views(latin_pdf, capsys, monkeypatch):
    monkeypatch.setenv("NO_COLOR", "1")
    for view in ("table", "console", "pprint"):
        assert main(["--view", view, "inspect", str(latin_pdf), "--fonts"]) == 0
    out = capsys.readouterr().out
    assert "latin" in out and "\x1b[" not in out


def test_config(tmp_path, latin_pdf, monkeypatch):
    cfg = tmp_path / "c.toml"
    cfg.write_text('[output]\nformats = ["json"]\n', encoding="utf-8")
    monkeypatch.setenv("KURDPDF_CONFIG", str(cfg))
    assert main(["--raw", str(latin_pdf), "--out", str(tmp_path / "o")]) == 0
    assert (tmp_path / "o" / "latin.json").exists() and not (tmp_path / "o" / "latin.txt").exists()
    # flags beat config
    assert main(["--raw", str(latin_pdf), "--out", str(tmp_path / "o3"), "--format", "txt"]) == 0
    assert (tmp_path / "o3" / "latin.txt").exists()
    cfg.write_text("[output]\nnope = 1\n", encoding="utf-8")
    assert main(["--raw", "inspect", str(latin_pdf)]) == 4
    cfg.write_text('[console]\nview = "fancy"\n', encoding="utf-8")
    assert main(["--raw", "inspect", str(latin_pdf)]) == 4
    monkeypatch.setenv("KURDPDF_CONFIG", str(tmp_path / "missing.toml"))
    assert main(["--raw", "inspect", str(latin_pdf)]) == 4


def test_atlas_build_and_list(sorani_font, tmp_path, capsys, monkeypatch):
    target = tmp_path / "user.json.gz"
    monkeypatch.setenv("KURDPDF_ATLAS", str(target))
    assert main(["--raw", "atlas", "build", "--font", str(sorani_font)]) == 0
    assert target.is_file() and "1 fonts (+1)" in capsys.readouterr().out
    assert main(["--raw", "atlas", "build", "--font", str(sorani_font)]) == 0
    assert "1 fonts (+0)" in capsys.readouterr().out  # the same font is not added twice
    assert main(["--raw", "atlas", "list", "--fonts"]) == 0
    out = capsys.readouterr().out
    assert str(target) in out and sorani_font.stem.split("-")[0] in out


def test_atlas_errors(tmp_path, latin_pdf, capsys):
    assert main(["--raw", "atlas", "build", "--font", str(tmp_path / "missing")]) == 3
    assert main(["--raw", "inspect", str(latin_pdf), "--atlas", str(tmp_path / "missing.json.gz")]) == 3
    assert "atlas build" in capsys.readouterr().err


def test_convert_layers(latin_pdf, tmp_path):
    assert main(["--raw", "convert", str(latin_pdf), "--out", str(tmp_path), "--layer", "raw"]) == 0
    assert (tmp_path / "latin.txt").read_text(encoding="utf-8").startswith("Hello Kurdish world")


def test_quoted_glob_duplicates_and_name_clash(latin_pdf, tmp_path, capsys):
    other = tmp_path / "sub"
    other.mkdir()
    shutil.copy(latin_pdf, other / "latin.pdf")
    pattern = str(latin_pdf.parent / "*.pdf")  # quoted, so the shell left it alone
    out = tmp_path / "o"
    assert main(["--raw", "convert", pattern, str(latin_pdf), "--out", str(out)]) == 0  # converted once
    assert (out / "latin.txt").exists()
    assert main(["--raw", "convert", str(latin_pdf), str(other / "latin.pdf"), "--out", str(tmp_path / "o3")]) == 1
    assert "already used by" in capsys.readouterr().err


def test_unexpected_error_stops_one_file_not_the_batch(latin_pdf, tmp_path, monkeypatch, capsys):
    from kurdpdf.extract import KurdPDF

    real = KurdPDF.extract
    bad = tmp_path / "boom.pdf"
    shutil.copy(latin_pdf, bad)

    def extract(self, **kw):
        if self.path.name == "boom.pdf":
            raise RuntimeError("bug")
        return real(self, **kw)

    monkeypatch.setattr(KurdPDF, "extract", extract)
    assert main(["--raw", "convert", str(bad), str(latin_pdf), "--out", str(tmp_path / "o")]) == 1
    assert (tmp_path / "o" / "latin.txt").exists()
    err = capsys.readouterr().err
    assert "unexpected error: RuntimeError: bug" in err and "Traceback" not in err


def test_progress_callback_counts_pages(latin_pdf):
    from kurdpdf.extract import KurdPDF

    calls = []
    KurdPDF(latin_pdf).extract(progress=lambda done, total: calls.append((done, total)))
    assert calls == [(0, 2), (1, 2), (2, 2)]


def _pdf(path, pages):
    import pymupdf

    with pymupdf.open() as doc:
        for n in range(pages):
            doc.new_page().insert_text((72, 72), f"Page {n + 1}", fontname="helv", fontsize=12)
        doc.save(path)
    return path


def _texts(path):
    import pymupdf

    with pymupdf.open(path) as doc:
        return [page.get_text().strip() for page in doc]


def test_help_command_nested(capsys):
    assert main(["help", "pages", "split"]) == 0
    out = " ".join(capsys.readouterr().out.split())
    assert "kurdpdf pages split" in out and "Example: --every 10" in out
    assert main(["help", "pages", "nope"]) == 2
    assert "choose from: info, extract, split" in capsys.readouterr().err
    for words in (["pages"], ["skill", "install"], ["convert"], ["review", "scan"]):
        assert main(["help", *words]) == 0
        assert "example" in capsys.readouterr().out.lower()


def test_pages_extract_split_merge(tmp_path):
    src = _pdf(tmp_path / "book.pdf", 6)
    assert main(["--raw", "pages", "extract", str(src), "--pages", "2-4"]) == 0
    assert _texts(tmp_path / "book-pages-2-4.pdf") == ["Page 2", "Page 3", "Page 4"]
    assert main(["--raw", "pages", "extract", str(src), "--pages", "2-4"]) == 5  # exists
    assert main(["--raw", "pages", "extract", str(src), "--pages", "9"]) == 3
    assert main(["--raw", "pages", "extract", str(src), "--pages", "1", "-o", str(src)]) == 5  # never the input
    assert main(["--raw", "pages", "split", str(src), "--at", "3,5", "--out", str(tmp_path / "parts")]) == 0
    assert sorted(f.name for f in (tmp_path / "parts").iterdir()) == ["book-1-2.pdf", "book-3-4.pdf", "book-5-6.pdf"]
    assert main(["--raw", "pages", "split", str(src), "--every", "4", "--out", str(tmp_path / "e")]) == 0
    assert _texts(tmp_path / "e" / "book-5-6.pdf") == ["Page 5", "Page 6"]
    out = tmp_path / "m.pdf"
    assert (
        main(["--raw", "pages", "merge", str(tmp_path / "parts" / "book-5-6.pdf"), f"{src}:1,3", "-o", str(out)]) == 0
    )
    assert _texts(out) == ["Page 5", "Page 6", "Page 1", "Page 3"]


def test_pages_rotate_delete_images_info(tmp_path, capsys):
    import pymupdf

    src = _pdf(tmp_path / "b.pdf", 3)
    assert main(["--raw", "pages", "rotate", str(src), "--pages", "2", "--angle", "270"]) == 0
    with pymupdf.open(tmp_path / "b-turned.pdf") as doc:
        assert [p.rotation for p in doc] == [0, 270, 0]
    assert main(["--raw", "pages", "delete", str(src), "--pages", "1,3"]) == 0
    assert _texts(tmp_path / "b-edited.pdf") == ["Page 2"]
    assert main(["--raw", "pages", "delete", str(src), "--pages", "1-3", "-o", str(tmp_path / "x.pdf")]) == 3
    assert main(["--raw", "pages", "images", str(src), "--pages", "3", "--dpi", "50", "--image-format", "jpg"]) == 0
    assert (tmp_path / "b-3.jpg").read_bytes()[:2] == b"\xff\xd8"
    assert main(["--raw", "pages", "images", str(src), "--dpi", "1000"]) == 3
    capsys.readouterr()
    assert main(["--raw", "pages", "info", str(src)]) == 0
    assert capsys.readouterr().out.splitlines()[1].split("\t")[:2] == ["1", "595 × 842"]  # A4


def test_pages_extract_and_convert(tmp_path):
    src = _pdf(tmp_path / "book.pdf", 3)
    text = tmp_path / "text"
    args = ["--raw", "pages", "extract", str(src), "--pages", "2", "--format", "txt,md", "--text-out", str(text)]
    assert main([*args, "--ocr", "never"]) == 0
    assert "Page 2" in (text / "book-pages-2.txt").read_text() and (text / "book-pages-2.md").exists()


def test_skill_install_agents(tmp_path, monkeypatch):
    home, project = tmp_path / "home", tmp_path / "project"
    project.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(project)
    assert main(["--raw", "skill", "install"]) == 0
    for folder in (".claude", ".agents"):
        assert (home / folder / "skills" / "ckb-pdf-to-text" / "SKILL.md").is_file()
    assert main(["--raw", "skill", "install", "--project", "--agent", "agents"]) == 0
    assert (project / ".agents" / "skills" / "ckb-pdf-to-text" / "SKILL.md").is_file()
    assert not (project / ".claude").exists()
    assert main(["--raw", "skill", "install", "--project", "--agent", "agents"]) == 5


def test_skill_install(tmp_path, capsys):
    dest = tmp_path / "skills"
    assert main(["--raw", "skill", "install", "--to", str(dest)]) == 0
    skill = (dest / "ckb-pdf-to-text" / "SKILL.md").read_text()
    assert skill.startswith("---\nname: ckb-pdf-to-text") and "kurdpdf pages extract" in skill
    assert main(["--raw", "skill", "install", "--to", str(dest)]) == 5
    assert main(["--raw", "skill", "install", "--to", str(dest), "--overwrite"]) == 0
    capsys.readouterr()
    assert main(["--raw", "skill", "show"]) == 0
    assert "name: ckb-pdf-to-text" in capsys.readouterr().out


def test_min_coverage_is_checked(latin_pdf, tmp_path, capsys):
    out = tmp_path / "out"
    assert (
        main(["--raw", str(latin_pdf), "--out", str(out), "--min-coverage", "1.5"]) == 3
    )  # InputError, like --min-verification
    assert "--min-coverage must be between 0 and 1" in capsys.readouterr().err
    assert main(["--raw", str(latin_pdf), "--out", str(out), "--min-coverage", "0.8"]) == 0
