"""``kurdpdf web``: serve the local web page until Ctrl-C."""

from __future__ import annotations

import webbrowser

from ..config import user_data_dir
from ..errors import ConfigError, InputError
from ..output import Output
from ..web import LOCAL_NAMES, App, Server
from . import extractor_options
from .review import kept_token


def run(args, cfg, out: Output) -> int:
    host = args.host or cfg.web.host
    port = args.port if args.port is not None else cfg.web.port
    if not isinstance(port, int) or not 0 <= port <= 65535:
        raise ConfigError(f"port must be a whole number from 0 to 65535, not {port!r}")
    max_mb = args.max_upload_mb or cfg.web.max_upload_mb
    if max_mb <= 0:
        raise InputError(f"--max-upload-mb must be above 0, not {max_mb}")
    app = App(
        extractor_options(args, cfg), max_upload_mb=max_mb, docx_font=args.docx_font or cfg.output.docx_font or None
    )
    token = kept_token(user_data_dir() / "web-token") if getattr(args, "keep_token", False) else None
    try:
        server = Server(app, host, port, token)
    except OSError as exc:
        app.close()
        raise InputError(
            f"cannot listen on {host}:{port}: {exc.strerror or exc}", "Pick another port: kurdpdf web --port 0"
        ) from None
    try:
        if host.strip("[]") not in {n.strip("[]") for n in LOCAL_NAMES}:
            out.warn(
                f"listening on {host}: anyone who can reach this address and has the token can convert files "
                "and read the results"
            )
        out.text(f"KurdPDF web: {server.url}")
        out.info("Press Ctrl-C to stop.")
        if not args.no_browser and cfg.web.open_browser:
            webbrowser.open(server.url)
        server.serve_forever()
    except KeyboardInterrupt:
        out.info("stopped")
    finally:
        server.server_close()
    return 0
