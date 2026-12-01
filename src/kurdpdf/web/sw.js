// KurdPDF web: service worker (installable app). The page is fetched from the network first and
// its last copy shown when the local server is not running; PDFs, pages and results never go into
// the cache, and requests other than GET are never cached or replayed.
"use strict";
const CACHE = "kurdpdf-web-__VERSION__";
const ICONS = ["/icon.svg", "/icon-192.png", "/icon-512.png", "/favicon.ico"];

self.addEventListener("install", (ev) => {
  ev.waitUntil(caches.open(CACHE).then((c) => c.addAll(ICONS)).catch(() => {}).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (ev) => {
  ev.waitUntil((async () => {
    for (const key of await caches.keys()) if (key !== CACHE) await caches.delete(key);
    await self.clients.claim();
  })());
});

function offline() {
  const html = `<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>KurdPDF is not running</title>
<style>body{margin:0;display:grid;place-items:center;min-height:100vh;font:15px/1.5 system-ui,sans-serif;
background:#f8f8f8;color:#1e1e1e;padding:24px;box-sizing:border-box;text-align:center}
img{width:96px;height:96px}a{color:#1d4a2e;font-weight:600}
@media (prefers-color-scheme: dark){body{background:#101712;color:#e7ece8}a{color:#8fd1a6}}</style></head>
<body><div><img src="/icon.svg" alt=""><h1 style="font-size:19px">KurdPDF is not running</h1>
<p>Start it on this computer with <code>kurdpdf web --keep-token</code>, then try again.</p>
<p><a href="">Try again</a></p></div></body></html>`;
  return new Response(html, { status: 503, headers: { "Content-Type": "text/html; charset=utf-8" } });
}

self.addEventListener("fetch", (ev) => {
  const req = ev.request;
  const url = new URL(req.url);
  if (req.method !== "GET" || url.origin !== self.location.origin) return;
  if (req.mode === "navigate" && url.pathname === "/") {
    ev.respondWith(fetch(req).catch(() => offline()));
    return;
  }
  if (ICONS.includes(url.pathname)) {
    ev.respondWith(caches.match(url.pathname).then((hit) => hit || fetch(req)));
  }
});
