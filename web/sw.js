// Guarda la app para que abra sin conexión. Los resultados se piden siempre a internet.
const CAJA = "convocatorias-2";
const FICHEROS = ["./", "index.html", "app.webmanifest", "icono-180.png?2", "icono-192.png?2"];
self.addEventListener("install", e => e.waitUntil(caches.open(CAJA).then(c => c.addAll(FICHEROS)).then(() => self.skipWaiting())));
self.addEventListener("activate", e => e.waitUntil(caches.keys().then(k => Promise.all(k.filter(x => x !== CAJA).map(x => caches.delete(x)))).then(() => self.clients.claim())));
self.addEventListener("fetch", e => {
  const u = new URL(e.request.url);
  if (e.request.method !== "GET" || u.origin !== location.origin || u.pathname.endsWith("resultados.json")) return;
  e.respondWith(fetch(e.request).then(r => {
    if (r.ok) { const copia = r.clone(); caches.open(CAJA).then(c => c.put(e.request, copia)); }
    return r;
  }).catch(() => caches.match(e.request, { ignoreSearch: true })));
});
