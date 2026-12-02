"""Local web interface (phase 8): token, Host check, uploads, jobs and exports over real HTTP."""

from __future__ import annotations

import http.client
import io
import json
import threading
import time
import urllib.parse
import zipfile

import pytest

from kurdpdf.cli import main
from kurdpdf.config import load_config
from kurdpdf.web import MAX_JOBS, App, Server, page_html, parse_pages


@pytest.fixture
def server():
    srv = Server(App({"ocr": "never"}, max_upload_mb=1), "127.0.0.1", 0, token="test-token")
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def request(srv, method, path, body=None, headers=None, token="test-token", host=None):
    conn = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=30)
    h = {"Host": host or f"127.0.0.1:{srv.port}"}
    if token:
        h["X-KurdPDF-Token"] = token
    h.update(headers or {})
    conn.request(method, path, body=body, headers=h)
    res = conn.getresponse()
    data = res.read()
    conn.close()
    return res, data


def upload(srv, pdf_bytes, name="book.pdf", query="ocr=never", headers=None):
    h = {"X-Filename": urllib.parse.quote(name), "Content-Type": "application/pdf", **(headers or {})}
    res, data = request(srv, "POST", f"/api/jobs?{query}", body=pdf_bytes, headers=h)
    assert res.status == 202, data
    return json.loads(data)["id"]


def wait(srv, job_id):
    for _ in range(300):
        res, data = request(srv, "GET", f"/api/jobs/{job_id}")
        job = json.loads(data)
        if job["state"] in ("done", "failed"):
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_page_needs_token_and_sets_csp(server):
    res, _ = request(server, "GET", "/", token=None)
    assert res.status == 403
    res, body = request(server, "GET", "/?token=test-token", token=None)
    assert res.status == 200
    csp = res.getheader("Content-Security-Policy")
    nonce = csp.split("'nonce-")[1].split("'")[0]
    html = body.decode()
    assert f'<script nonce="{nonce}">' in html and f'<style nonce="{nonce}">' in html
    assert "__TOKEN__" not in html and "__NONCE__" not in html and '"test-token"' in html
    assert "default-src 'none'" in csp and "frame-ancestors 'none'" in csp
    assert res.getheader("X-Content-Type-Options") == "nosniff"


def test_api_rejects_missing_or_wrong_token_and_wrong_host(server):
    assert request(server, "GET", "/api/jobs/x", token=None)[0].status == 403
    assert request(server, "GET", "/api/jobs/x", token="wrong")[0].status == 403
    # DNS rebinding: a page on another name that resolves to 127.0.0.1
    res, data = request(server, "GET", "/api/jobs/x", host=f"evil.example:{server.port}")
    assert res.status == 403 and "Host" in json.loads(data)["error"]
    assert request(server, "GET", "/api/jobs/x")[0].status == 404
    assert request(server, "GET", "/api/jobs/x?token=test-token", token=None)[0].status == 403  # header only


def test_upload_convert_and_export(server, latin_pdf):
    job_id = upload(server, latin_pdf.read_bytes(), name="کتێب.pdf")
    job = wait(server, job_id)
    assert job["state"] == "done", job
    assert job["done"] == job["total"] == 2
    doc = job["result"]["document"]
    assert doc["path"] == "کتێب.pdf"  # the client's name, never the temporary path
    assert [p["number"] for p in doc["pages"]] == [1, 2]

    res, txt = request(server, "GET", f"/api/jobs/{job_id}/export?format=txt&layer=raw")
    assert res.status == 200 and "Hello Kurdish world" in txt.decode()
    assert res.getheader("Content-Disposition") == "attachment; filename*=UTF-8''" + urllib.parse.quote("کتێب.txt")

    res, docx = request(server, "GET", f"/api/jobs/{job_id}/export?format=docx")
    assert res.status == 200 and zipfile.is_zipfile(io.BytesIO(docx))
    res, js = request(server, "GET", f"/api/jobs/{job_id}/export?format=json")
    assert json.loads(js)["schema_version"] == 1
    res, md = request(server, "GET", f"/api/jobs/{job_id}/export?format=md&furniture=0")
    assert res.status == 200 and res.getheader("Content-Type").startswith("text/markdown")

    assert request(server, "GET", f"/api/jobs/{job_id}/export?format=exe")[0].status == 400
    assert request(server, "GET", f"/api/jobs/{job_id}/export?layer=nope")[0].status == 400


def test_pages_option(server, latin_pdf):
    job = wait(server, upload(server, latin_pdf.read_bytes(), query="ocr=never&pages=2"))
    assert [p["number"] for p in job["result"]["document"]["pages"]] == [2]
    res, data = request(server, "POST", "/api/jobs?pages=x-", body=b"%PDF", headers={"X-Filename": "a.pdf"})
    assert res.status == 400 and "pages" in json.loads(data)["error"]


def test_upload_limits(server):
    for _ in range(5):  # the server reads the body before answering: a 413, never a broken pipe
        res, data = request(server, "POST", "/api/jobs", body=b"x" * (1024 * 1024 + 1))
        assert res.status == 413 and "1 MB" in json.loads(data)["error"]
    assert request(server, "POST", "/api/jobs", body=b"")[0].status == 400
    assert request(server, "POST", "/api/jobs?ocr=sometimes", body=b"%PDF")[0].status == 400


def test_bad_pdf_fails_with_a_message(server):
    job = wait(server, upload(server, b"not a pdf at all", name="broken.pdf"))
    assert job["state"] == "failed"
    assert job["error"] and "Traceback" not in job["error"]
    assert "kurdpdf-web-" not in job["error"]  # no temporary path
    assert "result" not in job
    assert request(server, "GET", f"/api/jobs/{job['id']}/export?format=txt")[0].status == 409


def test_password_is_used_and_never_echoed(server, encrypted_pdf):
    data = encrypted_pdf.read_bytes()
    job = wait(server, upload(server, data))
    assert job["state"] == "failed" and "password" in job["error"].lower()
    secret = "pw123"
    job = wait(server, upload(server, data, headers={"X-Password": urllib.parse.quote(secret)}))
    assert job["state"] == "done", job
    assert secret not in json.dumps(job)


def test_old_jobs_are_dropped(latin_pdf):
    app = App({"ocr": "never"})
    try:
        ids = []
        for _ in range(MAX_JOBS + 2):
            job = app.submit("a.pdf", latin_pdf.read_bytes(), pages=[1], ocr="never", password=None)
            ids.append(job.id)
            while job.state not in ("done", "failed"):
                time.sleep(0.02)
        assert list(app.jobs) == ids[-MAX_JOBS:]
    finally:
        app.close()


def test_parse_pages_and_template():
    assert parse_pages("") is None
    assert parse_pages("1, 3-4") == [1, 3, 4]
    html = page_html("tok", "n0nce").decode()
    assert "textContent" in html and "innerHTML" not in html  # PDF text is never parsed as markup


def test_web_config_and_cli_errors(tmp_path):
    cfg_file = tmp_path / "config.toml"
    cfg_file.write_text("[web]\nport = 9000\nopen_browser = false\n", encoding="utf-8")
    cfg = load_config(cfg_file)
    assert cfg.web.port == 9000 and cfg.web.open_browser is False and cfg.web.host == "127.0.0.1"
    cfg_file.write_text("[web]\ncolour = true\n", encoding="utf-8")
    assert main(["--config", str(cfg_file), "web", "--no-browser"]) == 4
    assert main(["web", "--port", "70000", "--no-browser"]) == 4
    assert main(["web", "--max-upload-mb", "-1", "--no-browser"]) == 3


# -- page editor ------------------------------------------------------------------------------------


def open_source(srv, data, name="book.pdf", password=None):
    h = {"X-Filename": urllib.parse.quote(name), "Content-Type": "application/pdf"}
    if password:
        h["X-Password"] = urllib.parse.quote(password)
    return request(srv, "POST", "/api/sources", body=data, headers=h)


def post_json(srv, path, body):
    return request(srv, "POST", path, body=json.dumps(body).encode(), headers={"Content-Type": "application/json"})


@pytest.fixture
def three_pages():
    import pymupdf

    doc = pymupdf.open()
    for n, (w, h) in enumerate(((595, 842), (842, 595), (420, 595)), 1):
        doc.new_page(width=w, height=h).insert_text((40, 60), f"Page {n}", fontname="helv", fontsize=14)
    data = doc.tobytes()
    doc.close()
    return data


def test_sources_open_list_render_and_close(server, three_pages):
    res, data = open_source(server, three_pages, "three.pdf")
    assert res.status == 201, data
    src = json.loads(data)
    assert src["name"] == "three.pdf" and [p["w"] for p in src["pages"]] == [595, 842, 420]
    res, data = request(server, "GET", "/api/sources")
    assert [s["id"] for s in json.loads(data)["sources"]] == [src["id"]]
    res, data = request(server, "GET", f"/api/sources/{src['id']}/pages/1?width=200")
    assert res.status == 200 and res.getheader("Content-Type") == "image/jpeg" and data[:2] == b"\xff\xd8"
    assert request(server, "GET", f"/api/sources/{src['id']}/pages/3")[0].status == 404
    assert request(server, "GET", f"/api/sources/{src['id']}/pages/0?width=x")[0].status == 400
    assert request(server, "GET", f"/api/sources/{src['id']}/pages/0", token=None)[0].status == 403
    assert request(server, "POST", f"/api/sources/{src['id']}/close")[0].status == 200
    assert json.loads(request(server, "GET", "/api/sources")[1])["sources"] == []
    assert request(server, "POST", f"/api/sources/{src['id']}/close")[0].status == 404


def test_sources_refuse_bad_files_and_ask_for_passwords(server, encrypted_pdf):
    assert open_source(server, b"not a pdf")[0].status == 422
    assert open_source(server, b"")[0].status == 400
    data = encrypted_pdf.read_bytes()
    res, body = open_source(server, data, "locked.pdf")
    assert res.status == 401 and "password" in json.loads(body)["error"]
    assert open_source(server, data, password="wrong")[0].status == 401
    res, body = open_source(server, data, password="pw123")
    assert res.status == 201 and b"pw123" not in body


def test_export_pdf_in_order_with_turns_and_blank_pages(server, three_pages):
    import pymupdf

    src = json.loads(open_source(server, three_pages)[1])["id"]
    pages = [
        {"src": src, "page": 2, "rot": 0},
        {"blank": True, "w": 300, "h": 400, "rot": 0},
        {"src": src, "page": 0, "rot": 90},
        {"src": src, "page": 0, "rot": 0},
    ]
    res, data = post_json(
        server, "/api/export", {"pages": pages, "format": "pdf", "name": "out/../نوێ", "metadata": {"title": "T"}}
    )
    assert res.status == 200, data
    assert "filename*=UTF-8''" + urllib.parse.quote("نوێ.pdf") in res.getheader("Content-Disposition")
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        assert doc.page_count == 4 and doc.metadata["title"] == "T"
        assert "Page 3" in doc[0].get_text() and doc[1].get_text() == "" and "Page 1" in doc[3].get_text()
        assert [p.rotation for p in doc] == [0, 0, 90, 0]
        assert (doc[1].rect.width, doc[1].rect.height) == (300, 400)


def test_export_split_and_images(server, three_pages):
    src = json.loads(open_source(server, three_pages)[1])["id"]
    pages = [{"src": src, "page": i, "rot": 0} for i in range(3)]
    res, data = post_json(server, "/api/export", {"pages": pages, "format": "split", "name": "book"})
    assert res.status == 200 and res.getheader("Content-Type") == "application/zip"
    assert zipfile.ZipFile(io.BytesIO(data)).namelist() == ["book-1.pdf", "book-2.pdf", "book-3.pdf"]
    res, data = post_json(server, "/api/export", {"pages": pages[:1], "format": "png", "dpi": 72, "name": "one"})
    assert res.status == 200 and res.getheader("Content-Type") == "image/png" and data[:4] == b"\x89PNG"
    assert "one.png" in res.getheader("Content-Disposition")
    res, data = post_json(server, "/api/export", {"pages": pages[:2], "format": "jpg", "dpi": 100, "name": "b"})
    assert res.status == 200 and "b-jpg-100dpi.zip" in res.getheader("Content-Disposition")
    zf = zipfile.ZipFile(io.BytesIO(data))
    assert zf.namelist() == ["b-1.jpg", "b-2.jpg"] and zf.read("b-1.jpg")[:2] == b"\xff\xd8"


def test_export_refuses_bad_page_lists(server, three_pages):
    src = json.loads(open_source(server, three_pages)[1])["id"]
    ok = {"src": src, "page": 0, "rot": 0}
    for body in (
        {"pages": [], "format": "pdf"},
        {"pages": [{**ok, "rot": 45}], "format": "pdf"},
        {"pages": [{**ok, "page": 9}], "format": "pdf"},
        {"pages": [{**ok, "page": True}], "format": "pdf"},
        {"pages": [{"blank": True, "w": 5, "h": 400}], "format": "pdf"},
        {"pages": [ok], "format": "tiff"},
        {"pages": [ok], "format": "png", "dpi": 1000},
        {"pages": [ok], "format": "png", "dpi": "150"},
        {"pages": [{"blank": True, "w": 14400, "h": 14400}], "format": "png", "dpi": 600},  # too many pixels
    ):
        res, data = post_json(server, "/api/export", body)
        assert res.status == 400, (body, data)
    assert post_json(server, "/api/export", {"pages": [{**ok, "src": "gone"}]})[0].status == 404
    res, _ = request(server, "POST", "/api/export", body=b"[1]", headers={"Content-Type": "application/json"})
    assert res.status == 400
    assert (
        request(server, "POST", "/api/export", body=b"{", headers={"Content-Type": "application/json"})[0].status == 400
    )


def test_convert_a_page_list(server, latin_pdf):
    src = json.loads(open_source(server, latin_pdf.read_bytes())[1])["id"]
    res, data = post_json(server, "/api/convert", {"pages": [{"src": src, "page": 1, "rot": 0}], "ocr": "never"})
    assert res.status == 202, data
    job = wait(server, json.loads(data)["id"])
    assert job["state"] == "done", job
    _, text = request(server, "GET", f"/api/jobs/{json.loads(data)['id']}/export?format=txt")
    assert "Second page" in text.decode() and "Hello" not in text.decode()
    assert post_json(server, "/api/convert", {"pages": [{"src": src, "page": 0}], "ocr": "maybe"})[0].status == 400


def test_icons_are_public_and_manifest_and_worker_need_the_token(server):
    for path in ("/icon.svg", "/favicon.ico", "/icon-192.png", "/icon-maskable-512.png"):
        res, data = request(server, "GET", path, token=None)
        assert res.status == 200 and data, path
    assert request(server, "GET", "/icon-999.png", token=None)[0].status == 403
    assert request(server, "GET", "/manifest.webmanifest", token=None)[0].status == 403
    res, data = request(server, "GET", "/manifest.webmanifest?token=test-token", token=None)
    manifest = json.loads(data)
    assert manifest["start_url"] == "/?token=test-token" and manifest["file_handlers"]
    assert request(server, "GET", "/sw.js", token=None)[0].status == 403
    res, data = request(server, "GET", "/sw.js?token=test-token", token=None)
    assert res.status == 200 and b"caches" in data


def test_editor_page_markup(server):
    res, data = request(server, "GET", "/?token=test-token", token=None)
    csp = res.getheader("Content-Security-Policy")
    assert "img-src 'self' data: blob:" in csp and "worker-src 'self'" in csp
    html = data.decode()
    assert "/manifest.webmanifest?token=test-token" in html and "__VERSION__" not in html
    assert ' style="' not in html and " onclick=" not in html  # the CSP blocks inline styles and handlers
    # Close and the logo go back to the start page; Open replaces the pages instead of adding to them
    assert 'id="b-close"' in html and 'id="b-home"' in html and 'id="d-close"' in html
    # the reader's page view: zoom controls shown over the pages, page actions over each page
    for control in ("pz-out", "pz-level", "pz-in", "pz-width", "pz-page"):
        assert f'id="{control}"' in html
    assert "function pageTools(" in html and "function setPagesZoom(" in html
    assert "openConvert();  // a newly opened file asks what to do with it" in html


def test_pages_render_turned(server, three_pages):
    import pymupdf

    src = json.loads(open_source(server, three_pages)[1])["id"]
    res, data = request(server, "GET", f"/api/sources/{src}/pages/0?width=200&rot=90")
    assert res.status == 200
    pix = pymupdf.Pixmap(data)
    assert pix.width == 200 and pix.height < pix.width  # a portrait page turned to landscape
    pix = pymupdf.Pixmap(request(server, "GET", f"/api/sources/{src}/pages/0?width=2400")[1])
    assert pix.width == 2400  # zoomed page views ask for sharp images
    assert request(server, "GET", f"/api/sources/{src}/pages/0?width=200&rot=45")[0].status == 400
    assert request(server, "GET", f"/api/sources/{src}/pages/0?width=200&rot=x")[0].status == 400


def test_fonts_listing_and_files(server, monkeypatch, tmp_path):
    from kurdpdf.web import fonts

    font = tmp_path / "Sahel.ttf"
    font.write_bytes(b"\x00\x01\x00\x00fake")
    monkeypatch.setattr(fonts, "installed", lambda name: font if name == "Sahel" else None)
    monkeypatch.setattr(
        fonts, "families", lambda side: ("Sahel", "Noto Naskh Arabic") if side == "rtl" else ("DejaVu Sans",)
    )
    res, data = request(server, "GET", "/api/fonts")
    listing = json.loads(data)
    assert res.status == 200 and listing["rtl"]["default"] == "sahel" and listing["ltr"]["default"] == "manrope"
    assert {p["id"]: p["available"] for p in listing["rtl"]["presets"]} == {
        "sahel": True,
        "vazirmatn": False,
        "estedad": False,
    }
    assert listing["rtl"]["system"] == ["Sahel", "Noto Naskh Arabic"]
    res, data = request(server, "GET", "/api/fonts/preset?name=sahel")
    assert res.status == 200 and data == font.read_bytes() and "private" in res.getheader("Cache-Control")
    assert request(server, "GET", "/api/fonts/preset?name=manrope")[0].status == 404  # not installed
    assert request(server, "GET", "/api/fonts/preset?name=../etc")[0].status == 404
    assert request(server, "GET", "/api/fonts/system?name=Sahel")[0].status == 200
    assert request(server, "GET", "/api/fonts/system?name=Arial")[0].status == 404  # not in the listing
    assert request(server, "GET", "/api/fonts/preset?name=sahel", token=None)[0].status == 403


def test_page_offers_every_format_and_fonts(server):
    from kurdpdf.converters import FORMATS

    res, data = request(server, "GET", "/?token=test-token", token=None)
    assert "font-src 'self' data: blob:" in res.getheader("Content-Security-Policy")
    html = data.decode()
    for fmt in FORMATS:
        assert f'["{fmt}", ' in html, fmt
    for needed in ('id="o-sync"', 'id="d-fonts"', '"preset:sahel"', '"preset:manrope"', "github.com/kanilabs/kurdpdf"):
        assert needed in html, needed


def test_busy_port_reports_the_bind_error(server):
    with pytest.raises(OSError) as err:
        Server(App({"ocr": "never"}), "127.0.0.1", server.port)
    assert not isinstance(err.value, AttributeError)


def test_safe_stem():
    from kurdpdf.web import safe_stem

    assert safe_stem("../a/b:c?.pdf") == "bc"
    assert safe_stem("کتێب.pdf") == "کتێب"
    assert safe_stem(None) == safe_stem("...") == safe_stem(5) == "document"
    assert len(safe_stem("x" * 500)) == 120


def test_web_keep_token(tmp_path, monkeypatch):
    from kurdpdf.commands import web as web_command

    monkeypatch.setattr(web_command, "user_data_dir", lambda: tmp_path)
    seen = []

    class Stop(Server):
        def serve_forever(self, poll_interval=0.5):
            seen.append(self.token)

    monkeypatch.setattr(web_command, "Server", Stop)
    for _ in range(2):
        assert main(["web", "--port", "0", "--no-browser", "--keep-token"]) == 0
    assert seen[0] == seen[1] == (tmp_path / "web-token").read_text().strip()


def test_convert_takes_a_language(server, latin_pdf):
    src = json.loads(open_source(server, latin_pdf.read_bytes())[1])["id"]
    pages = [{"src": src, "page": 1, "rot": 0}]
    res, data = post_json(server, "/api/convert", {"pages": pages, "ocr": "never", "language": "fa"})
    assert res.status == 202, data
    assert wait(server, json.loads(data)["id"])["state"] == "done"
    assert post_json(server, "/api/convert", {"pages": pages, "language": "xx"})[0].status == 400
