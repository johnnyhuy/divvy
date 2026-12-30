// Bump when the shell or bundled synthetic report changes.
const cacheName = "divvy-shell-v2";
const assets = [
  "/static/components.css", "/api/demo.csv", "/static/js/analysis.js",
  "/static/js/ai.js", "/static/js/cash.js", "/static/js/dom.js", "/static/js/editor.js", "/static/js/import.js", "/static/js/layers.js", "/static/js/palette.js", "/static/js/performance.js", "/static/js/portfolios.js", "/static/js/quickadd.js", "/static/js/reminders.js", "/static/js/reports.js", "/static/js/reviewqueue.js", "/static/js/settings.js", "/static/js/shortcuts.js", "/static/js/store.js", "/static/js/tasks.js", "/static/js/ui.js", "/static/js/workspace.js",
  "/", "/index.html", "/static/styles.css", "/static/app.js",
  "/manifest.webmanifest", "/icon-192.png", "/icon-512.png", "/api/demo",
];

self.addEventListener("install", event => {
  event.waitUntil(caches.open(cacheName).then(cache => cache.addAll(assets)));
});

self.addEventListener("activate", event => {
  event.waitUntil((async () => {
    for (const name of await caches.keys()) {
      if (name.startsWith("divvy-shell-") && name !== cacheName) await caches.delete(name);
    }
    await self.clients.claim();
  })());
});

self.addEventListener("fetch", event => {
  const request = event.request;
  const url = new URL(request.url);
  if (request.method !== "GET" || url.origin !== self.location.origin ||
      url.search || !assets.includes(url.pathname)) return;

  event.respondWith(fetch(request).catch(async () => {
    const cache = await caches.open(cacheName);
    return cache.match(request);
  }));
});
