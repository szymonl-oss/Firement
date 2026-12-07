/** Tryb offline w wozie (etap Y2): „Pobierz okolicę do pracy offline” — komenda powiatowa PSP (powiat) wokół punktu.
 *  Zapis do Cache Storage (`pozoga-offline-v1`); service worker (public/sw.js) oddaje te kopie, gdy nie ma sieci.
 *  Zakres: obiekty PSP województwa z obrysami, komórki Delty i obszary w obwiedni powiatu, dojazd z modelu (delta/reach),
 *  lista SOR, graf dróg województwa i historia KSRG (paczka ref-pl), kafle wód z11 i podkład OpenFreeMap
 *  (z10–14 w obwiedni, z15–16 w 3 km od punktu). Bez sieci nie działają: wiatr z Open-Meteo, działka z ULDK, ortofoto,
 *  podkład CARTO — karta mówi o tym wprost. */
import { cellToParent, latLngToCell, polygonToCells } from "h3-js";
import { get, staticPath, STATIC } from "../api";

export const OFFLINE_CACHE = "pozoga-offline-v1";
const KEY = "pozoga.offline.areas";
export const LIMIT_MB = 150;                  // założenie: rozsądny rozmiar na tablet / telefon w wozie
const OFM = "https://tiles.openfreemap.org/";
const FONTS = ["Noto Sans Regular", "Noto Sans Italic", "Noto Sans Bold"];
const RANGES = ["0-255", "256-511", "8192-8447"];      // łaciński, łaciński rozszerzony (ą, ę, ł…), interpunkcja
const CATS = ["ludzie", "materialy", "pozar", "dziedzictwo", "krytyczna", "dostep"];
const TILE_KB: Record<number, number> = { 10: 60, 11: 50, 12: 45, 13: 35, 14: 25, 15: 15, 16: 10 };   // szacunek rozmiaru kafla

export type OfflineArea = { id: string; name: string; bbox: [number, number, number, number]; lat: number; lon: number; woj: string;
  date: string; files: number; bytes: number; failed: number; maxz: number };
export type OfflinePlan = { id: string; name: string; bbox: [number, number, number, number]; lat: number; lon: number; woj: string;
  urls: string[]; tiles: string[]; estBytes: number; maxz: number };

export const listAreas = (): OfflineArea[] => { try { return JSON.parse(localStorage.getItem(KEY) || "[]"); } catch { return []; } };
const saveAreas = (a: OfflineArea[]) => { try { localStorage.setItem(KEY, JSON.stringify(a)); } catch { /* pełna pamięć */ } };
export const offlineSupported = () => typeof caches !== "undefined" && "serviceWorker" in navigator;

const api = (u: string) => (STATIC ? staticPath(u) : u);
const tileXY = (lon: number, lat: number, z: number) => {
  const n = 2 ** z, r = (lat * Math.PI) / 180;
  return [Math.floor(((lon + 180) / 360) * n), Math.floor(((1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2) * n)];
};
function tilesIn(b: number[], z: number): [number, number][] {
  const [x0, y1] = tileXY(b[0], b[1], z), [x1, y0] = tileXY(b[2], b[3], z), out: [number, number][] = [];
  for (let x = x0; x <= x1; x++) for (let y = y0; y <= y1; y++) out.push([x, y]);
  return out;
}
const grow = (b: number[], km: number): [number, number, number, number] => {
  const dy = km / 111, dx = km / (111 * Math.cos((((b[1] + b[3]) / 2) * Math.PI) / 180));
  return [b[0] - dx, b[1] - dy, b[2] + dx, b[3] + dy];
};
const inter = (a: number[], b: number[]) => a[0] <= b[2] && a[2] >= b[0] && a[1] <= b[3] && a[3] >= b[1];

/** Co trzeba pobrać dla powiatu (KP PSP) wokół punktu i ile to mniej więcej waży. */
export async function planArea(lat: number, lon: number): Promise<OfflinePlan> {
  const h6 = latLngToCell(lat, lon, 6);
  const at: any[] = await get(`/api/area/at/${h6}`);
  const kp = at.find((a) => a.level === "kppsp"), wj = at.find((a) => a.level === "woj");
  if (!kp || !wj) throw new Error("nie ustalono komendy powiatowej dla tego miejsca");
  const woj = String(wj.id).split(":")[1];
  const ad = await get(`/api/area/${kp.id}`);
  const bbox = (ad?.area?.bbox || grow([lon, lat, lon, lat], 20)) as [number, number, number, number];
  const urls = new Set<string>();
  const add = (u: string) => urls.add(u);
  // obiekty PSP województwa (wiersze i obrysy — karta liczy „obiekt w miejscu” i sąsiedztwo)
  add(api("/api/objects/pl/meta"));
  for (const c of CATS) {
    add(api(`/api/objects/pl/woj/${woj}?cat=${c}`));
    for (const t of ["big", "small"]) add(api(`/api/objects/pl/shapes/${woj}?cat=${c}&tier=${t}`));
  }
  // komórki Delty, obszary i dojazd z modelu w obwiedni powiatu (+3 km)
  const b = grow(bbox, 3);
  const ring = [[b[1], b[0]], [b[1], b[2]], [b[3], b[2]], [b[3], b[0]], [b[1], b[0]]];
  const cells = polygonToCells(ring, 6);
  cells.push(h6);
  const meta = await get("/api/delta/meta").catch(() => null);
  add(api("/api/delta/meta"));
  (meta?.days || [0, 1, 2]).forEach((_: any, k: number) => add(api(`/api/delta/hazards?k=${k}`)));
  add(api("/api/delta/sor"));
  add(api("/api/osint/airq"));          // ostatni odczyt GIOŚ (w karcie z godziną danych)
  // demo: komórki są w plikach zbiorczych po rodzicu H3 r3 (api.ts staticGet), serwer: zapytanie na komórkę
  const r3 = [...new Set(cells.map((c) => cellToParent(c, 3)))];
  if (STATIC) for (const p of r3) { add(`/data/area/at/${p}.json`); add(`/data/delta/cell/${p}.json`); }
  else for (const c of new Set(cells)) { add(`/api/area/at/${c}`); add(`/api/delta/cell/${c}`); }
  for (const p of r3) add(api(`/api/delta/reach/${p}`));
  add(api(`/api/area/${kp.id}`));
  // graf dróg i historia KSRG (paczka ref-pl), obszar ćwiczeń, jeśli zachodzi na powiat
  add("/data/ref/trasy/index.json"); add(`/data/ref/trasy/${woj}.bin.gz`); add(`/data/ref/ksrg/${woj}.json`);
  add("/data/routing/index.json");
  const rIdx = await fetch("/data/routing/index.json").then((r) => (r.ok ? r.json() : [])).catch(() => []);
  for (const r of Array.isArray(rIdx) ? rIdx : []) if (r?.bbox && inter(r.bbox, bbox)) add(`/data/routing/${r.file}`);
  // wody BDOT10k z11 (karta szuka najbliższej rzeki do ok. 10 km)
  for (const [x, y] of tilesIn(grow(bbox, 10), 11)) add(`/data/hydro/11/${x}/${y}.pbf`);
  // podkład OpenFreeMap (styl „Szczegółowa”): styl, tilejson, sprite, czcionki, kafle
  const tj = await fetch(OFM + "planet").then((r) => r.json()).catch(() => null);
  const tpl: string | null = tj?.tiles?.[0] || null;
  const tiles: string[] = [];
  let est = 0, maxz = 14;
  if (tpl) {
    for (const s of ["styles/liberty", "styles/dark", "planet"]) tiles.push(OFM + s);
    const st = await fetch(OFM + "styles/liberty").then((r) => r.json()).catch(() => null);
    const sprite: string | null = typeof st?.sprite === "string" ? st.sprite : null;
    if (sprite) for (const sfx of ["", "@2x"]) for (const ext of ["json", "png"]) tiles.push(`${sprite}${sfx}.${ext}`);
    for (const f of FONTS) for (const r of RANGES) tiles.push(`${OFM}fonts/${encodeURIComponent(f)}/${r}.pbf`);
    const pick = (bb: number[], z0: number, z1: number) => {
      for (let z = z0; z <= z1; z++) for (const [x, y] of tilesIn(bb, z)) { tiles.push(tpl.replace("{z}", `${z}`).replace("{x}", `${x}`).replace("{y}", `${y}`)); est += TILE_KB[z] * 1024; }
    };
    pick(bbox, 10, 13);
    const base = est, z14 = tilesIn(bbox, 14).length * TILE_KB[14] * 1024;
    if (base + z14 < LIMIT_MB * 0.8 * 1e6) pick(bbox, 14, 14); else maxz = 13;
    pick(grow([lon, lat, lon, lat], 3), 15, 16);
  }
  est += 6e6 + urls.size * 20e3;     // obiekty województwa (~5 MB), graf (osobno niżej), pliki JSON
  const ix = await fetch("/data/ref/trasy/index.json").then((r) => (r.ok ? r.json() : null)).catch(() => null);
  est += ix?.woj?.find((w: any) => w.woj === woj)?.bytes || 12e6;
  return { id: kp.id, name: kp.short || kp.id, bbox, lat, lon, woj, urls: [...urls], tiles, estBytes: est, maxz };
}

/** Pobranie i zapis do pamięci podręcznej (6 naraz). 404 też zapisujemy — bez sieci zachowanie jest takie samo jak z siecią. */
export async function downloadArea(p: OfflinePlan, onProgress: (done: number, all: number, bytes: number) => void,
  signal?: AbortSignal): Promise<OfflineArea> {
  const cache = await caches.open(OFFLINE_CACHE);
  (navigator as any).storage?.persist?.().catch(() => {});
  const all = [...p.urls, ...p.tiles];
  let i = 0, done = 0, bytes = 0, failed = 0;
  const one = async (u: string) => {
    try {
      const r = await fetch(u, { mode: u.startsWith("/") ? "same-origin" : "cors", signal });
      if (r.ok || r.status === 404) {
        const blob = await r.blob();
        bytes += blob.size;
        await cache.put(u, new Response(blob, { status: r.status, statusText: r.statusText, headers: r.headers }));
      } else failed++;
    } catch (e) { if (signal?.aborted) throw e; failed++; }
    onProgress(++done, all.length, bytes);
  };
  await Promise.all(Array.from({ length: 6 }, async () => { while (i < all.length) { if (signal?.aborted) throw new Error("przerwano"); await one(all[i++]); } }));
  const a: OfflineArea = { id: p.id, name: p.name, bbox: p.bbox, lat: p.lat, lon: p.lon, woj: p.woj, date: new Date().toISOString(),
    files: all.length - failed, bytes, failed, maxz: p.maxz };
  saveAreas([a, ...listAreas().filter((x) => x.id !== a.id)]);
  return a;
}

/** Usunięcie okolicy: wpisy tylko tej okolicy (pliki wspólne, np. styl podkładu, zostają, jeśli są inne okolice). */
export async function removeArea(id: string): Promise<void> {
  const rest = listAreas().filter((x) => x.id !== id);
  saveAreas(rest);
  if (!rest.length) await caches.delete(OFFLINE_CACHE);
}

/** Pobrana okolica, w której leży punkt (do etykiety „offline, dane z …”). */
export const areaFor = (lat: number, lon: number) =>
  listAreas().find((a) => lon >= a.bbox[0] && lon <= a.bbox[2] && lat >= a.bbox[1] && lat <= a.bbox[3]) || null;
