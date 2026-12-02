"""Local web interface (phase 8): ``kurdpdf web`` serves one page on 127.0.0.1 over the same API.

Standard library only (``http.server``). Every API call needs the per-run token that is in the URL
the command prints, and the Host header must name the address the server listens on, so other web
sites open in the same browser cannot use the server (CSRF, DNS rebinding). Uploaded PDFs are
written to a private temporary folder and removed when their job ends; results stay in memory for
the last few jobs only. Nothing is sent anywhere.
"""

from __future__ import annotations

import hmac
import json
import secrets
import shutil
import socket
import ssl
import tempfile
import threading
import time
import traceback
import urllib.parse
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import resources
from pathlib import Path

from .. import __version__
from ..converters import FONT_NAME, FORMATS, MEDIA_TYPES, export, to_dict
from ..errors import KurdPDFError
from ..extract import OCR_MODES, KurdPDF
from ..model import Document
from ..text.brackets import swap_document
from ..text.fixes import Fix, apply_fixes, find_fixes, fixes_json
from ..text.language import parse_language
from . import fonts, pwa
from .editor import Workspace
from .errors import RequestError

MAX_JOBS = 8  # finished results kept in memory; older ones are dropped
DEFAULT_MAX_UPLOAD_MB = 200
DRAIN_LIMIT = 64 * 1024 * 1024  # an oversized body up to this size is read and dropped before the 413
LAYERS = ("best", "text", "resolved", "raw")
BRACKETS = ("keep", "swap")  # as written, or turned round in right-to-left lines
TYPES = MEDIA_TYPES
LOCAL_NAMES = ("127.0.0.1", "localhost", "[::1]")
MAX_JSON = 4 * 1024 * 1024  # a page list or other JSON request body
EXPORTS = ("pdf", "split", "png", "jpg")


@dataclass
class Job:
    id: str
    name: str
    state: str = "queued"  # queued | running | done | failed
    done: int = 0
    total: int = 0
    error: str = ""
    hint: str = ""
    doc: Document | None = field(default=None, repr=False)
    fixes: list[Fix] = field(default_factory=list, repr=False)  # the orthography's changes, one by one

    def status(self) -> dict:
        out = {"id": self.id, "name": self.name, "state": self.state, "done": self.done, "total": self.total}
        if self.state == "failed":
            out |= {"error": self.error, "hint": self.hint}
        if self.doc is not None:
            out["result"] = to_dict(self.doc)
            out["fixes"] = fixes_json(self.doc, self.fixes)
        return out


def parse_pages(value: str) -> list[int] | None:
    """``"1,3,5-7"`` -> [1, 3, 5, 6, 7]; empty -> None (all pages)."""
    value = value.strip()
    if not value:
        return None
    pages: list[int] = []
    try:
        for part in value.split(","):
            a, _, b = part.strip().partition("-")
            lo, hi = int(a), int(b or a)
            if lo < 1 or hi < lo or hi - lo > 100_000:
                raise ValueError
            pages.extend(range(lo, hi + 1))
    except ValueError:
        raise RequestError(HTTPStatus.BAD_REQUEST, f"pages must look like 1,3,5-7, not {value!r}") from None
    return pages


class App:
    """Jobs and exports, independent of HTTP. One conversion runs at a time; others wait in order."""

    def __init__(self, options: dict, *, max_upload_mb: float | None = None, docx_font: str | None = None) -> None:
        self.options = options
        self.docx_font = docx_font
        self.max_upload = int((max_upload_mb or options.get("max_file_mb") or DEFAULT_MAX_UPLOAD_MB) * 1024 * 1024)
        self.jobs: OrderedDict[str, Job] = OrderedDict()
        self.lock = threading.Lock()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="kurdpdf-job")
        self.workspace = Workspace(max(self.max_upload * 4, 512 * 1024 * 1024))

    def submit(
        self,
        name: str,
        data: bytes,
        *,
        pages: list[int] | None,
        ocr: str,
        password: str | None,
        language: str | None = None,
    ) -> Job:
        if ocr not in OCR_MODES:
            raise RequestError(HTTPStatus.BAD_REQUEST, f"ocr must be one of {', '.join(OCR_MODES)}")
        language = _language(language, self.options.get("language", "auto"))
        if not data:
            raise RequestError(HTTPStatus.BAD_REQUEST, "the upload is empty")
        job = Job(secrets.token_hex(8), Path(name).name or "document.pdf")
        with self.lock:
            self.jobs[job.id] = job
            while len(self.jobs) > MAX_JOBS:
                old = next(iter(self.jobs.values()))
                if old.state in ("queued", "running"):
                    break
                self.jobs.popitem(last=False)
        self.pool.submit(self._run, job, data, pages, ocr, password, language)
        return job

    def _run(self, job: Job, data: bytes, pages, ocr: str, password: str | None, language: str = "auto") -> None:
        job.state = "running"
        folder = Path(tempfile.mkdtemp(prefix="kurdpdf-web-"))  # mode 0700
        try:
            path = folder / "upload.pdf"
            path.write_bytes(data)
            del data

            def progress(done: int, total: int) -> None:
                job.done, job.total = done, total

            options = self.options | {"ocr": ocr, "language": language}
            job.doc = KurdPDF(path, password, **options).extract(pages=pages, progress=progress)
            job.doc.path = job.name  # the client's file name, not the temporary path
            job.fixes = find_fixes(job.doc)
            job.state = "done"
        except KurdPDFError as exc:
            job.error, job.hint, job.state = str(exc).replace(str(folder / "upload.pdf"), job.name), exc.hint, "failed"
        except Exception as exc:  # a bug: report it on the page, keep serving
            job.error = f"unexpected error: {type(exc).__name__}: {exc}"
            job.hint = "Run the same file with kurdpdf convert --verbose and report it."
            job.state = "failed"
            traceback.print_exc()
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def get(self, job_id: str) -> Job:
        with self.lock:
            job = self.jobs.get(job_id)
        if job is None:
            raise RequestError(HTTPStatus.NOT_FOUND, "no such job (results are kept for the last few files only)")
        return job

    def export(
        self,
        job_id: str,
        fmt: str,
        layer: str,
        furniture: bool,
        font: str | None = None,
        accepted: list | None = None,
        brackets: bool = False,
    ) -> tuple[bytes, str, str]:
        """The job's text in ``fmt``. With ``accepted`` (indexes into the job's fixes), the text
        layer holds only those orthography fixes and ``layer`` must be ``best`` or ``text``. With
        ``brackets``, ( ) [ ] { } of right-to-left lines are turned round (``swap_document``)."""
        job = self.get(job_id)
        if job.doc is None:
            raise RequestError(HTTPStatus.CONFLICT, "the job has no result")
        if fmt not in FORMATS:
            raise RequestError(HTTPStatus.BAD_REQUEST, f"format must be one of {', '.join(FORMATS)}")
        if layer not in LAYERS:
            raise RequestError(HTTPStatus.BAD_REQUEST, f"layer must be one of {', '.join(LAYERS)}")
        if font is not None and not FONT_NAME.fullmatch(font):
            raise RequestError(HTTPStatus.BAD_REQUEST, "font must be a font family name")
        doc = job.doc
        if accepted is not None:
            if layer not in ("best", "text"):
                raise RequestError(HTTPStatus.BAD_REQUEST, "chosen fixes apply to the best or text layer")
            if not isinstance(accepted, list) or not all(type(n) is int and 0 <= n < len(job.fixes) for n in accepted):
                raise RequestError(HTTPStatus.BAD_REQUEST, "accepted must list fix numbers of this job")
            doc = apply_fixes(doc, job.fixes, set(accepted))
        if brackets:
            doc = swap_document(doc)
        body = export(doc, fmt, layer=layer, furniture=furniture, font=font or self.docx_font)
        if isinstance(body, str):
            body = body.encode()
        return body, TYPES[fmt], f"{Path(job.name).stem}.{fmt}"

    def convert(self, name: str, pages, ocr: str, language: str | None = None) -> Job:
        """A conversion job over a page list of the editor (pages of open PDFs, turned as shown)."""
        if ocr not in OCR_MODES:
            raise RequestError(HTTPStatus.BAD_REQUEST, f"ocr must be one of {', '.join(OCR_MODES)}")
        language = _language(language, self.options.get("language", "auto"))
        return self.submit(name, self.workspace.pdf(pages), pages=None, ocr=ocr, password=None, language=language)

    def build(self, pages, fmt: str, name: str, dpi=150, metadata: dict | None = None) -> tuple[bytes, str, str]:
        """A page list as a PDF, a ZIP with a PDF per page, or page images: (body, content type, file name)."""
        stem = safe_stem(name)
        if fmt == "pdf":
            return self.workspace.pdf(pages, metadata), "application/pdf", f"{stem}.pdf"
        if fmt == "split":
            return self.workspace.split(pages, stem), "application/zip", f"{stem}-pages.zip"
        if fmt in ("png", "jpg"):
            return self.workspace.images(pages, fmt, dpi, stem)
        raise RequestError(HTTPStatus.BAD_REQUEST, f"format must be one of {', '.join(EXPORTS)}")

    def close(self) -> None:
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.workspace.close_all()


def _language(value, default: str) -> str:
    """A request's ``language`` (auto, ckb, fa, ar, off), the server's choice when not given."""
    if value is None or value == "":
        return default
    try:
        return parse_language(value if isinstance(value, str) else repr(value))
    except ValueError as exc:
        raise RequestError(HTTPStatus.BAD_REQUEST, str(exc)) from None


def safe_stem(name) -> str:
    """A file name stem without folders or characters file systems refuse."""
    stem = Path(str(name or "")).stem if isinstance(name, str) else ""
    stem = "".join(c for c in stem if c.isprintable() and c not in '<>:"/\\|?*').strip(" .")
    return stem[:120] or "document"


def page_html(token: str, nonce: str) -> bytes:
    html = resources.files("kurdpdf.web").joinpath("index.html").read_text(encoding="utf-8")
    return html.replace("__TOKEN__", token).replace("__NONCE__", nonce).replace("__VERSION__", __version__).encode()


class Handler(BaseHTTPRequestHandler):
    server: Server
    server_version = "kurdpdf"
    sys_version = ""

    def log_message(self, format, *args) -> None:  # noqa: A002 - no request log (URLs carry the token)
        pass

    # -- helpers --------------------------------------------------------------------------------

    def _send(self, status: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        extra = dict(extra or {})
        self.send_header("Cache-Control", extra.pop("Cache-Control", "no-store"))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        for k, v in extra.items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, status: int, data: dict) -> None:
        self._send(status, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def _check_host(self) -> None:
        if self.server.any_host:
            return
        if (self.headers.get("Host") or "").lower() not in self.server.hosts:
            raise RequestError(HTTPStatus.FORBIDDEN, "wrong Host header")

    def _check_token(self, given: str | None) -> None:
        if not given or not hmac.compare_digest(given.encode(), self.server.token.encode()):
            raise RequestError(HTTPStatus.FORBIDDEN, "missing or wrong token; open the address kurdpdf web printed")

    def _handle(self, method) -> None:
        try:
            self._check_host()
            self.server.last_request = time.monotonic()
            method(urllib.parse.urlsplit(self.path))
        except RequestError as exc:
            self._json(exc.status, {"error": str(exc)})
        except Exception as exc:
            traceback.print_exc()
            self._json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": f"{type(exc).__name__}: {exc}"})

    # -- routes ---------------------------------------------------------------------------------

    def do_GET(self) -> None:  # noqa: N802 - http.server names
        self._handle(self._get)

    def do_POST(self) -> None:  # noqa: N802
        self._handle(self._post)

    def _read_body(self, limit: int, what: str) -> bytes:
        try:
            length = int(self.headers.get("Content-Length") or "")
        except ValueError:
            raise RequestError(HTTPStatus.LENGTH_REQUIRED, "Content-Length is required") from None
        if length > limit:
            self.close_connection = True
            # Read (and drop) the body first, so the client gets the message, not a broken pipe.
            left = length if length <= DRAIN_LIMIT else 0
            while left > 0 and (chunk := self.rfile.read(min(left, 1 << 16))):
                left -= len(chunk)
            raise RequestError(
                HTTPStatus.REQUEST_ENTITY_TOO_LARGE, f"the {what} is larger than {limit // (1024 * 1024)} MB"
            )
        return self.rfile.read(length)

    @staticmethod
    def _brackets(value) -> bool:
        """The export's bracket setting: ``keep`` as written or ``swap`` round in right-to-left lines."""
        if value not in BRACKETS:
            raise RequestError(HTTPStatus.BAD_REQUEST, f"brackets must be one of {', '.join(BRACKETS)}")
        return value == "swap"

    def _read_json(self) -> dict:
        try:
            data = json.loads(self._read_body(MAX_JSON, "request"))
        except ValueError:
            raise RequestError(HTTPStatus.BAD_REQUEST, "the request body must be JSON") from None
        if not isinstance(data, dict):
            raise RequestError(HTTPStatus.BAD_REQUEST, "the request body must be a JSON object")
        return data

    def _attachment(self, body: bytes, ctype: str, filename: str) -> None:
        quoted = urllib.parse.quote(filename)
        self._send(HTTPStatus.OK, body, ctype, {"Content-Disposition": f"attachment; filename*=UTF-8''{quoted}"})

    def _get(self, url) -> None:
        query = urllib.parse.parse_qs(url.query)
        icon = pwa.static(url.path)
        if icon is not None:  # icons hold no data: no token, so the browser can fetch them for the manifest
            self._send(HTTPStatus.OK, icon[0], icon[1], {"Cache-Control": "public, max-age=86400"})
            return
        if url.path == "/manifest.webmanifest":
            self._check_token((query.get("token") or [None])[0])
            self._send(HTTPStatus.OK, pwa.manifest(self.server.token), "application/manifest+json")
            return
        if url.path == "/sw.js":
            self._check_token((query.get("token") or [None])[0])
            self._send(HTTPStatus.OK, pwa.service_worker(), "text/javascript; charset=utf-8")
            return
        if url.path == "/":
            self._check_token((query.get("token") or [None])[0])
            nonce = secrets.token_urlsafe(16)
            csp = (
                f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
                "connect-src 'self'; img-src 'self' data: blob:; font-src 'self' data: blob:; "
                "manifest-src 'self'; worker-src 'self'; "
                "base-uri 'none'; form-action 'none'; "
                "frame-ancestors 'none'"
            )
            self._send(
                HTTPStatus.OK,
                page_html(self.server.token, nonce),
                "text/html; charset=utf-8",
                {"Content-Security-Policy": csp},
            )
            return
        self._check_token(self.headers.get("X-KurdPDF-Token"))
        parts = url.path.strip("/").split("/")
        if len(parts) == 3 and parts[:1] == ["api"] and parts[1] == "jobs":
            self._json(HTTPStatus.OK, self.server.app.get(parts[2]).status())
        elif len(parts) == 4 and parts[:2] == ["api", "jobs"] and parts[3] == "export":
            fmt = (query.get("format") or ["txt"])[0]
            layer = (query.get("layer") or ["best"])[0]
            furniture = (query.get("furniture") or ["1"])[0] != "0"
            font = (query.get("font") or [None])[0]
            brackets = self._brackets((query.get("brackets") or ["keep"])[0])
            self._attachment(*self.server.app.export(parts[2], fmt, layer, furniture, font, None, brackets))
        elif parts == ["api", "fonts"]:
            self._json(HTTPStatus.OK, fonts.listing())
        elif len(parts) == 3 and parts[:2] == ["api", "fonts"] and parts[2] in ("preset", "system"):
            found = fonts.font_file(parts[2], (query.get("name") or [""])[0])
            if found is None:
                raise RequestError(HTTPStatus.NOT_FOUND, "that font is not installed on this computer")
            self._send(HTTPStatus.OK, found[0], found[1], {"Cache-Control": "private, max-age=86400"})
        elif parts == ["api", "sources"]:
            self._json(HTTPStatus.OK, {"sources": self.server.app.workspace.list()})
        elif len(parts) == 5 and parts[:2] == ["api", "sources"] and parts[3] == "pages" and parts[4].isdigit():
            try:
                width = int((query.get("width") or ["240"])[0])
                rot = int((query.get("rot") or ["0"])[0])
            except ValueError:
                raise RequestError(HTTPStatus.BAD_REQUEST, "width and rot must be whole numbers") from None
            image = self.server.app.workspace.render(parts[2], int(parts[4]), width, rot)
            self._send(HTTPStatus.OK, image, "image/jpeg")
        else:
            raise RequestError(HTTPStatus.NOT_FOUND, "not found")

    def _post(self, url) -> None:
        self._check_token(self.headers.get("X-KurdPDF-Token"))
        app = self.server.app
        parts = url.path.strip("/").split("/")
        name = urllib.parse.unquote(self.headers.get("X-Filename") or "document.pdf")
        password = urllib.parse.unquote(self.headers.get("X-Password") or "") or None  # never logged
        if parts == ["api", "sources"]:
            data = self._read_body(app.max_upload, "file")
            self._json(HTTPStatus.CREATED, app.workspace.open(name, data, password))
            return
        if len(parts) == 4 and parts[:2] == ["api", "sources"] and parts[3] == "close":
            app.workspace.close(parts[2])
            self._json(HTTPStatus.OK, {"closed": parts[2]})
            return
        if parts == ["api", "export"]:
            req = self._read_json()
            meta = req.get("metadata") if isinstance(req.get("metadata"), dict) else None
            fmt = req.get("format", "pdf")
            self._attachment(*app.build(req.get("pages"), fmt, req.get("name"), req.get("dpi", 150), meta))
            return
        if len(parts) == 4 and parts[:2] == ["api", "jobs"] and parts[3] == "export":
            req = self._read_json()
            font = req.get("font")
            self._attachment(
                *app.export(
                    parts[2],
                    req.get("format", "txt"),
                    req.get("layer", "best"),
                    req.get("furniture", True) is not False,
                    font if isinstance(font, str) else None,
                    req.get("accepted"),
                    self._brackets(req.get("brackets", "keep")),
                )
            )
            return
        if parts == ["api", "convert"]:
            req = self._read_json()
            ocr = req.get("ocr", app.options.get("ocr", "auto"))
            job = app.convert(safe_stem(req.get("name")) + ".pdf", req.get("pages"), ocr, req.get("language"))
            self._json(HTTPStatus.ACCEPTED, {"id": job.id})
            return
        if url.path != "/api/jobs":
            raise RequestError(HTTPStatus.NOT_FOUND, "not found")
        data = self._read_body(app.max_upload, "file")
        query = urllib.parse.parse_qs(url.query)
        job = self.server.app.submit(
            name,
            data,
            pages=parse_pages((query.get("pages") or [""])[0]),
            ocr=(query.get("ocr") or [self.server.app.options.get("ocr", "auto")])[0],
            password=password,
            language=(query.get("language") or [None])[0],
        )
        self._json(HTTPStatus.ACCEPTED, {"id": job.id})


class Server(ThreadingHTTPServer):
    """The HTTP server with the token and Host checks.

    ``listen_socket`` serves a socket that is already listening (systemd socket activation) instead
    of binding ``host`` and ``port``. ``allow_hosts`` adds names the Host header may give (a VPN
    host name; with this port, or without one behind an HTTPS proxy). ``tls`` serves HTTPS with
    that context. With ``idle_timeout`` (seconds), ``serve_forever`` returns after that long
    without a request that passed the Host check, and ``idle_stopped`` is set.
    """

    daemon_threads = True

    def __init__(
        self,
        app,
        host: str = "127.0.0.1",
        port: int = 0,
        token: str | None = None,
        handler: type = Handler,
        *,
        allow_hosts: tuple[str, ...] | list[str] = (),
        listen_socket: socket.socket | None = None,
        idle_timeout: float | None = None,
        tls: ssl.SSLContext | None = None,
    ) -> None:
        self.app = app  # before binding: a failed bind calls server_close, which closes the app
        if listen_socket is None:
            super().__init__((host, port), handler)
        else:
            self.address_family = listen_socket.family
            super().__init__(listen_socket.getsockname(), handler, bind_and_activate=False)
            self.socket.close()
            self.socket = listen_socket
            self.server_address = listen_socket.getsockname()
            self.server_name, self.server_port = self.server_address[0], self.server_address[1]
            host = self.server_address[0]
        self.tls = tls
        if tls is not None:  # the handshake runs in the request's thread, not in accept()
            self.socket = tls.wrap_socket(self.socket, server_side=True, do_handshake_on_connect=False)
        self.token = token or secrets.token_urlsafe(24)
        self.port = self.server_address[1]
        self.any_host = host in ("0.0.0.0", "::", "")
        names = {*LOCAL_NAMES, host if ":" not in host else f"[{host}]", *(n.strip().lower() for n in allow_hosts)}
        self.hosts = {f"{n}:{self.port}".lower() for n in names if n}
        self.hosts |= {n.strip().lower() for n in allow_hosts if n.strip()}
        self.idle_timeout = idle_timeout
        self.idle_stopped = False
        self.last_request = time.monotonic()

    def process_request_thread(self, request, client_address) -> None:
        if self.tls is not None:
            try:
                request.settimeout(30)
                request.do_handshake()
            except OSError, ValueError:  # ssl.SSLError is an OSError: plain HTTP, bad client, timeout
                self.shutdown_request(request)
                return
        super().process_request_thread(request, client_address)

    def serve_forever(self, poll_interval: float = 0.5) -> None:
        if self.idle_timeout:
            self.last_request = time.monotonic()
            threading.Thread(target=self._watch_idle, daemon=True).start()
        super().serve_forever(poll_interval)

    def _watch_idle(self) -> None:
        step = min(30.0, max(self.idle_timeout / 4, 0.05))
        while True:
            time.sleep(step)
            if time.monotonic() - self.last_request >= self.idle_timeout:
                self.idle_stopped = True
                self.shutdown()
                return

    @property
    def url(self) -> str:
        host = self.server_address[0]
        shown = "127.0.0.1" if self.any_host else (f"[{host}]" if ":" in host else host)
        scheme = "https" if self.tls is not None else "http"
        return f"{scheme}://{shown}:{self.port}/?token={self.token}"

    def server_close(self) -> None:
        super().server_close()
        self.app.close()
