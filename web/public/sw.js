/* Pożoga — service worker (tryb offline w wozie, etap Y2). Bez bibliotek, Cache Storage:
 *  • pozoga-shell-<wersja>: skorupa aplikacji z precache.json (lista plików builda; bez modelu mowy i wasm),
 *  • pozoga-offline-v1: okolica pobrana ręcznie („Pobierz okolicę do pracy offline” w karcie wyjazdowej),
 *  • pozoga-runtime-v1: ostatnio użyte pliki /data/*.json (≤ 3 MB, najwyżej 400) — bez sieci działa też to, co było
 *    otwierane z siecią (pulpit, mapa kraju, ostrzeżenia), z danymi z chwili ostatniego otwarcia.
 * Zasady: nawigacja i dane — najpierw sieć (świeże dane), bez sieci albo po 6 s — kopia z pamięci;
 * pliki builda (/assets, nazwy z hashem) — najpierw pamięć; podkład OpenFreeMap — najpierw sieć, potem pamięć.
 * Inne serwisy (Open-Meteo, ULDK, GUGiK, CARTO) — bez zmian: karta pokazuje jawnie, czego nie ma bez sieci. */
const SHELL = "pozoga-shell-";
const NET_TIMEOUT = 6000;
const RUNTIME = "pozoga-runtime-v1", RUNTIME_MAX = 400, RUNTIME_BYTES = 3e6;

/** Kopia udanej odpowiedzi JSON z /data/ do pamięci ostatnio używanych (najstarsze wpisy wypadają). */
async function remember(req, r) {
  try {
    const len = +(r.headers.get("content-length") || 0);
    if (!r.ok || len > RUNTIME_BYTES || !/json/.test(r.headers.get("content-type") || "")) return;
    const c = await caches.open(RUNTIME);
    await c.put(req, r);
    const keys = await c.keys();
    if (keys.length > RUNTIME_MAX) await Promise.all(keys.slice(0, keys.length - RUNTIME_MAX + 50).map((k) => c.delete(k)));
  } catch { /* pełna pamięć — bez kopii */ }
}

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
function networkFirst(req, fallbackUrl, keep = false) {
  return new Promise((resolve) => {
    let done = false;
    const finish = (r) => { if (!done && r) { done = true; resolve(r); } };
    const cached = () => fromCache(req).then((r) => r || (fallbackUrl ? caches.match(fallbackUrl) : undefined));
    const t = setTimeout(() => cached().then(finish), NET_TIMEOUT);
    fetch(req).then((r) => { clearTimeout(t); if (keep && r.ok) remember(req, r.clone()); finish(r); })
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
    if (u.pathname.startsWith("/data/") && u.pathname.endsWith(".json")) return e.respondWith(networkFirst(req, undefined, true));
    if (u.pathname.startsWith("/data/") || u.pathname.startsWith("/api/") || u.pathname === "/precache.json" ||
        u.pathname.startsWith("/icons/") || u.pathname === "/manifest.webmanifest") return e.respondWith(networkFirst(req));
    return;
  }
  if (u.hostname === "tiles.openfreemap.org") e.respondWith(networkFirst(req));
});
