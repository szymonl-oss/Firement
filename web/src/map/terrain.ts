/** Teren bez serwera: wysokość i nachylenie z kafli DEM (Mapterhorn, kodowanie terrarium; w Polsce NMT 1 m GUGiK),
 *  profil wzdłuż linii, przeliczenie WGS84 → PUWG 1992 (EPSG:2180), długość i powierzchnia na kuli.
 *  Funkcje czyste (bez DOM) są eksportowane do testów; pobieranie kafli — `elevationAt`, `profile`. */

export const DEM_URL = "https://tiles.mapterhorn.com/{z}/{x}/{y}.webp";
export const DEM_MAXZOOM = 16;             // kafle 512 px — ~1 m/piksel w Polsce przy z16

const R = 6371008.8;                   // średni promień Ziemi [m]
const rad = (d: number) => (d * Math.PI) / 180;

// ------------------------------------------------------------------ czyste
/** Wysokość z piksela terrarium: R·256 + G + B/256 − 32768 [m]. */
export const terrarium = (r: number, g: number, b: number) => r * 256 + g + b / 256 - 32768;

/** Kafel i piksel w siatce Web Mercator (rozmiar kafla `size`). */
export function tilePixel(lon: number, lat: number, z: number, size = 512) {
  const n = 2 ** z;
  const x = ((lon + 180) / 360) * n;
  const y = ((1 - Math.asinh(Math.tan(rad(lat))) / Math.PI) / 2) * n;
  const tx = Math.floor(x), ty = Math.floor(y);
  return { tx, ty, px: (x - tx) * size, py: (y - ty) * size };
}

/** Rozmiar piksela kafla na ziemi [m]. */
export const pixelMeters = (lat: number, z: number, size = 512) => (2 * Math.PI * 6378137 * Math.cos(rad(lat))) / (2 ** z * size);

/** Nachylenie z okna 3×3 (Horn) — e[0..8] wierszami, `d` = rozmiar piksela [m]. Zwraca stopnie. */
export function slopeDeg(e: number[], d: number): number {
  const [a, b, c, dd, , f, g, h, i] = e;
  const dzdx = ((c + 2 * f + i) - (a + 2 * dd + g)) / (8 * d);
  const dzdy = ((g + 2 * h + i) - (a + 2 * b + c)) / (8 * d);
  return (Math.atan(Math.hypot(dzdx, dzdy)) * 180) / Math.PI;
}

/** Odległość po kuli [m]. */
export function haversine(a: [number, number], b: [number, number]): number {
  const dLat = rad(b[1] - a[1]), dLon = rad(b[0] - a[0]);
  const s = Math.sin(dLat / 2) ** 2 + Math.cos(rad(a[1])) * Math.cos(rad(b[1])) * Math.sin(dLon / 2) ** 2;
  return 2 * R * Math.asin(Math.min(1, Math.sqrt(s)));
}
export const lineLength = (pts: [number, number][]) => pts.slice(1).reduce((s, p, i) => s + haversine(pts[i], p), 0);

/** Powierzchnia pierścienia na kuli [m²] (wzór sferyczny jak w Turf / OpenLayers). */
export function ringArea(ring: [number, number][]): number {
  const pts = ring[0][0] === ring[ring.length - 1][0] && ring[0][1] === ring[ring.length - 1][1] ? ring.slice(0, -1) : ring;
  let s = 0;
  for (let i = 0; i < pts.length; i++) {
    const [l1, p1] = pts[i], [l2, p2] = pts[(i + 1) % pts.length];
    s += rad(l2 - l1) * (2 + Math.sin(rad(p1)) + Math.sin(rad(p2)));
  }
  return Math.abs((s * R * R) / 2);
}

/** Punkty co równą odległość wzdłuż łamanej (n ≥ 2) — z odległością od początku. */
export function samplesAlong(pts: [number, number][], n: number): { p: [number, number]; d: number }[] {
  const seg = pts.slice(1).map((p, i) => haversine(pts[i], p));
  const total = seg.reduce((a, b) => a + b, 0);
  const out: { p: [number, number]; d: number }[] = [];
  let k = 0, acc = 0;
  for (let j = 0; j < n; j++) {
    const d = (total * j) / (n - 1);
    while (k < seg.length - 1 && acc + seg[k] < d) { acc += seg[k]; k++; }
    const t = seg[k] ? Math.min(1, (d - acc) / seg[k]) : 0;
    const a = pts[k], b = pts[k + 1] ?? pts[k];
    out.push({ p: [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t], d });
  }
  return out;
}

/** WGS84 → PUWG 1992 (EPSG:2180): odwzorowanie Gaussa–Krügera na GRS80, południk 19°E, k0 = 0,9993,
 *  przesunięcia x −5 300 000 m, y +500 000 m. Zwraca [x (północ), y (wschód)] jak w geodezji polskiej. */
export function toPuwg92(lon: number, lat: number): [number, number] {
  const a = 6378137, f = 1 / 298.257222101, k0 = 0.9993, lon0 = rad(19);
  const e2 = f * (2 - f), ep2 = e2 / (1 - e2);
  const phi = rad(lat), lam = rad(lon);
  const N = a / Math.sqrt(1 - e2 * Math.sin(phi) ** 2);
  const T = Math.tan(phi) ** 2, C = ep2 * Math.cos(phi) ** 2, A = (lam - lon0) * Math.cos(phi);
  const e4 = e2 * e2, e6 = e4 * e2;
  const M = a * ((1 - e2 / 4 - (3 * e4) / 64 - (5 * e6) / 256) * phi - ((3 * e2) / 8 + (3 * e4) / 32 + (45 * e6) / 1024) * Math.sin(2 * phi)
    + ((15 * e4) / 256 + (45 * e6) / 1024) * Math.sin(4 * phi) - ((35 * e6) / 3072) * Math.sin(6 * phi));
  const E = k0 * N * (A + ((1 - T + C) * A ** 3) / 6 + ((5 - 18 * T + T * T + 72 * C - 58 * ep2) * A ** 5) / 120);
  const Nn = k0 * (M + N * Math.tan(phi) * (A * A / 2 + ((5 - T + 9 * C + 4 * C * C) * A ** 4) / 24
    + ((61 - 58 * T + T * T + 600 * C - 330 * ep2) * A ** 6) / 720));
  return [Nn - 5300000, E + 500000];
}

export function dms(v: number, pos: string, neg: string): string {
  const s = v < 0 ? neg : pos, a = Math.abs(v);
  const d = Math.floor(a), m = Math.floor((a - d) * 60), sec = ((a - d) * 60 - m) * 60;
  return `${d}°${String(m).padStart(2, "0")}′${sec.toFixed(1).padStart(4, "0")}″${s}`;
}

/** Zgrubny obszar NMT 1 m (Polska) — do opisu dokładności; poza nim GLO-30. */
export const inPoland = (lon: number, lat: number) => lon >= 14.0 && lon <= 24.2 && lat >= 49.0 && lat <= 54.9;

// ------------------------------------------------------------------ kafle (przeglądarka)
type Tile = { data: Uint8ClampedArray; size: number } | null;
const tiles = new Map<string, Promise<Tile>>();

async function tile(z: number, x: number, y: number): Promise<Tile> {
  const k = `${z}/${x}/${y}`;
  if (!tiles.has(k)) {
    tiles.set(k, (async () => {
      const r = await fetch(DEM_URL.replace("{z}", String(z)).replace("{x}", String(x)).replace("{y}", String(y)));
      if (r.status === 404) return null;
      if (!r.ok) throw new Error(`DEM ${r.status}`);
      const bmp = await createImageBitmap(await r.blob());
      const c = new OffscreenCanvas(bmp.width, bmp.height);
      const ctx = c.getContext("2d", { willReadFrequently: true })!;
      ctx.drawImage(bmp, 0, 0);
      return { data: ctx.getImageData(0, 0, bmp.width, bmp.height).data, size: bmp.width };
    })().catch((e) => { tiles.delete(k); throw e; }));
    if (tiles.size > 300) tiles.delete(tiles.keys().next().value!);
  }
  return tiles.get(k)!;
}

/** Wysokość w punkcie (dwuliniowo) i nachylenie; kafel z najwyższego dostępnego przybliżenia ≤ `zmax`. */
export async function elevationAt(lon: number, lat: number, zmax = DEM_MAXZOOM): Promise<{ elev: number; slope: number | null; z: number; res: number } | null> {
  for (let z = zmax; z >= 8; z--) {
    const { tx, ty, px, py } = tilePixel(lon, lat, z);
    const t = await tile(z, tx, ty);
    if (!t) continue;
    const s = t.size, ix = Math.min(s - 2, Math.max(1, Math.floor(px))), iy = Math.min(s - 2, Math.max(1, Math.floor(py)));
    const at = (x: number, y: number) => { const o = (y * s + x) * 4; return terrarium(t.data[o], t.data[o + 1], t.data[o + 2]); };
    const fx = px - ix, fy = py - iy;
    const elev = at(ix, iy) * (1 - fx) * (1 - fy) + at(ix + 1, iy) * fx * (1 - fy) + at(ix, iy + 1) * (1 - fx) * fy + at(ix + 1, iy + 1) * fx * fy;
    const win = [-1, 0, 1].flatMap((dy) => [-1, 0, 1].map((dx) => at(ix + dx, iy + dy)));
    const res = pixelMeters(lat, z, s);
    return { elev, slope: slopeDeg(win, res), z, res };
  }
  return null;
}

/** Profil wysokości wzdłuż łamanej: ~n próbek; przybliżenie kafli dobrane do długości (mało pobrań na długich trasach). */
export async function profile(pts: [number, number][], n = 160): Promise<{ d: number; e: number | null; p: [number, number] }[]> {
  const L = lineLength(pts);
  const z = L < 3000 ? 16 : L < 10000 ? 15 : L < 40000 ? 14 : 13;
  const s = samplesAlong(pts, n);
  const out = [];
  for (const x of s) {
    const r = await elevationAt(x.p[0], x.p[1], z).catch(() => null);
    out.push({ d: x.d, e: r ? r.elev : null, p: x.p });
  }
  return out;
}
