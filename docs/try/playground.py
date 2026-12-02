"""The playground: ``kurdpdf web`` running in the visitor's browser (Pyodide).

The page is the local web page itself (``kurdpdf/web/index.html``). Its API calls go to this module
instead of a server: ``request`` feeds them to the same ``Handler`` and ``App`` that ``kurdpdf web``
uses, so both answer alike. Pyodide has no threads, so a conversion job waits in ``_Later`` and the
worker runs it right after replying to the request that queued it. PDFs live in Pyodide's memory
and are never sent anywhere. OCR needs the Tesseract program, so it is off here.
"""

from __future__ import annotations

import io
import json
from types import SimpleNamespace

import kurdpdf.web as web

TOKEN = "playground"
_hooks: dict = {"job": None}  # JS callback (id, state, done, total)


def _report(job) -> None:
    if _hooks["job"] is not None:
        _hooks["job"](job.id, job.state, job.done, job.total)


class _Job(web.Job):
    """A job that tells the page its progress while the worker is busy running it."""

    def __setattr__(self, name, value) -> None:
        object.__setattr__(self, name, value)
        if name in ("done", "total") and hasattr(self, "total"):
            _report(self)


web.Job = _Job  # App.submit creates jobs by this name


class _Later:
    """Stands in for the thread pool: jobs run one by one when ``run_pending`` is called."""

    def __init__(self) -> None:
        self.tasks: list = []

    def submit(self, fn, *args) -> None:
        self.tasks.append((fn, args))

    def shutdown(self, **_) -> None:
        self.tasks.clear()


class _App(web.App):
    def submit(self, name, data, *, pages, ocr, password, language=None):
        # no Tesseract in a browser: every job reads the text layer only
        return super().submit(name, data, pages=pages, ocr="never", password=password, language=language)


APP = _App({"ocr": "never", "language": "auto"})
APP.pool = _Later()
SERVER = SimpleNamespace(app=APP, token=TOKEN, any_host=True, hosts=(), last_request=0.0)


class _Headers(dict):
    def get(self, key, default=None):
        return super().get(key.lower(), default)


class _Call(web.Handler):
    """One request through ``web.Handler`` without a socket."""

    def __init__(self, method: str, path: str, headers: dict, body: bytes) -> None:  # noqa: D107
        self.server = SERVER
        self.command = method
        self.path = path
        self.headers = _Headers({k.lower(): v for k, v in headers.items()})
        self.headers["content-length"] = str(len(body))
        self.rfile = io.BytesIO(body)
        self.wfile = io.BytesIO()
        self.close_connection = False
        self.status = 500
        self.out: dict = {}

    def send_response(self, code, message=None) -> None:
        self.status = int(code)

    def send_header(self, keyword, value) -> None:
        self.out[keyword] = value

    def end_headers(self) -> None:
        pass


def set_hooks(job) -> None:
    _hooks["job"] = job


def request(method: str, path: str, headers: str, body) -> list:
    """``[status, headers JSON, body bytes]`` for one API call of the page."""
    data = bytes(body.to_bytes()) if body is not None else b""  # a JS Uint8Array
    call = _Call(method, path, json.loads(headers), data)
    call._handle(call._post if method == "POST" else call._get)
    return [call.status, json.dumps(call.out), call.wfile.getvalue()]


def run_pending() -> None:
    """Run the conversion jobs requests queued, telling the page when each ends."""
    while APP.pool.tasks:
        fn, args = APP.pool.tasks.pop(0)
        fn(*args)
        _report(args[0])
