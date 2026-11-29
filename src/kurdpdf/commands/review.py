"""``kurdpdf review``: scan PDFs for glyphs to review, serve the review dashboard, check decisions."""

from __future__ import annotations

import os
import re
import secrets
import socket
import ssl
import webbrowser
from collections import Counter
from pathlib import Path

from ..errors import InputError
from ..extract import KurdPDF
from ..output import Output
from ..review.scan import file_hash, scan_file
from ..review.store import ReviewStore, now
from ..web import LOCAL_NAMES
from . import extractor_options
from .convert import expand_inputs


def run(args, cfg, out: Output) -> int:
    store = ReviewStore(args.dir)
    if args.review_command == "scan":
        return _scan(args, cfg, out, store)
    if args.review_command == "serve":
        return _serve(args, out, store)
    return _check(args, cfg, out, store)


def _scan(args, cfg, out: Output, store: ReviewStore) -> int:
    files = expand_inputs(args.inputs, args.recursive)
    if not files:
        raise InputError("no PDF files found", "Give PDF files, folders or a quoted glob: kurdpdf review scan books/")
    options = extractor_options(args, cfg)
    store.init()
    failed = 0
    for path in dict.fromkeys(p.resolve() for p in files):
        try:
            record = scan_file(
                path, store, options, pages=args.pages, uncertain=not args.no_uncertain, rescan=args.rescan
            )
        except Exception as exc:  # one bad file does not stop the batch
            failed += 1
            out.warn(f"{path.name}: {exc}")
            continue
        if record is None:
            out.info(f"{path.name}: already scanned with this version (--rescan to scan again)")
            continue
        c = record["counts"]
        out.text(
            f"{path.name}: {c['unresolved']} unresolved and {c['uncertain']} uncertain glyphs, "
            f"{c['keys']} outlines, {c['scanned_pages']} pages"
        )
    out.info(f"Saved in {store.root}. Review them with: kurdpdf review serve --dir {store.root}")
    return 1 if failed else 0


def kept_token(path: Path) -> str:
    """The token saved at ``path`` (readable by the owner only), made the first time."""
    try:
        token = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        token = ""
    if re.fullmatch(r"[A-Za-z0-9_-]{32,}", token):
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return token
    token = secrets.token_urlsafe(24)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(token + "\n")
    return token


def systemd_socket() -> socket.socket | None:
    """The listening socket systemd passed (socket activation), or None."""
    if os.environ.get("LISTEN_PID") != str(os.getpid()) or os.environ.get("LISTEN_FDS") != "1":
        return None
    for name in ("LISTEN_PID", "LISTEN_FDS", "LISTEN_FDNAMES"):
        os.environ.pop(name, None)
    return socket.socket(fileno=3)


def tls_context(cert: str | None, key: str | None) -> ssl.SSLContext | None:
    """The HTTPS context for ``--tls-cert`` and ``--tls-key``, or None without them."""
    if not cert and not key:
        return None
    if not cert:
        raise InputError("--tls-key needs --tls-cert", "Give both: --tls-cert cert.pem --tls-key key.pem")
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    try:
        ctx.load_cert_chain(cert, key or None)
    except (OSError, ssl.SSLError) as exc:
        raise InputError(
            f"cannot load the TLS certificate {cert}: {exc}",
            "Make one with: scripts/kurdpdf-review cert --host <address>",
        ) from None
    return ctx


def _serve(args, out: Output, store: ReviewStore) -> int:
    from ..review.server import ReviewApp, ReviewHandler
    from ..web import Server

    if args.port is not None and not 0 <= args.port <= 65535:
        raise InputError(f"--port must be a whole number from 0 to 65535, not {args.port}")
    if args.idle_minutes is not None and args.idle_minutes < 0:
        raise InputError(f"--idle-minutes must be 0 or more, not {args.idle_minutes}")
    tls = tls_context(args.tls_cert, args.tls_key)
    store.init()
    token = kept_token(store.root / "token") if args.keep_token else None
    listen = systemd_socket()
    idle = args.idle_minutes * 60 if args.idle_minutes else None
    app = ReviewApp(store)
    try:
        server = Server(
            app,
            args.host,
            args.port if args.port is not None else 8766,
            token=token,
            handler=ReviewHandler,
            allow_hosts=args.allow_host or (),
            listen_socket=listen,
            idle_timeout=idle,
            tls=tls,
        )
    except OSError as exc:
        raise InputError(
            f"cannot listen on {args.host}:{args.port}: {exc.strerror or exc}",
            "Pick another port: kurdpdf review serve --port 0",
        ) from None
    host = str(server.server_address[0])
    try:
        if host.strip("[]") not in {n.strip("[]") for n in LOCAL_NAMES}:
            out.warn(f"listening on {host}: anyone who can reach this address and has the token can review")
        if listen is None:
            out.text(f"KurdPDF review: {server.url}")
        else:  # the journal is no place for the token
            out.text(f"KurdPDF review: {server.url.split('?')[0]} (started by systemd; the link: kurdpdf-review url)")
        stop = f"Stops after {args.idle_minutes} idle minutes" if idle else "Press Ctrl-C to stop"
        out.info(f"Store: {store.root}. {stop}.")
        if not args.no_browser and listen is None:
            webbrowser.open(server.url)
        server.serve_forever()
        if server.idle_stopped:
            out.info(f"stopped after {args.idle_minutes} minutes without requests")
    except KeyboardInterrupt:
        out.info("stopped")
    finally:
        server.server_close()
    return 0


def _occurrence_key(page: int, xref, gid: int, origin) -> tuple:
    return (page, xref, gid, round(origin[0], 1), round(origin[1], 1))


def _check(args, cfg, out: Output, store: ReviewStore) -> int:
    """Extract the reviewed occurrences again without review labels and compare the engine's reading."""
    labels = {k: v for k, v in store.labels().items() if v["status"] == "resolved"}
    if not labels:
        out.info("No resolved decisions to check.")
        return 0
    options = {k: v for k, v in extractor_options(args, cfg).items() if k not in ("ocr", "review_labels")}
    tally: dict[str, Counter] = {k: Counter() for k in labels}
    engine: dict[str, Counter] = {k: Counter() for k in labels}
    for scan in store.scans():
        f = scan["file"]
        wanted = [o for o in scan.get("occurrences", []) if o["key"] in labels]
        if not wanted:
            continue
        path = Path(f["path"])
        if not path.is_file() or file_hash(path) != f["sha256"]:
            out.warn(f"{f['path']}: file missing or changed since the scan; skipped")
            continue
        pages = sorted({o["page"] for o in wanted})
        doc = KurdPDF(path, ocr="never", **options).extract(keep_glyphs=True, pages=pages)
        found = {}
        for page in doc.pages:
            for g in page.glyphs or []:
                found[_occurrence_key(page.number, g.font_xref, g.gid, g.origin)] = g
        for o in wanted:
            key, want = o["key"], labels[o["key"]]["chars"]
            g = found.get(_occurrence_key(o["page"], o["xref"], o["gid"], o["origin"]))
            if g is None:
                tally[key]["missing"] += 1
            elif g.source is None:
                tally[key]["unresolved"] += 1
            else:
                engine[key][g.chars] += 1
                tally[key]["agree" if g.chars == want else "differ"] += 1
    keys = {}
    for key, t in tally.items():
        if not sum(t.values()):
            continue
        verdict = "differs" if t["differ"] else "agrees" if t["agree"] and not t["unresolved"] else "unresolved"
        keys[key] = {
            "verdict": verdict,
            "label": labels[key]["chars"],
            "agree": t["agree"],
            "differ": t["differ"],
            "unresolved": t["unresolved"],
            "missing": t["missing"],
            "engine": dict(engine[key]),
        }
    summary = {"checked_at": now(), "keys": len(keys), **Counter(v["verdict"] for v in keys.values())}
    store.write_checks({"summary": summary, "keys": keys})
    out.text(
        f"{len(keys)} decisions checked: {summary.get('agrees', 0)} the engine reads alike, "
        f"{summary.get('differs', 0)} it reads differently, {summary.get('unresolved', 0)} it cannot read"
    )
    for key, v in keys.items():
        if v["verdict"] == "differs":
            out.text(f"  {key}: label {v['label']!r}, engine {', '.join(map(repr, v['engine']))}")
    return 0
