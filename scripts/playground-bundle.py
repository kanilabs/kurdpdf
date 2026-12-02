#!/usr/bin/env python3
"""Build the in-browser playground (docs/try/) next to the built site.

    uv run --only-group docs zensical build --strict
    uv run python scripts/playground-bundle.py   # writes site/try/{index.html,icons,kurdpdf.zip,wheels/,manifest.json}

The playground is the page of ``kurdpdf web`` itself (``src/kurdpdf/web/index.html``), changed only
where a static site differs from the local server (no token, relative icons, no install manifest)
and with ``shim.js`` loaded first: it sends the page's /api/ calls to KurdPDF running in a Web
Worker. Every change must apply exactly once, so an edit to the page that breaks one fails here.

Pyodide runs Python 3.13 and KurdPDF is written for 3.14. The only 3.14 syntax in the source is
``except A, B:`` without parentheses (PEP 758), so the bundle adds them and every module is
checked to parse as 3.13. The wheels Pyodide does not carry (uharfbuzz, zimankit, python-docx)
are downloaded from PyPI at the versions in uv.lock and checked against PyPI's sha256. The site
serves them itself, so the page loads nothing from PyPI.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import io
import json
import os
import re
import subprocess
import tomllib
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PYODIDE = "0.29.3"  # Python 3.13, platform pyodide_2025_0
PLATFORM = "pyodide_2025_0_wasm32"
# packages of the Pyodide distribution itself, loaded from its CDN
PYODIDE_PACKAGES = ["micropip", "pymupdf", "pillow", "lxml", "typing-extensions", "ssl"]
WHEELS = ["uharfbuzz", "zimankit", "python-docx"]
# not needed in a browser: the command line and the agent skill
SKIP = ("kurdpdf/data/skills/", "kurdpdf/commands/")
MAIN_SCRIPT = '<script nonce="__NONCE__">\n"use strict";\nconst TOKEN'
# (old, new) changes of the web page: each must occur exactly once
PAGE_EDITS = [
    ("<title>KurdPDF</title>", "<title>KurdPDF Playground</title>"),
    ('<link rel="manifest" href="/manifest.webmanifest?token=__TOKEN__">\n', ""),
    ('<link rel="icon" href="/icon.svg"', '<link rel="icon" href="icon.svg"'),
    ('<img src="/icon.svg" alt=""><span>KurdPDF</span>', '<img src="icon.svg" alt=""><span>KurdPDF</span>'),
    ('      <img src="/icon.svg" alt="">\n', '      <img src="icon.svg" alt="">\n'),
    ('<link rel="apple-touch-icon" href="/icon-180.png">', '<link rel="apple-touch-icon" href="icon-180.png">'),
    ('try { history.replaceState(null, "", "/"); }', "try { /* no token in the address here */ }"),
    (
        '  if ("serviceWorker" in navigator) navigator.serviceWorker.register('
        '"/sw.js?token=" + encodeURIComponent(TOKEN)).catch(() => {});\n',
        "",
    ),
    (MAIN_SCRIPT, '<link rel="stylesheet" href="shim.css">\n<script src="shim.js"></script>\n' + MAIN_SCRIPT),
]
ICONS = ["icon.svg", "icon-180.png", "favicon.ico"]
EXCEPT = re.compile(r"^(\s*except\s+)(?!\()([^:\n]+?,[^:\n]+?)(\s+as\s+\w+)?:", re.M)


def locked_versions() -> dict[str, str]:
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    return {p["name"]: p["version"] for p in lock["package"]}


def bundle(out: Path, version: str) -> int:
    src = ROOT / "src" / "kurdpdf"
    count = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(src.rglob("*")):
            rel = path.relative_to(src.parent).as_posix()
            if path.is_dir() or "__pycache__" in rel or rel.startswith(SKIP):
                continue
            if path.suffix == ".py":
                text = EXCEPT.sub(lambda m: f"{m[1]}({m[2]}){m[3] or ''}:", path.read_text(encoding="utf-8"))
                try:
                    ast.parse(text, rel, feature_version=(3, 13))
                except SyntaxError as exc:
                    raise SystemExit(f"{rel}:{exc.lineno}: does not parse as Python 3.13: {exc.msg}") from exc
                z.writestr(rel, text)
                count += 1
            else:
                z.write(path, rel)
        # so importlib.metadata finds the version
        metadata = f"Metadata-Version: 2.1\nName: kurdpdf\nVersion: {version}\n"
        z.writestr(f"kurdpdf-{version}.dist-info/METADATA", metadata)
    return count


def page(out: Path, version: str) -> None:
    """The web page of ``kurdpdf web`` as the playground's index.html, with its icons."""
    from kurdpdf.web import pwa

    html = (ROOT / "src" / "kurdpdf" / "web" / "index.html").read_text(encoding="utf-8")
    for old, new in PAGE_EDITS:
        if html.count(old) != 1:
            raise SystemExit(f"web/index.html: {old[:60]!r} occurs {html.count(old)} times, not once")
        html = html.replace(old, new)
    html = html.replace("__TOKEN__", "playground").replace("__NONCE__", "").replace("__VERSION__", version)
    (out / "index.html").write_text(html, encoding="utf-8")
    for name in ICONS:
        (out / name).write_bytes(pwa.static("/" + name)[0])


def fetch(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "kurdpdf-playground-build"})
    with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 - fixed https URLs
        return resp.read()


def wheel(name: str, version: str, dest: Path) -> str:
    info = json.loads(fetch(f"https://pypi.org/pypi/{name}/{version}/json"))
    files = [f for f in info["urls"] if f["filename"].endswith(".whl")]
    pick = next((f for f in files if "pyemscripten_2025_0" in f["filename"] or PLATFORM in f["filename"]), None)
    pick = pick or next((f for f in files if f["filename"].endswith("-none-any.whl")), None)
    if pick is None:
        raise SystemExit(f"{name} {version} has no wheel for Pyodide ({PLATFORM}) on PyPI")
    data = fetch(pick["url"])
    if hashlib.sha256(data).hexdigest() != pick["digests"]["sha256"]:
        raise SystemExit(f"{pick['filename']}: sha256 does not match PyPI")
    zipfile.ZipFile(io.BytesIO(data)).testzip()
    # PEP 783's name for the platform Pyodide 0.29 calls pyodide_2025_0; micropip knows only the old one
    filename = pick["filename"].replace("pyemscripten_2025_0_wasm32", PLATFORM)
    (dest / filename).write_bytes(data)
    return filename


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", type=Path, default=ROOT / "site" / "try", help="folder of the built playground page")
    args = parser.parse_args()
    out: Path = args.out
    if not (out / "shim.js").is_file():
        raise SystemExit(f"{out}/shim.js is missing: build the site first")
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    commit = (
        os.environ.get("GITHUB_SHA")
        or subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=ROOT).stdout.strip()
    )
    page(out, version)
    modules = bundle(out / "kurdpdf.zip", version)
    wheels_dir = out / "wheels"
    wheels_dir.mkdir(exist_ok=True)
    locked = locked_versions()
    wheels = [f"wheels/{wheel(name, locked[name], wheels_dir)}" for name in WHEELS]
    manifest = {
        "version": version,
        "commit": commit[:12],
        "pyodide": PYODIDE,
        "packages": PYODIDE_PACKAGES,
        "wheels": wheels,
        "bundle": "kurdpdf.zip",
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"kurdpdf.zip: {modules} modules; wheels: {', '.join(Path(w).name for w in wheels)}")


if __name__ == "__main__":
    main()
