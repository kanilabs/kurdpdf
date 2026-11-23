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
