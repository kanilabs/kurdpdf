/* The playground runs the page of `kurdpdf web` unchanged. This script, loaded before the page's
   own, sends its /api/ calls to KurdPDF in a Web Worker (worker.js) instead of a server. */
(() => {
  "use strict";
  const CDN = "https://cdn.jsdelivr.net/";
  // the page's font presets; the server would serve them from the computer's installed fonts
  const FONTS = {
    sahel: CDN + "gh/rastikerdar/sahel-font@v3.4.0/dist/Sahel.woff2",
    vazirmatn: CDN + "gh/rastikerdar/vazirmatn@v33.003/fonts/webfonts/Vazirmatn-Regular.woff2",
    manrope: CDN + "npm/@fontsource/manrope@5.1.0/files/manrope-latin-400-normal.woff2",
  };
  const preset = (id, name) => ({ id, name, available: id in FONTS });
  const LISTING = {
    rtl: {
      default: "sahel",
      presets: [preset("sahel", "Sahel"), preset("vazirmatn", "Vazirmatn"), preset("estedad", "Estedad")],
      system: [],
    },
    ltr: { default: "manrope", presets: [preset("manrope", "Manrope")], system: [] },
  };
  const STEPS = 4;

  const realFetch = window.fetch.bind(window);
  const worker = new Worker("worker.js");
  const pending = new Map(); // request id -> {resolve, path}
  const jobs = new Map(); // job id -> status, while the worker is busy running it
  let seq = 1;
  let ready = false;
  let failed = "";
  let onReady;
  const engine = new Promise((resolve) => (onReady = resolve));

  // ---- the engine pill
  const pill = document.createElement("div");
  pill.className = "engine";
  pill.setAttribute("role", "status");
  const spin = document.createElement("span");
  spin.className = "engine-spin";
  const label = document.createElement("span");
  pill.append(spin, label);
  const show = (text, cls = "") => {
    label.textContent = text;
    pill.className = "engine " + cls;
    if (!pill.isConnected) document.body.append(pill);
  };
  show("Loading the engine, about 30 MB on the first visit…");

  // ---- OCR needs Tesseract, which a browser does not have
  for (const r of document.querySelectorAll("input[name=cv-ocr]")) {
    r.checked = r.value === "never";
    r.disabled = r.value !== "never";
  }
  const ocr = document.querySelector("input[name=cv-ocr]");
  if (ocr) {
    const note = document.createElement("p");
    note.className = "hint";
    note.textContent =
      "OCR needs the installed KurdPDF (it runs Tesseract). In this playground everything stays in your browser and scanned pages come out empty.";
    ocr.closest("fieldset").append(note);
  }

  worker.onmessage = ({ data }) => {
    if (data.type === "stage") show(`Loading the engine (${data.step}/${STEPS}): ${data.text}…`);
    else if (data.type === "ready") {
      ready = true;
      onReady();
      show(`KurdPDF ${data.version} is ready. Everything runs in this browser.`, "done");
      setTimeout(() => pill.remove(), 4000);
    } else if (data.type === "failed") {
      failed = data.error;
      onReady();
      show("The engine could not start: " + data.error + ". Reload the page or try another browser.", "bad");
    } else if (data.type === "job") {
      if (data.state === "done" || data.state === "failed") jobs.delete(data.id);
      else jobs.set(data.id, { id: data.id, name: "", state: "running", done: data.done, total: data.total });
    } else if (data.type === "reply") {
      const p = pending.get(data.id);
      pending.delete(data.id);
      if (data.status === 202 && /^\/api\/(convert|jobs)$/.test(p.path)) {
        try {
          const id = JSON.parse(new TextDecoder().decode(data.body)).id;
          jobs.set(id, { id, name: "", state: "running", done: 0, total: 0 });
        } catch {
          /* no job id */
        }
      }
      p.resolve(data);
    }
  };
  worker.onerror = (e) => show("The engine stopped: " + (e.message || "unknown error") + ". Reload the page.", "bad");
  worker.postMessage({ type: "init" });

  const json = (status, data) =>
    new Response(JSON.stringify(data), { status, headers: { "Content-Type": "application/json" } });

  async function route(method, url, headers, body) {
    const path = url.pathname;
    if (path === "/api/fonts") return json(200, LISTING);
    if (path === "/api/fonts/preset" && FONTS[url.searchParams.get("name")])
      return realFetch(FONTS[url.searchParams.get("name")]);
    if (path.startsWith("/api/fonts/")) return json(404, { error: "that font is not available here" });
    if (!ready && method === "GET" && path === "/api/sources") return json(200, { sources: [] });
    const job = /^\/api\/jobs\/([0-9a-f]+)$/.exec(path);
    if (job && jobs.has(job[1])) return json(200, jobs.get(job[1]));
    await engine;
    if (failed) return json(503, { error: "the engine could not start: " + failed });
    const reply = await new Promise((resolve) => {
      const id = seq++;
      pending.set(id, { resolve, path });
      worker.postMessage({ id, method, path: path + url.search, headers, body }, body ? [body] : []);
    });
    const head = Object.assign({}, reply.headers);
    delete head["Content-Length"];
    return new Response(reply.status === 204 ? null : reply.body, { status: reply.status, headers: head });
  }

  const apiURL = (target) => {
    const url = new URL(target, location.href);
    return url.origin === location.origin && url.pathname.startsWith("/api/") ? url : null;
  };

  window.fetch = async (input, init = {}) => {
    const url = apiURL(typeof input === "string" ? input : input.url);
    if (!url) return realFetch(input, init);
    const headers = Object.fromEntries(new Headers(init.headers || {}));
    const body = init.body ? await new Response(init.body).arrayBuffer() : null;
    return route((init.method || "GET").toUpperCase(), url, headers, body);
  };

  // the page uploads PDFs with XMLHttpRequest (for its progress bar)
  const RealXHR = window.XMLHttpRequest;
  window.XMLHttpRequest = class extends RealXHR {
    open(method, target, ...rest) {
      this._api = apiURL(target);
      this._method = method.toUpperCase();
      this._headers = {};
      if (!this._api) super.open(method, target, ...rest);
    }
    setRequestHeader(name, value) {
      if (this._api) this._headers[name] = value;
      else super.setRequestHeader(name, value);
    }
    get status() {
      return this._api ? this._status || 0 : super.status;
    }
    get statusText() {
      return this._api ? "" : super.statusText;
    }
    get responseText() {
      return this._api ? this._text || "" : super.responseText;
    }
    send(body) {
      if (!this._api) return super.send(body);
      (async () => {
        try {
          const buf = body ? await new Response(body).arrayBuffer() : null;
          if (buf && this.upload.onprogress)
            this.upload.onprogress({ lengthComputable: true, loaded: buf.byteLength, total: buf.byteLength });
          const res = await route(this._method, this._api, this._headers, buf);
          this._status = res.status;
          this._text = await res.text();
          if (this.onload) this.onload();
        } catch (err) {
          console.error(err);
          if (this.onerror) this.onerror();
        }
      })();
    }
  };
})();
