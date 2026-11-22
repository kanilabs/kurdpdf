import json
import shutil

import pytest

from kurdpdf.cli import _normalize_argv, main


def test_help_levels(capsys):
    with pytest.raises(SystemExit) as e:
        main(["-h"])
    assert e.value.code == 0
    out = capsys.readouterr().out
    assert "example:" in out and "exit codes:" in out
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
