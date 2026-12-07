/* Pożoga — service worker (tryb offline w wozie, etap Y2). Bez bibliotek, Cache Storage:
 *  • pozoga-shell-<wersja>: skorupa aplikacji z precache.json (lista plików builda; bez modelu mowy i wasm),
 *  • pozoga-offline-v1: okolica pobrana ręcznie („Pobierz okolicę do pracy offline” w karcie wyjazdowej).
 * Zasady: nawigacja i dane — najpierw sieć (świeże dane), bez sieci albo po 6 s — kopia z pamięci;
 * pliki builda (/assets, nazwy z hashem) — najpierw pamięć; podkład OpenFreeMap — najpierw sieć, potem pamięć.
 * Inne serwisy (Open-Meteo, ULDK, GUGiK, CARTO) — bez zmian: karta pokazuje jawnie, czego nie ma bez sieci. */
const SHELL = "pozoga-shell-";
const NET_TIMEOUT = 6000;

self.addEventListener("install", (e) => {
  e.waitUntil((async () => {
    const r = await fetch("/precache.json", { cache: "no-store" });
    const m = await r.json();
    const c = await caches.open(SHELL + m.v);
    // pojedynczo: brak jednego pliku nie blokuje instalacji (najwyżej ten plik nie zadziała offline)
    await Promise.all(m.files.map((f) => fetch(f, { cache: "no-store" }).then((x) => (x.ok ? c.put(f, x) : null)).catch(() => null)));
    await self.skipWaiting();
  })());
});

self.addEventListener("activate", (e) => {
  e.waitUntil((async () => {
    const shells = (await caches.keys()).filter((k) => k.startsWith(SHELL)).sort((a, b) => +b.slice(SHELL.length) - +a.slice(SHELL.length));
    await Promise.all(shells.slice(1).map((k) => caches.delete(k)));
    await self.clients.claim();
  })());
});

const fromCache = (req) => caches.match(req).then((r) => r || caches.match(req, { ignoreVary: true }));

/** Najpierw sieć; gdy sieć nie odpowie w NET_TIMEOUT, a kopia jest — kopia; gdy sieć zawiedzie — kopia albo błąd. */
function networkFirst(req, fallbackUrl) {
  return new Promise((resolve) => {
    let done = false;
    const finish = (r) => { if (!done && r) { done = true; resolve(r); } };
    const cached = () => fromCache(req).then((r) => r || (fallbackUrl ? caches.match(fallbackUrl) : undefined));
    const t = setTimeout(() => cached().then(finish), NET_TIMEOUT);
    fetch(req).then((r) => { clearTimeout(t); finish(r); })
      .catch(() => { clearTimeout(t); cached().then((r) => { if (r) finish(r); else if (!done) { done = true; resolve(Response.error()); } }); });
  });
}

self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET") return;
  const u = new URL(req.url);
  if (u.origin === self.location.origin) {
    if (req.mode === "navigate") return e.respondWith(networkFirst(req, "/index.html"));
    if (u.pathname.startsWith("/assets/")) return e.respondWith(fromCache(req).then((r) => r || fetch(req)));
    if (u.pathname.startsWith("/data/") || u.pathname.startsWith("/api/") || u.pathname === "/precache.json" ||
        u.pathname.startsWith("/icons/") || u.pathname === "/manifest.webmanifest") return e.respondWith(networkFirst(req));
    return;
  }
  if (u.hostname === "tiles.openfreemap.org") e.respondWith(networkFirst(req));
});
