"""``kurdpdf review serve``: the local review dashboard.

Same protections as ``kurdpdf web`` (127.0.0.1, per-run token, Host check, CSP with a nonce, no
request log); the page renders all PDF-derived text with ``textContent`` only.
"""

from __future__ import annotations

import json
import secrets
import threading
from http import HTTPStatus
from importlib import resources

from .. import __version__
from ..web import Handler, RequestError
from . import pwa
from .fonts import MAX_FONT, FontStore
from .store import STATUSES, ReviewStore, check_chars, describe, parse_codepoints

MAX_BODY = 64 * 1024
WRONG_TOKEN = b"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Glyph review</title></head>
<body style="font:15px/1.5 system-ui,sans-serif;padding:24px;max-width:36em;margin:auto">
<h1 style="font-size:18px">This link has no token, or an old one</h1>
<p>Open the link the server printed, or run <code>kurdpdf-review url</code> on the laptop. To keep one link
(and an installed app) working, serve with <code>--keep-token</code>.</p></body></html>
"""


class ReviewApp:
    def __init__(self, store: ReviewStore) -> None:
        self.store = store
        self.fonts = FontStore(store.root / "fonts")
        self._lock = threading.Lock()
        self._cache: tuple[tuple, dict, list] | None = None

    def _signature(self) -> tuple:
        d = self.store.scans_dir
        if not d.is_dir():
            return ()
        return tuple(sorted((p.name, p.stat().st_mtime_ns) for p in d.glob("*.json")))

    def _items(self) -> tuple[dict, list]:
        with self._lock:
            sig = self._signature()
            if self._cache is None or self._cache[0] != sig:
                items, files = self.store.items()
                self._cache = (sig, items, files)
            return self._cache[1], self._cache[2]

    @staticmethod
    def _status(label: dict | None) -> str:
        return label["status"] if label else "remaining"

    def summary(self) -> dict:
        items, files = self._items()
        labels = self.store.labels()
        status = {s: 0 for s in ("remaining", *STATUSES)}
        kinds = {"unresolved": 0, "uncertain": 0}
        occ = {s: 0 for s in status}
        fonts: dict[tuple, dict] = {}
        for key, it in items.items():
            st = self._status(labels.get(key))
            status[st] += 1
            occ[st] += it["count"]
            kinds[it["kind"]] += 1
            for f in it["fonts"]:
                row = fonts.setdefault(
                    (f["name"], f["class"]), {"name": f["name"], "class": f["class"], "keys": set(), "files": set()}
                )
                row["keys"].add(key)
                row["files"].add(f["file"])
        font_rows = []
        for row in fonts.values():
            keys = row["keys"]
            font_rows.append(
                {
                    "name": row["name"],
                    "class": row["class"],
                    "keys": len(keys),
                    "occurrences": sum(items[k]["count"] for k in keys),
                    "reviewed": sum(k in labels for k in keys),
                    "files": len(row["files"]),
                }
            )
        font_rows.sort(key=lambda r: -r["occurrences"])
        gone = [
            {"key": k, "status": v["status"], "chars": v["chars"], "fonts": v.get("fonts", [])}
            for k, v in labels.items()
            if k not in items
        ]
        return {
            "version": __version__,
            "store": str(self.store.root),
            "keys": len(items),
            "occurrences": sum(it["count"] for it in items.values()),
            "status": status,
            "status_occurrences": occ,
            "kinds": kinds,
            "files": files,
            "fonts": font_rows,
            "labels_not_in_queue": gone,
            "checks": self.store.checks().get("summary"),
        }

    def items(self) -> list[dict]:
        items, _ = self._items()
        labels = self.store.labels()
        checks = self.store.checks().get("keys", {})
        out = []
        for key, it in items.items():
            label = labels.get(key)
            out.append(
                {
                    "key": key,
                    "kind": it["kind"],
                    "count": it["count"],
                    "pages": it["pages"],
                    "files": [f["id"] for f in it["files"]],
                    "fonts": sorted({f["name"] for f in it["fonts"]}),
                    "classes": sorted({f["class"] for f in it["fonts"]}),
                    "gids": it["gids"][:8],
                    "svg": it["svg"],
                    "advance": it["advance"],
                    "extents": it["extents"],
                    "status": self._status(label),
                    "chars": label["chars"] if label else "",
                    "suggestion": it["suggestions"][0]["chars"] if it["suggestions"] else "",
                    "check": checks.get(key, {}).get("verdict"),
                }
            )
        out.sort(key=lambda r: (-r["count"], r["key"]))
        return out

    def item(self, key: str) -> dict:
        items, _ = self._items()
        it = items.get(key)
        if it is None:
            raise RequestError(HTTPStatus.NOT_FOUND, "no such glyph in the scans")
        occurrences, total = self.store.occurrences(key)
        suggestions = [{**s, "describe": describe(s["chars"])} for s in it["suggestions"][:16]]
        return {
            **it,
            "suggestions": suggestions,
            "occurrences": occurrences,
            "occurrence_total": total,
            "label": self.store.labels().get(key),
            "history": self.store.log(key=key),
            "check": self.store.checks().get("keys", {}).get(key),
        }

    def decide(self, body: dict) -> dict:
        key = body.get("key")
        if not isinstance(key, str):
            raise RequestError(HTTPStatus.BAD_REQUEST, "key is required")
        items, _ = self._items()
        if key not in items:
            raise RequestError(HTTPStatus.NOT_FOUND, "no such glyph in the scans")
        status = body.get("status")
        chars = body.get("chars") or ""
        cps = body.get("codepoints") or ""
        note = body.get("note") or ""
        if not all(isinstance(v, str) for v in (status, chars, cps, note)):
            raise RequestError(HTTPStatus.BAD_REQUEST, "status, chars, codepoints and note are strings")
        try:
            if cps.strip():
                from_cps = parse_codepoints(cps)
                if chars and chars != from_cps:
                    raise ValueError("the characters and the code points disagree")
                chars = from_cps
            label = self.store.decide(key, status, chars, note.strip(), items[key])
        except ValueError as exc:
            raise RequestError(HTTPStatus.BAD_REQUEST, str(exc)) from None
        return {"label": label}

    def describe(self, chars: str, cps: str) -> dict:
        try:
            if cps.strip():
                chars = parse_codepoints(cps)
            check_chars(chars)
        except ValueError as exc:
            return {"error": str(exc), "chars": chars, "describe": []}
        return {"chars": chars, "describe": describe(chars)}

    def close(self) -> None:
        pass


def page_html(token: str, nonce: str) -> bytes:
    html = resources.files("kurdpdf.review").joinpath("index.html").read_text(encoding="utf-8")
    return html.replace("__TOKEN__", token).replace("__NONCE__", nonce).replace("__VERSION__", __version__).encode()


class ReviewHandler(Handler):
    def _get(self, url) -> None:
        import urllib.parse

        query = urllib.parse.parse_qs(url.query)
        app: ReviewApp = self.server.app
        icon = pwa.static(url.path)
        if icon is not None:  # icons hold no data: no token, so the browser can fetch them for the manifest
            self._send(HTTPStatus.OK, icon[0], icon[1])
            return
        given = (query.get("token") or [None])[0]
        if url.path == "/manifest.webmanifest":
            self._check_token(given)
            self._send(HTTPStatus.OK, pwa.manifest(self.server.token), "application/manifest+json")
            return
        if url.path == "/sw.js":
            self._check_token(given)
            self._send(HTTPStatus.OK, pwa.service_worker(), "text/javascript; charset=utf-8")
            return
        if url.path == "/":
            try:
                self._check_token(given)
            except RequestError:
                self._send(HTTPStatus.FORBIDDEN, WRONG_TOKEN, "text/html; charset=utf-8")
                return
            nonce = secrets.token_urlsafe(16)
            csp = (
                f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
                "connect-src 'self'; img-src 'self' blob: data:; font-src 'self' blob: data:; "
                "manifest-src 'self'; worker-src 'self'; "
                "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
            )
            body = page_html(self.server.token, nonce)
            self._send(HTTPStatus.OK, body, "text/html; charset=utf-8", {"Content-Security-Policy": csp})
            return
        self._check_token(self.headers.get("X-KurdPDF-Token"))
        parts = [urllib.parse.unquote(p) for p in url.path.strip("/").split("/")]
        if parts == ["api", "summary"]:
            self._json(HTTPStatus.OK, app.summary())
        elif parts == ["api", "items"]:
            self._json(HTTPStatus.OK, {"items": app.items()})
        elif len(parts) == 3 and parts[:2] == ["api", "items"]:
            self._json(HTTPStatus.OK, app.item(parts[2]))
        elif parts == ["api", "log"]:
            try:
                limit = int((query.get("limit") or ["200"])[0])
            except ValueError:
                limit = 200
            self._json(HTTPStatus.OK, {"log": app.store.log(limit=max(1, min(limit, 5000)))})
        elif parts == ["api", "describe"]:
            chars = (query.get("chars") or [""])[0]
            cps = (query.get("codepoints") or [""])[0]
            self._json(HTTPStatus.OK, app.describe(chars, cps))
        elif parts == ["api", "fonts"]:
            self._json(HTTPStatus.OK, app.fonts.listing())
        elif len(parts) == 3 and parts[:2] == ["api", "fonts"]:
            found = app.fonts.file(parts[2])
            if found is None:
                raise RequestError(HTTPStatus.NOT_FOUND, "no such font")
            self._send(HTTPStatus.OK, found[0], found[1])
        elif len(parts) == 4 and parts[:2] == ["api", "crops"]:
            path = app.store.crop_file(parts[2], parts[3])
            if path is None:
                raise RequestError(HTTPStatus.NOT_FOUND, "no such crop")
            self._send(HTTPStatus.OK, path.read_bytes(), "image/png")
        else:
            raise RequestError(HTTPStatus.NOT_FOUND, "not found")

    def _post(self, url) -> None:
        import urllib.parse

        self._check_token(self.headers.get("X-KurdPDF-Token"))
        app: ReviewApp = self.server.app
        routes = ("/api/reviews", "/api/fonts/path", "/api/fonts/remove", "/api/fonts/upload")
        if url.path not in routes:
            raise RequestError(HTTPStatus.NOT_FOUND, "not found")
        try:
            length = int(self.headers.get("Content-Length") or "")
        except ValueError:
            raise RequestError(HTTPStatus.LENGTH_REQUIRED, "Content-Length is required") from None
        if url.path == "/api/fonts/upload":
            if length > MAX_FONT:
                self.close_connection = True
                raise RequestError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "the font is larger than 20 MB")
            name = (urllib.parse.parse_qs(url.query).get("name") or [""])[0]
            try:
                font = app.fonts.add(self.rfile.read(length), name, "upload")
            except ValueError as exc:
                raise RequestError(HTTPStatus.BAD_REQUEST, str(exc)) from None
            self._json(HTTPStatus.OK, {"font": font})
            return
        if length > MAX_BODY:
            self.close_connection = True
            raise RequestError(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "the request is too large")
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            raise RequestError(HTTPStatus.BAD_REQUEST, "the body is not JSON") from None
        if not isinstance(body, dict):
            raise RequestError(HTTPStatus.BAD_REQUEST, "the body is not a JSON object")
        if url.path == "/api/reviews":
            self._json(HTTPStatus.OK, app.decide(body))
            return
        value = body.get("path" if url.path == "/api/fonts/path" else "id")
        if not isinstance(value, str) or not value.strip():
            raise RequestError(HTTPStatus.BAD_REQUEST, "path or id is required")
        if url.path == "/api/fonts/remove":
            if not app.fonts.remove(value):
                raise RequestError(HTTPStatus.NOT_FOUND, "no such font")
            self._json(HTTPStatus.OK, {"removed": value})
            return
        name = body.get("name") if isinstance(body.get("name"), str) else ""
        try:
            font = app.fonts.add_path(value.strip(), name)
        except ValueError as exc:
            raise RequestError(HTTPStatus.BAD_REQUEST, str(exc)) from None
        self._json(HTTPStatus.OK, {"font": font})
