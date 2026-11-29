// KurdPDF glyph review: service worker (installable app, works with the laptop asleep or offline).
// Pages and the queue are fetched from the network first; when the server cannot be reached the
// last copy is shown, and decisions (POST) are never cached or replayed.
"use strict";
const CACHE = "kurdpdf-review-__VERSION__";
const KEEP = ["/api/summary", "/api/items", "/api/fonts", "/icon.svg", "/icon-192.png"];
const MAX_ITEMS = 120; // glyph details and crops kept for offline viewing

self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", (ev) => {
  ev.waitUntil((async () => {
    for (const key of await caches.keys()) if (key !== CACHE) await caches.delete(key);
    await self.clients.claim();
  })());
});

function offline() {
  const html = `<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Glyph review offline</title>
<style>body{margin:0;display:grid;place-items:center;min-height:100vh;font:15px/1.5 system-ui,sans-serif;
background:#f6f7f9;color:#1d232b;padding:24px;box-sizing:border-box;text-align:center}
@media (prefers-color-scheme: dark){body{background:#14181d;color:#e6e9ed}}</style></head>
<body><div><h1 style="font-size:18px">The review server cannot be reached</h1>
<p>Check the VPN, then start it on the laptop: <code>kurdpdf-review start</code>.</p>
<p><a href="" style="color:#2459c9">Try again</a></p></div></body></html>`;
  return new Response(html, { status: 503, headers: { "Content-Type": "text/html; charset=utf-8" } });
}

async function trim(cache) {
  const keys = (await cache.keys()).filter((r) => {
    const p = new URL(r.url).pathname;
    return p.startsWith("/api/items/") || p.startsWith("/api/crops/");
  });
  for (const r of keys.slice(0, Math.max(0, keys.length - MAX_ITEMS))) await cache.delete(r);
}

async function networkFirst(request, key) {
  const cache = await caches.open(CACHE);
  try {
    const res = await fetch(request);
    if (res.ok) {
      await cache.put(key, res.clone());
      trim(cache);
    }
    return res;
  } catch (err) {
    const hit = await cache.match(key);
    if (hit) {
      const headers = new Headers(hit.headers);
      headers.set("X-KurdPDF-Offline", "1");
      return new Response(await hit.blob(), { status: hit.status, headers });
    }
    if (request.mode === "navigate") return offline();
    return new Response(JSON.stringify({ error: "offline: the review server cannot be reached" }), {
      status: 503, headers: { "Content-Type": "application/json; charset=utf-8" },
    });
  }
}

self.addEventListener("fetch", (ev) => {
  const req = ev.request;
  const url = new URL(req.url);
  if (req.method !== "GET" || url.origin !== self.location.origin) return;
  if (req.mode === "navigate" && url.pathname === "/") { ev.respondWith(networkFirst(req, "/")); return; }
  const p = url.pathname;
  if (KEEP.includes(p) || p.startsWith("/api/items/") || p.startsWith("/api/crops/") || p.startsWith("/api/fonts/")) {
    ev.respondWith(networkFirst(req, url.pathname + url.search));
  }
});
