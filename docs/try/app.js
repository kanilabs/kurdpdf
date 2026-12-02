/* KurdPDF Playground page: file choice, options, results. The work happens in worker.js. */
"use strict";

const $ = (id) => document.getElementById(id);
const MIME = {
  txt: "text/plain;charset=utf-8",
  md: "text/markdown;charset=utf-8",
  docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  odt: "application/vnd.oasis.opendocument.text",
  rtf: "application/rtf",
  html: "text/html;charset=utf-8",
  tex: "application/x-tex;charset=utf-8",
  epub: "application/epub+zip",
  json: "application/json;charset=utf-8",
};
const DEFAULT_PAGES = 20; // longer PDFs start with the first pages; the field takes any range
const METHOD = {
  raw: "text layer",
  unicode: "Unicode",
  recovered: "recovered",
  mixed: "partly OCR",
  ocr: "OCR",
  "no-text": "no text",
};

const state = {
  worker: null,
  ready: false,
  file: null,
  bytes: null,
  pageCount: 0,
  result: null,
  layer: "best",
  busy: false,
};
let nextId = 1;
const pending = new Map();

function status(text) {
  $("status").textContent = text;
}

function showError(text, hint = "") {
  $("error-text").textContent = text;
  $("error-hint").textContent = hint;
  $("error").hidden = !text;
}

function call(type, data = {}, transfer = []) {
  return new Promise((resolve, reject) => {
    const id = nextId++;
    pending.set(id, { resolve, reject });
    state.worker.postMessage({ id, type, ...data }, transfer);
  });
}

function startWorker() {
  state.worker = new Worker("worker.js");
  state.worker.onmessage = ({ data }) => {
    if (data.type === "stage") status(data.text);
    else if (data.type === "ready") {
      state.ready = true;
      $("build").textContent = `KurdPDF ${data.version} (${data.commit}).`;
      status(state.file ? "" : "Ready.");
      updateButtons();
      if (state.bytes) probe();
    } else if (data.type === "failed") {
      status("");
      showError("The engine could not start: " + data.error, "Reload the page, or try another browser.");
    } else if (data.type === "progress") {
      const pct = data.total ? Math.round((100 * data.done) / data.total) : 0;
      $("bar").style.width = pct + "%";
      $("progress-text").textContent = `Page ${data.done} of ${data.total}`;
    } else if (data.type === "reply") {
      const p = pending.get(data.id);
      pending.delete(data.id);
      if (data.error) p.reject(new Error(data.error));
      else p.resolve(data.result);
    }
  };
  state.worker.onerror = (e) => {
    showError("The engine stopped: " + (e.message || "unknown error"), "Reload the page and try again.");
  };
  state.worker.postMessage({ type: "init" });
}

function updateButtons() {
  $("convert").disabled = !state.ready || !state.bytes || state.busy;
  $("convert").textContent = state.ready ? "Convert" : "Loading the engine…";
}

/* "1-5, 8" -> [1,2,3,4,5,8]; null for all pages; throws on bad input */
function parsePages(text, count) {
  const value = text.trim();
  if (!value) return null;
  const out = new Set();
  for (const part of value.split(/[,\s،]+/).filter(Boolean)) {
    const m = part.match(/^(\d+)(?:[-–](\d+))?$/);
    if (!m) throw new Error(`“${part}” is not a page or a range`);
    const a = +m[1];
    const b = m[2] ? +m[2] : a;
    if (a < 1 || b < a || b > count) throw new Error(`pages go from 1 to ${count}`);
    for (let i = a; i <= b; i++) out.add(i);
  }
  return [...out].sort((x, y) => x - y);
}

async function openFile(file) {
  if (!file) return;
  showError("");
  if (!/\.pdf$/i.test(file.name) && file.type !== "application/pdf") {
    showError("That is not a PDF.", "Choose a file that ends in .pdf.");
    return;
  }
  state.file = file;
  state.bytes = await file.arrayBuffer();
  state.result = null;
  $("result").hidden = true;
  $("drop").hidden = true;
  $("setup").hidden = false;
  $("file-name").textContent = file.name;
  $("file-pages").textContent = "";
  $("password-row").hidden = true;
  $("password").value = "";
  updateButtons();
  if (state.ready) await probe();
  else status("The engine is still loading; the file is ready to convert when it is.");
}

async function probe() {
  const info = await call("open", { bytes: state.bytes.slice(0), password: $("password").value });
  if (info.error) {
    if (info.password) {
      $("password-row").hidden = false;
      $("password").focus();
    }
    showError(info.error, info.hint);
    return false;
  }
  showError("");
  state.pageCount = info.pages;
  $("file-pages").textContent = `· ${info.pages} page${info.pages === 1 ? "" : "s"}`;
  if (!$("pages").dataset.touched) {
    $("pages").value = info.pages > DEFAULT_PAGES ? `1-${DEFAULT_PAGES}` : "";
    $("pages-hint").textContent =
      info.pages > DEFAULT_PAGES
        ? `The first ${DEFAULT_PAGES} pages to start with; empty for all ${info.pages}.`
        : "For example 1-3, 5. Empty for all.";
  }
  status("");
  return true;
}

async function convert() {
  showError("");
  if (!state.pageCount && !(await probe())) return;
  let pages;
  try {
    pages = parsePages($("pages").value, state.pageCount);
  } catch (err) {
    showError("Pages: " + err.message);
    $("pages").focus();
    return;
  }
  state.busy = true;
  updateButtons();
  document.querySelector(".progress").hidden = false;
  $("bar").style.width = "0";
  $("progress-text").textContent = "Starting…";
  status("");
  const started = performance.now();
  try {
    await call("open", { bytes: state.bytes.slice(0), password: $("password").value });
    const result = await call("convert", {
      pages,
      password: $("password").value,
      language: $("language").value,
      tables: $("tables").checked,
      orthography: $("orthography").checked,
    });
    if (result.error) {
      if (result.password) $("password-row").hidden = false;
      showError(result.error, result.hint);
      return;
    }
    state.result = result;
    if ($("swap").checked) await applySwap();
    const secs = ((performance.now() - started) / 1000).toFixed(1);
    status(`${result.pages.length} page${result.pages.length === 1 ? "" : "s"} in ${secs} s.`);
    render();
  } catch (err) {
    showError("Conversion failed: " + err.message, "Report it with the output of kurdpdf inspect --json (not the PDF).");
  } finally {
    state.busy = false;
    document.querySelector(".progress").hidden = true;
    updateButtons();
  }
}

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

function render() {
  const r = state.result;
  $("result").hidden = false;
  const fonts = $("fonts");
  fonts.replaceChildren();
  const chips = el("div", "fonts");
  for (const f of r.fonts) {
    const chip = el("span", "chip", f.name + " ");
    chip.append(el("b", "", f.class));
    chips.append(chip);
  }
  if (r.fonts.length) fonts.append(el("div", "", "Fonts and their classes:"), chips);
  const list = $("warnings");
  list.replaceChildren();
  const notes = [...r.warnings];
  for (const p of r.pages) for (const w of p.warnings) notes.push({ ...w, page: p.number });
  for (const w of notes) list.append(el("li", "", (w.page ? `Page ${w.page}: ` : "") + w.message));
  $("notes-summary").textContent =
    `${r.fonts.length} font${r.fonts.length === 1 ? "" : "s"}` + (notes.length ? `, ${notes.length} note${notes.length === 1 ? "" : "s"}` : "");
  renderPages();
}

function renderPages() {
  const out = $("pages-out");
  out.replaceChildren();
  for (const p of state.result.pages) {
    const box = el("article", "page");
    const head = el("h2", "", `Page ${p.number}`);
    const scanned = p.method === "no-text" || p.warnings.some((w) => w.code.startsWith("ocr"));
    head.append(el("span", "tag" + (scanned ? " warn" : ""), METHOD[p.method] || p.method));
    if (p.coverage !== null && p.coverage < 0.999) head.append(el("span", "muted", `${Math.round(p.coverage * 100)}% of glyphs read`));
    box.append(head);
    const text = state.layer === "best" ? p.text : p.resolved;
    if (text.trim()) {
      const pre = el("div", "text", text);
      pre.dir = "auto";
      box.append(pre);
    } else {
      box.append(el("p", "empty", scanned ? "A scanned page: it needs OCR, which the installed KurdPDF does." : "No text on this page."));
    }
    out.append(box);
  }
}

async function applySwap() {
  const layers = await call("texts", { swap: $("swap").checked });
  layers.forEach((l, i) => Object.assign(state.result.pages[i], l));
}

function allText() {
  return state.result.pages.map((p) => (state.layer === "best" ? p.text : p.resolved)).join("\n\n");
}

async function save() {
  const format = $("format").value;
  $("save").disabled = true;
  try {
    const { bytes } = await call("save", {
      format,
      layer: state.layer === "best" ? "best" : "resolved",
      furniture: true,
      separators: false,
      swap: $("swap").checked,
    });
    const blob = new Blob([bytes], { type: MIME[format] });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = state.file.name.replace(/\.pdf$/i, "") + "." + format;
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 10000);
  } catch (err) {
    showError("Could not save: " + err.message);
  } finally {
    $("save").disabled = false;
  }
}

function setup() {
  const drop = $("drop");
  drop.addEventListener("click", () => $("file").click());
  drop.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      $("file").click();
    }
  });
  for (const t of ["dragenter", "dragover"])
    document.addEventListener(t, (e) => {
      e.preventDefault();
      drop.classList.add("over");
    });
  for (const t of ["dragleave", "drop"]) document.addEventListener(t, () => drop.classList.remove("over"));
  document.addEventListener("drop", (e) => {
    e.preventDefault();
    openFile(e.dataTransfer.files[0]);
  });
  $("file").addEventListener("change", (e) => openFile(e.target.files[0]));
  $("other").addEventListener("click", () => {
    $("file").value = "";
    $("file").click();
  });
  $("pages").addEventListener("input", () => ($("pages").dataset.touched = "1"));
  $("password").addEventListener("keydown", (e) => e.key === "Enter" && convert());
  $("convert").addEventListener("click", convert);
  $("save").addEventListener("click", save);
  $("copy").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(allText());
      status("Text copied.");
    } catch {
      showError("The browser did not allow copying.", "Select the text and copy it instead.");
    }
  });
  for (const b of document.querySelectorAll(".seg button"))
    b.addEventListener("click", () => {
      state.layer = b.dataset.layer;
      for (const o of document.querySelectorAll(".seg button")) o.setAttribute("aria-checked", String(o === b));
      renderPages();
    });
  $("swap").addEventListener("change", async () => {
    if (!state.result) return;
    try {
      await applySwap();
      renderPages();
    } catch (err) {
      showError("Could not turn the brackets round: " + err.message);
    }
  });
  $("wordlist").addEventListener("change", async (e) => {
    const f = e.target.files[0];
    if (!state.ready) {
      $("wordlist-hint").textContent = "Wait for the engine to load, then choose the file again.";
      e.target.value = "";
      return;
    }
    $("wordlist-hint").textContent = f ? "Reading the word list…" : "";
    try {
      const r = await call("wordlist", f ? { bytes: await f.arrayBuffer(), name: f.name } : {});
      if (r.error) {
        $("wordlist-hint").textContent = r.error;
        e.target.value = "";
      } else if (f) $("wordlist-hint").textContent = `${r.words.toLocaleString("en")} words loaded.`;
    } catch (err) {
      $("wordlist-hint").textContent = "Could not read it: " + err.message;
      e.target.value = "";
    }
  });
  startWorker();
  updateButtons();
  status("Loading the engine…");
}

setup();
