"""Glyph review: code point parsing, the store, labels fed back into resolution, the dashboard API, scans."""

from __future__ import annotations

import http.client
import json
import threading

import pytest

from kurdpdf import FontClass
from kurdpdf.cli import main
from kurdpdf.errors import InputError
from kurdpdf.glyphs.atlas import Atlas
from kurdpdf.glyphs.resolve import FontContext, Resolver
from kurdpdf.model import Glyph
from kurdpdf.review.scan import scan_file
from kurdpdf.review.server import ReviewApp, ReviewHandler
from kurdpdf.review.store import ReviewStore, check_chars, load_labels, parse_codepoints
from kurdpdf.web import Server

FP = "a" * 20


def test_codepoints_parse_in_every_usual_spelling():
    assert parse_codepoints("U+0647 U+0651") == "هّ"
    assert parse_codepoints("0647,0651") == "هّ"
    assert parse_codepoints("\\u06d5; 0x6c6 + u06ce") == "ەۆێ"
    assert parse_codepoints("#1749") == "ە"
    for bad in ("U+D800", "zz", "110000"):
        with pytest.raises(ValueError):
            parse_codepoints(bad)


def test_labels_refuse_controls_but_keep_zwnj():
    assert check_chars("‌") == "‌"
    with pytest.raises(ValueError):
        check_chars("\x07")
    with pytest.raises(ValueError):
        check_chars("ا" * 40)


def item(key=FP, kind="unresolved"):
    return {
        "key": key,
        "fingerprint": key if not key.startswith("nofp") else None,
        "kind": kind,
        "fonts": [{"file": "f" * 16, "xref": 5, "name": "Sub", "class": "C2"}],
        "gids": [12],
        "unicodes": ["�"],
        "files": [{"id": "f" * 16, "path": "book.pdf", "count": 3}],
        "count": 3,
        "examples": [{"file": "book.pdf", "page": 2, "before": "کور", "after": "ستان"}],
    }


def test_decisions_are_logged_and_labels_keep_where_the_glyph_was_seen(tmp_path):
    store = ReviewStore(tmp_path / "r")
    store.init()
    label = store.decide(FP, "resolved", "ڕ", "the v is below", item())
    assert label["codepoints"] == ["U+0695"] and label["files"] == ["book.pdf"] and label["fonts"] == ["Sub"]
    store.decide(FP, "resolved", "ڵ", "", item())
    store.decide("b" * 20, "ignore", "", "a frame", item("b" * 20))
    assert load_labels(tmp_path / "r") == {FP: "ڵ"}  # ignored glyphs are no labels
    log = store.log()
    assert [e["action"] for e in log] == ["ignore", "resolved", "resolved"]
    assert log[1]["previous"] == {"status": "resolved", "chars": "ڕ"}
    assert store.decide(FP, "reset", "", "", item()) is None
    assert load_labels(tmp_path / "r" / "labels.json") == {}
    with pytest.raises(ValueError):
        store.decide(FP, "resolved", "", "", item())
    with pytest.raises(ValueError):
        store.decide(FP, "maybe", "ا", "", item())


def test_store_refuses_crop_paths_outside_the_store(tmp_path):
    store = ReviewStore(tmp_path)
    assert store.crop_file("../../etc", "passwd") is None
    assert store.crop_file("f" * 16, "../x.png") is None


def glyph(fp, unicode="�"):
    return Glyph(12, unicode, 1, (100, 100), (90, 90, 100, 105), 12, None, False, fingerprint=fp)


def test_reviewed_outline_is_read_before_word_list_guesses_but_after_the_atlas():
    ctx = FontContext(1, FontClass.C2, None)
    ctx.choices = {12: ("ە", "")}
    resolver = Resolver(Atlas(), {}, {1: ctx}, {FP: "ێ", "c" * 20: "َ"})
    g, mark, other = glyph(FP), glyph("c" * 20), glyph("d" * 20)
    resolver.resolve_page([g, mark, other])
    assert (g.chars, g.source, g.confidence) == ("ێ", "review", 0.9)
    assert (mark.source, mark.form) == ("review", "mark")
    assert other.source == "wordlist"  # no decision: the word list's choice stands


def scan_record(fid="f" * 16):
    occ = {
        "key": FP,
        "kind": "unresolved",
        "page": 1,
        "xref": 5,
        "gid": 12,
        "unicode": "�",
        "origin": [100, 100],
        "bbox": [90, 90, 100, 105],
        "size": 12,
        "engine": "",
        "alternatives": [],
        "before": "کور",
        "after": "ستان",
        "crop": {"name": "1.png", "box": [0.4, 0.4, 0.5, 0.6]},
    }
    return {
        "kurdpdf": "test",
        "scanned_at": "now",
        "pages_asked": None,
        "file": {"id": fid, "path": "book.pdf", "name": "book.pdf", "sha256": fid * 4, "pages": 1},
        "counts": {"scanned_pages": 1, "glyphs": 10, "unresolved": 1, "uncertain": 0, "keys": 1},
        "fonts": [{"xref": 5, "name": "Sub", "class": "C2"}],
        "pages": [],
        "glyphs": {
            FP: {
                "fingerprint": FP,
                "svg": "M0 0L1 1Z",
                "advance": 500,
                "extents": [0, 0, 500, 700],
                "names": [],
                "suggestions": [{"chars": "د", "score": 0.5, "reason": "makes 2 of 3 words known"}],
            }
        },
        "occurrences": [occ],
    }


@pytest.fixture
def review_server(tmp_path):
    store = ReviewStore(tmp_path / "r")
    store.init()
    store.write_scan(scan_record())
    store.crop_dir("f" * 16).mkdir(parents=True)
    (store.crop_dir("f" * 16) / "1.png").write_bytes(b"\x89PNG fake")
    srv = Server(ReviewApp(store), "127.0.0.1", 0, token="tok", handler=ReviewHandler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()


def call(srv, method, path, body=None, token="tok"):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=30)
    headers = {"Host": f"127.0.0.1:{srv.port}"}
    if token:
        headers["X-KurdPDF-Token"] = token
    if body is not None:
        body = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    conn.request(method, path, body=body, headers=headers)
    res = conn.getresponse()
    data = res.read()
    conn.close()
    return res, data


def test_dashboard_needs_the_token_and_sets_a_nonce_csp(review_server):
    res, _ = call(review_server, "GET", "/api/summary", token=None)
    assert res.status == 403
    res, body = call(review_server, "GET", "/?token=tok", token=None)
    assert res.status == 200 and b"__NONCE__" not in body and b"__TOKEN__" not in body
    assert "nonce-" in res.getheader("Content-Security-Policy")
    res, _ = call(review_server, "GET", "/api/crops/..%2f..%2fetc/passwd")
    assert res.status == 404


def test_dashboard_lists_items_and_records_decisions(review_server):
    res, data = call(review_server, "GET", "/api/summary")
    summary = json.loads(data)
    assert summary["keys"] == 1 and summary["status"]["remaining"] == 1
    _, data = call(review_server, "GET", f"/api/items/{FP}")
    detail = json.loads(data)
    assert detail["suggestions"][0]["describe"][0]["cp"] == "U+062F"
    assert detail["occurrences"][0]["before"] == "کور"
    res, data = call(review_server, "GET", "/api/crops/" + "f" * 16 + "/1.png")
    assert res.status == 200 and data.startswith(b"\x89PNG")
    res, data = call(review_server, "POST", "/api/reviews", {"key": FP, "status": "resolved", "codepoints": "U+062F"})
    assert res.status == 200 and json.loads(data)["label"]["chars"] == "د"
    res, data = call(
        review_server, "POST", "/api/reviews", {"key": FP, "status": "resolved", "chars": "ر", "codepoints": "U+062F"}
    )
    assert res.status == 400 and b"disagree" in data
    res, _ = call(review_server, "POST", "/api/reviews", {"key": "e" * 20, "status": "ignore"})
    assert res.status == 404
    _, data = call(review_server, "GET", "/api/summary")
    assert json.loads(data)["status"]["resolved"] == 1
    _, data = call(review_server, "GET", "/api/log")
    assert json.loads(data)["log"][0]["chars"] == "د"


def test_scan_records_unread_glyphs_with_context_and_crops(tmp_path, shaped_pdf, monkeypatch):
    # nothing in the generated PDF is unread, so the extractor forgets one letter
    import kurdpdf.review.scan as scan

    class Forgetful(scan.KurdPDF):
        def extract(self, **kw):
            doc = super().extract(**kw)
            for g in doc.pages[0].glyphs:
                if g.chars == "ژ":
                    g.chars, g.source = "", None
            return doc

    monkeypatch.setattr(scan, "KurdPDF", Forgetful)
    store = ReviewStore(tmp_path / "r")
    store.init()
    record = scan_file(shaped_pdf, store, {})
    assert record["counts"]["unresolved"] >= 1
    occ = record["occurrences"][0]
    assert occ["page"] == 1 and occ["crop"] and store.crop_file(record["file"]["id"], occ["crop"]["name"])
    assert (occ["before"], occ["after"]) == ("کوردستان وڵاتێکی جوانە و ", "مارەی ڕۆ□ەکان زۆرە")
    assert record["glyphs"][occ["key"]]["svg"]
    assert scan_file(shaped_pdf, store, {}) is None  # scanned already with this version
    items, files = store.items()
    assert files[0]["unresolved"] == record["counts"]["unresolved"] and occ["key"] in items


def test_scan_skips_copies_of_text_drawn_twice(tmp_path, shaped_pdf, monkeypatch):
    # fake bold draws each glyph again a fraction of a point away; the page text keeps one copy, and
    # so does the scan (028 queued the spare v of every doubled ڕ)
    import dataclasses

    import kurdpdf.review.scan as scan

    class Doubled(scan.KurdPDF):
        def extract(self, **kw):
            doc = super().extract(**kw)
            page = doc.pages[0]
            copies = []
            for g in page.glyphs:
                if g.chars == "ژ":
                    g.chars, g.source = "", None
                    copies.append(dataclasses.replace(g, origin=(g.origin[0] + 0.1, g.origin[1] + 0.1)))
            page.glyphs.extend(copies)
            return doc

    monkeypatch.setattr(scan, "KurdPDF", Doubled)
    store = ReviewStore(tmp_path / "r")
    store.init()
    record = scan_file(shaped_pdf, store, {})
    assert record["counts"]["unresolved"] == 2  # the two ژ of the text, each once
    assert all(o["before"].count("□") + o["after"].count("□") == 1 for o in record["occurrences"])


def test_review_labels_option_must_name_an_existing_file(tmp_path, latin_pdf, capsys):
    assert main([str(latin_pdf), "--review-labels", str(tmp_path / "none.json"), "--out", str(tmp_path)]) != 0
    assert "review labels not found" in capsys.readouterr().err


def test_scan_keeps_the_pages_a_short_file_has(tmp_path, latin_pdf):
    store = ReviewStore(tmp_path / "r")
    record = scan_file(latin_pdf, store, {}, pages=[1, 2, 3])
    assert record["pages_asked"] == [1, 2, 3] and record["counts"]["scanned_pages"] == 2
    with pytest.raises(InputError, match="none of the pages"):
        scan_file(latin_pdf, store, {}, pages=[4], rescan=True)


def test_kept_token_is_private_reused_and_replaced_when_broken(tmp_path):
    from kurdpdf.commands.review import kept_token

    path = tmp_path / "r" / "token"
    first = kept_token(path)
    assert len(first) >= 32 and (path.stat().st_mode & 0o777) == 0o600
    assert kept_token(path) == first
    path.write_text("short\n")
    assert kept_token(path) not in (first, "short")


def test_server_takes_a_listening_socket_extra_host_names_and_stops_when_idle(tmp_path):
    import socket
    import time

    store = ReviewStore(tmp_path / "r")
    store.init()
    sock = socket.create_server(("127.0.0.1", 0))  # what systemd passes as fd 3
    srv = Server(
        ReviewApp(store),
        token="tok",
        handler=ReviewHandler,
        listen_socket=sock,
        allow_hosts=["Laptop.VPN"],
        idle_timeout=1,
    )
    assert srv.port == sock.getsockname()[1]
    done = threading.Event()
    threading.Thread(target=lambda: (srv.serve_forever(poll_interval=0.05), done.set()), daemon=True).start()
    for host, status in ((f"laptop.vpn:{srv.port}", 200), (f"other.vpn:{srv.port}", 403)):
        conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=30)
        conn.request("GET", "/api/summary", headers={"Host": host, "X-KurdPDF-Token": "tok"})
        assert conn.getresponse().status == status
        conn.close()
    started = time.monotonic()
    assert done.wait(10) and srv.idle_stopped
    assert time.monotonic() - started >= 0.5  # the requests above counted as activity
    srv.server_close()


def test_serve_refuses_negative_idle_minutes(tmp_path, capsys):
    code = main(["review", "serve", "--dir", str(tmp_path / "r"), "--idle-minutes", "-1", "--no-browser"])
    assert code != 0 and "idle-minutes" in capsys.readouterr().err


def test_dashboard_page_has_a_phone_layout():
    from importlib import resources

    html = resources.files("kurdpdf.review").joinpath("index.html").read_text(encoding="utf-8")
    assert "viewport-fit=cover" in html and "@media (max-width: 860px)" in html and "show-detail" in html
    # the decision buttons come right after the inputs, and what follows them has a fixed height,
    # so typing never moves them
    js = html[html.index("function renderDetail") :]
    assert js.index('field("Characters"') < js.index("desc, actions,") < js.index('"In its words"')
    assert "#preview { height:" in html and ".desc {" in html and "height: 18px" in html


def test_installable_app_manifest_worker_and_icons(review_server):
    res, _ = call(review_server, "GET", "/manifest.webmanifest", token=None)
    assert res.status == 403
    res, body = call(review_server, "GET", "/manifest.webmanifest?token=tok", token=None)
    assert res.status == 200 and res.getheader("Content-Type").startswith("application/manifest+json")
    data = json.loads(body)
    assert data["start_url"] == "/?token=tok" and data["display"] == "standalone"
    assert {"maskable", "any"} <= {icon["purpose"] for icon in data["icons"]}
    res, _ = call(review_server, "GET", "/sw.js?token=wrong", token=None)
    assert res.status == 403
    res, body = call(review_server, "GET", "/sw.js?token=tok", token=None)
    assert res.status == 200 and "javascript" in res.getheader("Content-Type")
    assert b"__VERSION__" not in body and b"X-KurdPDF-Offline" in body
    for path in data["icons"]:  # icons hold no data: no token
        res, body = call(review_server, "GET", path["src"], token=None)
        assert res.status == 200 and res.getheader("Content-Type") == path["type"]
        if path["type"] == "image/png":
            assert body.startswith(b"\x89PNG")
    res, body = call(review_server, "GET", "/?token=tok", token=None)
    csp = res.getheader("Content-Security-Policy")
    assert "manifest-src 'self'" in csp and "worker-src 'self'" in csp
    assert b'rel="manifest"' in body and b"serviceWorker" in body


def test_dashboard_with_a_wrong_token_explains_itself(review_server):
    res, body = call(review_server, "GET", "/?token=nope", token=None)
    assert res.status == 403 and res.getheader("Content-Type").startswith("text/html")
    assert b"token" in body.lower()


def test_tls_options_need_a_certificate_that_loads(tmp_path):
    from kurdpdf.commands.review import tls_context

    assert tls_context(None, None) is None
    with pytest.raises(InputError):
        tls_context(None, str(tmp_path / "key.pem"))
    bad = tmp_path / "cert.pem"
    bad.write_text("not a certificate")
    with pytest.raises(InputError, match="cannot load the TLS certificate"):
        tls_context(str(bad), None)


def test_server_speaks_https_and_survives_a_plain_http_client(tmp_path):
    import shutil
    import socket
    import ssl
    import subprocess

    if not shutil.which("openssl"):
        pytest.skip("openssl is not installed")
    from kurdpdf.commands.review import tls_context

    cert, key = tmp_path / "c.pem", tmp_path / "k.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:P-256", "-nodes",
         "-keyout", str(key), "-out", str(cert), "-days", "1", "-subj", "/CN=localhost",
         "-addext", "subjectAltName=IP:127.0.0.1"],
        check=True, capture_output=True,
    )  # fmt: skip
    store = ReviewStore(tmp_path / "r")
    store.init()
    srv = Server(
        ReviewApp(store), "127.0.0.1", 0, token="tok", handler=ReviewHandler, tls=tls_context(str(cert), str(key))
    )
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        assert srv.url.startswith("https://")
        with socket.create_connection(("127.0.0.1", srv.port), timeout=10) as plain:
            plain.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
            plain.recv(100)  # the handshake fails; the server drops this client
        ctx = ssl.create_default_context(cafile=str(cert))
        conn = http.client.HTTPSConnection("127.0.0.1", srv.port, timeout=30, context=ctx)
        conn.request("GET", "/api/summary", headers={"Host": f"127.0.0.1:{srv.port}", "X-KurdPDF-Token": "tok"})
        assert conn.getresponse().status == 200
        conn.close()
    finally:
        srv.shutdown()
        srv.server_close()


TTF = b"\x00\x01\x00\x00" + b"\x00" * 60  # only the header is checked; the browser loads the font


def raw_call(srv, path, data, token="tok"):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=30)
    headers = {"Host": f"127.0.0.1:{srv.port}", "Content-Type": "application/octet-stream"}
    if token:
        headers["X-KurdPDF-Token"] = token
    conn.request("POST", path, body=data, headers=headers)
    res = conn.getresponse()
    body = res.read()
    conn.close()
    return res, body


def test_preset_fonts_come_from_fontconfig_only_when_installed(tmp_path, monkeypatch):
    from kurdpdf.review import fonts

    ttf = tmp_path / "Sahel.ttf"
    ttf.write_bytes(TTF)
    (tmp_path / "Sahel.woff2").write_bytes(b"wOF2" + b"\x00" * 10)
    answers = {"Sahel": f"Sahel\n{ttf}", "Estedad": f"DejaVu Sans\n{ttf}"}  # fc-match falls back when missing

    def run(cmd, **kw):
        import subprocess

        return subprocess.CompletedProcess(cmd, 0, answers[cmd[-1].split(":")[0]], "")

    monkeypatch.setattr(fonts.shutil, "which", lambda name: "/usr/bin/fc-match")
    monkeypatch.setattr(fonts.subprocess, "run", run)
    fonts.installed.cache_clear()
    try:
        assert fonts.installed("Sahel") == tmp_path / "Sahel.woff2"  # the web font beside the TrueType file
        assert fonts.installed("Estedad") is None
        store = fonts.FontStore(tmp_path / "store")
        assert store.file("sahel") == (b"wOF2" + b"\x00" * 10, "font/woff2")
        assert store.file("estedad") is None and store.file("../../etc/passwd") is None
        monkeypatch.setattr(fonts.shutil, "which", lambda name: None)
        fonts.installed.cache_clear()
        assert fonts.installed("Sahel") is None
    finally:
        fonts.installed.cache_clear()


def test_dashboard_fonts_added_by_path_or_upload_and_removed(review_server, tmp_path):
    res, _ = call(review_server, "GET", "/api/fonts", token=None)
    assert res.status == 403
    res, _ = raw_call(review_server, "/api/fonts/upload?name=X", TTF, token=None)
    assert res.status == 403
    res, body = call(review_server, "GET", "/api/fonts")
    data = json.loads(body)
    assert data["default"] == "sahel" and [p["id"] for p in data["presets"]] == ["sahel", "estedad", "vazirmatn"]
    assert data["user"] == []

    # by path: only font files with a font extension
    good = tmp_path / "My Font.ttf"
    good.write_bytes(TTF)
    (tmp_path / "notes.ttf").write_bytes(b"hello world")
    (tmp_path / "font.txt").write_bytes(TTF)
    for path, message in (
        (tmp_path / "notes.ttf", "not a font file"),
        (tmp_path / "font.txt", ".ttf, .otf"),
        (tmp_path / "missing.ttf", "cannot read"),
    ):
        res, body = call(review_server, "POST", "/api/fonts/path", {"path": str(path)})
        assert res.status == 400 and message in json.loads(body)["error"]
    res, body = call(review_server, "POST", "/api/fonts/path", {"path": str(good)})
    assert res.status == 200
    by_path = json.loads(body)["font"]
    assert by_path["name"] == "My Font" and by_path["source"] == "path"

    # upload: the name is cleaned, a non-font and a too large body are refused
    res, body = raw_call(review_server, "/api/fonts/upload?name=%3Cb%3EUp", b"OTTO" + b"\x01" * 40)
    assert res.status == 200
    up = json.loads(body)["font"]
    assert up["name"] == "bUp" and up["source"] == "upload"
    res, body = raw_call(review_server, "/api/fonts/upload?name=x", b"<html>")
    assert res.status == 400
    from kurdpdf.review import fonts

    conn = http.client.HTTPConnection("127.0.0.1", review_server.port, timeout=30)
    conn.putrequest("POST", "/api/fonts/upload")
    conn.putheader("Host", f"127.0.0.1:{review_server.port}")
    conn.putheader("X-KurdPDF-Token", "tok")
    conn.putheader("Content-Length", str(fonts.MAX_FONT + 1))
    conn.endheaders()
    assert conn.getresponse().status == 413
    conn.close()

    res, body = call(review_server, "GET", "/api/fonts")
    assert [f["id"] for f in json.loads(body)["user"]] == [by_path["id"], up["id"]]
    res, body = call(review_server, "GET", f"/api/fonts/{up['id']}")
    assert res.status == 200 and body.startswith(b"OTTO") and res.getheader("Content-Type") == "font/otf"
    res, _ = call(review_server, "POST", "/api/fonts/remove", {"id": up["id"]})
    assert res.status == 200
    res, _ = call(review_server, "GET", f"/api/fonts/{up['id']}")
    assert res.status == 404
    res, _ = call(review_server, "POST", "/api/fonts/remove", {"id": up["id"]})
    assert res.status == 404
    res, body = call(review_server, "GET", "/?token=tok", token=None)
    assert "font-src 'self' blob: data:" in res.getheader("Content-Security-Policy")


def test_dashboard_page_has_theme_and_font_settings():
    from importlib import resources

    html = resources.files("kurdpdf.review").joinpath("index.html").read_text(encoding="utf-8")
    # the theme is set before the stylesheet, so a dark choice never flashes light
    assert html.index('localStorage.getItem("kp-theme")') < html.index("<style")
    assert 'data-theme-choice="system"' in html and 'data-theme-choice="dark"' in html
    assert '"kp-sahel", "Sahel"' in html and "new FontFace(" in html and 'id="font-drop"' in html
