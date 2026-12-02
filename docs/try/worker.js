/* KurdPDF in a Web Worker: loads Pyodide, the KurdPDF bundle and its wheels, then answers the page. */
"use strict";

let py = null;
let api = null;

function post(type, data = {}, transfer = []) {
  self.postMessage({ type, ...data }, transfer);
}

async function fetchBytes(url) {
  const resp = await fetch(url);
  if (!resp.ok) throw new Error(`${url}: HTTP ${resp.status}`);
  return new Uint8Array(await resp.arrayBuffer());
}

async function init() {
  const manifest = await (await fetch("manifest.json", { cache: "no-cache" })).json();
  post("stage", { text: "Loading Python…" });
  const base = `https://cdn.jsdelivr.net/pyodide/v${manifest.pyodide}/full/`;
  importScripts(base + "pyodide.js");
  py = await loadPyodide({ indexURL: base });
  post("stage", { text: "Loading PyMuPDF…" });
  await py.loadPackage(manifest.packages);
  post("stage", { text: "Loading HarfBuzz and zimankit…" });
  const micropip = py.pyimport("micropip");
  for (const path of manifest.wheels) {
    const name = path.split("/").pop();
    py.FS.writeFile("/tmp/" + name, await fetchBytes(path));
    await micropip.install("emfs:/tmp/" + name, { deps: false });
  }
  post("stage", { text: "Loading KurdPDF…" });
  py.FS.writeFile("/tmp/kurdpdf.zip", await fetchBytes(manifest.bundle));
  py.FS.writeFile("/tmp/playground.py", await fetchBytes("playground.py"));
  await py.runPythonAsync(`
import sys, zipfile
zipfile.ZipFile("/tmp/kurdpdf.zip").extractall("/home/pyodide/kurdpdf-src")
sys.path.insert(0, "/home/pyodide/kurdpdf-src")
sys.path.insert(0, "/tmp")
import playground
`);
  api = py.pyimport("playground");
  post("ready", { version: manifest.version, commit: manifest.commit });
}

const handlers = {
  async open({ bytes, password }) {
    py.FS.writeFile("/tmp/input.pdf", new Uint8Array(bytes));
    return JSON.parse(api.open_pdf(password || ""));
  },
  async wordlist({ bytes, name }) {
    if (!bytes) {
      api.clear_wordlist();
      return {};
    }
    const safe = name.replace(/[^A-Za-z0-9._-]/g, "_").slice(-80) || "wordlist.tsv";
    const path = "/tmp/wordlist-" + safe;
    py.FS.writeFile(path, new Uint8Array(bytes));
    try {
      return JSON.parse(api.set_wordlist(path));
    } finally {
      py.FS.unlink(path);
    }
  },
  async convert({ pages, password, language, tables, orthography }) {
    const progress = (done, total) => post("progress", { done, total });
    const list = pages ? py.toPy(pages) : null;
    try {
      return JSON.parse(api.convert(list, password || "", language, tables, orthography, progress));
    } finally {
      if (list) list.destroy();
    }
  },
  async texts({ swap }) {
    return JSON.parse(api.texts(swap));
  },
  async save({ format, layer, furniture, separators, swap }) {
    const out = api.save(format, layer, furniture, separators, swap);
    const bytes = out.toJs();
    out.destroy();
    return { bytes };
  },
};

self.onmessage = async (event) => {
  const { id, type, ...data } = event.data;
  try {
    if (type === "init") {
      await init();
      return;
    }
    const result = await handlers[type](data);
    const transfer = result && result.bytes ? [result.bytes.buffer] : [];
    post("reply", { id, result }, transfer);
  } catch (err) {
    const message = String(err && err.message ? err.message : err);
    // a Python traceback: show its last line
    const last = message.trim().split("\n").filter(Boolean).pop() || message;
    if (type === "init") post("failed", { error: last });
    else post("reply", { id, error: last });
  }
};
