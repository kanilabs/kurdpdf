/* The playground's engine: Pyodide with KurdPDF in a Web Worker, answering the page's API calls
   through kurdpdf.web's own request handler (playground.py). */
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
  post("stage", { text: "Loading Python", step: 1 });
  const base = `https://cdn.jsdelivr.net/pyodide/v${manifest.pyodide}/full/`;
  importScripts(base + "pyodide.js");
  py = await loadPyodide({ indexURL: base });
  post("stage", { text: "Loading PyMuPDF", step: 2 });
  await py.loadPackage(manifest.packages);
  post("stage", { text: "Loading HarfBuzz and zimankit", step: 3 });
  const micropip = py.pyimport("micropip");
  for (const path of manifest.wheels) {
    const name = path.split("/").pop();
    py.FS.writeFile("/tmp/" + name, await fetchBytes(path));
    await micropip.install("emfs:/tmp/" + name, { deps: false });
  }
  post("stage", { text: "Loading KurdPDF", step: 4 });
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
  api.set_hooks((id, state, done, total) => post("job", { id, state, done, total }));
  post("ready", { version: manifest.version, commit: manifest.commit });
}

function lastLine(err) {
  const message = String(err && err.message ? err.message : err);
  return message.trim().split("\n").filter(Boolean).pop() || message;
}

self.onmessage = async (event) => {
  const { id, type, method, path, headers, body } = event.data;
  if (type === "init") {
    try {
      await init();
    } catch (err) {
      post("failed", { error: lastLine(err) });
    }
    return;
  }
  let reply;
  try {
    const out = api.request(method, path, JSON.stringify(headers || {}), body ? new Uint8Array(body) : undefined);
    const [status, head, bytes] = out.toJs();
    out.destroy();
    reply = { id, status, headers: JSON.parse(head), body: bytes };
  } catch (err) {
    const text = JSON.stringify({ error: lastLine(err) });
    reply = { id, status: 500, headers: { "Content-Type": "application/json" }, body: new TextEncoder().encode(text) };
  }
  post("reply", reply, [reply.body.buffer]);
  try {
    api.run_pending(); // a conversion the request queued; the page sees its progress through "job"
  } catch (err) {
    post("job", { id: "", state: "failed", done: 0, total: 0, error: lastLine(err) });
  }
};
