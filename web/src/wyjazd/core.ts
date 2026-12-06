/** Karta wyjazdowa — czyste funkcje (bez Reacta i sieci): odległość i kierunek, obiekt w obrysie, obiekty niebezpieczne
 *  w promieniu, najbliższa woda z kafla wód (MVT), tekst do radia / SMS. Testowane w e2e/departure-unit.cjs. */

export type Row = {
  key: string; cat: string; kind: string; kindLabel: string; lat: number; lon: number; name: string | null; crit: number | null;
  sources: string[]; confirmed: boolean; katWys: string | null; floors: number | null; pupils: number | null; wood: boolean;
  dating: string | null; isok: number; tPsp: number | null; hydrantM: number | null; hydrants200: number | null; waterM: number | null;
  func: string | null; date: string | null; areaM2?: number | null; pow?: string | null;
  shape?: { z: number; src: string; areaM2: number; polys: [number, number][][] };
};
export type Hit = { r: Row; m: number; brg: number; inside: boolean };

/** Promienie — założenia karty (nie norma): obiekt „w miejscu” bez obrysu, sąsiedztwo, punkt czerpania wody. */
export const HERE_M = 50;
export const HERE_EDGE_M = 15;
export const NEAR_M = 300;
export const WATER_POINT_M = 2000;

/** Rodzaje z katalogu obiektów PSP, które karta pokazuje w sąsiedztwie: zagrożenie (wybuch, toksyczne, pożar)
 *  i ludzie o ograniczonej zdolności samodzielnej ewakuacji albo w dużej liczbie. */
export const DANGER_KINDS = new Set(["seveso_zdr", "seveso_zzr", "baza_paliw", "stacja_paliw", "stacja_lpg", "stacja_cng_lng",
  "zbiornik_gazu", "zbiornik_paliw", "zbiornik_chemiczny", "stacja_gazowa", "biogazownia", "skladowisko_odpadow", "zlomowisko",
  "duzy_magazyn", "silos", "tartak", "farma_pv", "magazyn_energii", "elektrownia", "stacja_wn", "kopalnia"]);
export const PEOPLE_KINDS = new Set(["szpital", "dps", "placowka_opiekuncza", "szkola", "przedszkole", "zaklad_karny", "hotel",
  "budynek_wysokosciowy", "hala_stadion", "centrum_handlowe", "kino_teatr", "klub_nocny", "uczelnia"]);
export const WATER_KINDS = new Set(["zbiornik_ppoz"]);

const R = 6371008.8;
const rad = (d: number) => (d * Math.PI) / 180;
export function distM(lat1: number, lon1: number, lat2: number, lon2: number): number {
  const dp = rad(lat2 - lat1), dl = rad(lon2 - lon1);
  const a = Math.sin(dp / 2) ** 2 + Math.cos(rad(lat1)) * Math.cos(rad(lat2)) * Math.sin(dl / 2) ** 2;
  return 2 * R * Math.asin(Math.min(1, Math.sqrt(a)));
}
/** Azymut z punktu 1 do punktu 2 (0 = północ, zgodnie z ruchem wskazówek). */
export function bearing(lat1: number, lon1: number, lat2: number, lon2: number): number {
  const y = Math.sin(rad(lon2 - lon1)) * Math.cos(rad(lat2));
  const x = Math.cos(rad(lat1)) * Math.sin(rad(lat2)) - Math.sin(rad(lat1)) * Math.cos(rad(lat2)) * Math.cos(rad(lon2 - lon1));
  return ((Math.atan2(y, x) * 180) / Math.PI + 360) % 360;
}
const DIRS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
const DIRS_PL = ["północ", "północny wschód", "wschód", "południowy wschód", "południe", "południowy zachód", "zachód", "północny zachód"];
export const dir8 = (deg: number) => DIRS[Math.round((((deg % 360) + 360) % 360) / 45) % 8];
export const dir8pl = (deg: number) => DIRS_PL[Math.round((((deg % 360) + 360) % 360) / 45) % 8];
/** Wiatr „z” → dym i gaz idą „na”. */
export const downwind = (from: number) => (from + 180) % 360;

/** Punkt w pierścieniu (lon, lat) — promień parzysto-nieparzysty. */
export function inRing(lon: number, lat: number, ring: [number, number][]): boolean {
  let c = false;
  for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    const [xi, yi] = ring[i], [xj, yj] = ring[j];
    if ((yi > lat) !== (yj > lat) && lon < ((xj - xi) * (lat - yi)) / (yj - yi) + xi) c = !c;
  }
  return c;
}
export const inShape = (r: Row, lon: number, lat: number) => !!r.shape && r.shape.polys.some((p) => inRing(lon, lat, p));

/** Odległość punktu od odcinka (m), w rzucie lokalnym — wystarcza na setki metrów i kilka kilometrów. */
function segM(lon: number, lat: number, a: [number, number], b: [number, number]): number {
  const kx = 111320 * Math.cos(rad(lat)), ky = 110540;
  const ax = (a[0] - lon) * kx, ay = (a[1] - lat) * ky, bx = (b[0] - lon) * kx, by = (b[1] - lat) * ky;
  const dx = bx - ax, dy = by - ay, l2 = dx * dx + dy * dy;
  const t = l2 ? Math.max(0, Math.min(1, -(ax * dx + ay * dy) / l2)) : 0;
  return Math.hypot(ax + t * dx, ay + t * dy);
}
export function lineM(lon: number, lat: number, pts: [number, number][]): number {
  let m = Infinity;
  for (let i = 1; i < pts.length; i++) m = Math.min(m, segM(lon, lat, pts[i - 1], pts[i]));
  return pts.length === 1 ? segM(lon, lat, pts[0], pts[0]) : m;
}

/** Obiekt w miejscu: obrysy zawierające punkt (najmniejszy na początku — budynek przed terenem zakładu), obrysy, których
 *  krawędź jest do HERE_EDGE_M od punktu (kliknięcie na chodniku, adres na granicy działki), a bez obrysu — punkt
 *  obiektu do HERE_M. Progi to założenia karty. Punkt bez obrysu tego samego rodzaju co obiekt w obrysie pomijany
 *  (zwykle ten sam obiekt z innego źródła). */
export function pickHere(rows: Row[], lat: number, lon: number): Hit[] {
  const inside: Hit[] = [], edge: Hit[] = [], pts: Hit[] = [];
  for (const r of rows) {
    if (WATER_KINDS.has(r.kind)) continue;
    if (r.shape) {
      if (inShape(r, lon, lat)) { inside.push({ r, m: 0, brg: 0, inside: true }); continue; }
      let m = Infinity;
      for (const p of r.shape.polys) m = Math.min(m, lineM(lon, lat, p));
      if (m <= HERE_EDGE_M) edge.push({ r, m, brg: bearing(lat, lon, r.lat, r.lon), inside: false });
    } else {
      const m = distM(lat, lon, r.lat, r.lon);
      if (m <= HERE_M) pts.push({ r, m, brg: bearing(lat, lon, r.lat, r.lon), inside: false });
    }
  }
  inside.sort((a, b) => (a.r.shape!.areaM2 - b.r.shape!.areaM2) || (b.r.crit ?? 0) - (a.r.crit ?? 0));
  edge.sort((a, b) => a.m - b.m);
  pts.sort((a, b) => a.m - b.m);
  const kinds = new Set([...inside, ...edge].map((h) => h.r.kind));
  return [...inside, ...edge, ...pts.filter((h) => !kinds.has(h.r.kind))].slice(0, 6);
}

/** Sąsiedztwo do NEAR_M: obiekty niebezpieczne i z ludźmi; odległość do krawędzi obrysu, gdy jest. Najpierw krytyczność,
 *  potem odległość. Obiekty „w miejscu” pomijane. */
export function pickNear(rows: Row[], lat: number, lon: number, here: Hit[], limit = 12): Hit[] {
  const skip = new Set(here.map((h) => h.r.key));
  const out: Hit[] = [];
  for (const r of rows) {
    if (skip.has(r.key) || !(DANGER_KINDS.has(r.kind) || PEOPLE_KINDS.has(r.kind) || r.kind === "drewniany_obiekt_sakralny")) continue;
    let m = distM(lat, lon, r.lat, r.lon);
    if (r.shape) for (const p of r.shape.polys) m = Math.min(m, lineM(lon, lat, p));
    if (m <= NEAR_M) out.push({ r, m, brg: bearing(lat, lon, r.lat, r.lon), inside: false });
  }
  const grp = (r: Row) => (DANGER_KINDS.has(r.kind) ? 0 : 1);
  out.sort((a, b) => (b.r.crit ?? 0) - (a.r.crit ?? 0) || grp(a.r) - grp(b.r) || a.m - b.m);
  return out.slice(0, limit);
}

/** Najbliższy punkt czerpania wody z katalogu obiektów (zbiornik ppoż.) do WATER_POINT_M. */
export function pickWaterPoint(rows: Row[], lat: number, lon: number): Hit | null {
  let best: Hit | null = null;
  for (const r of rows) {
    if (!WATER_KINDS.has(r.kind)) continue;
    const m = distM(lat, lon, r.lat, r.lon);
    if (m <= WATER_POINT_M && (!best || m < best.m)) best = { r, m, brg: bearing(lat, lon, r.lat, r.lon), inside: false };
  }
  return best;
}

// ------------------------------------------------------------------------------------------------ kafel wód (MVT)
type MvtFeature = { type: number; props: Record<string, any>; geom: [number, number][][] };
export type MvtLayer = { name: string; extent: number; features: MvtFeature[] };

/** Minimalny dekoder Mapbox Vector Tile (warstwy, cechy, tagi, geometria) — kafle wód z /data/hydro. */
export function decodeMvt(buf: Uint8Array): MvtLayer[] {
  let pos = 0;
  const varint = (b: Uint8Array, p: { i: number }) => {
    let v = 0, s = 1, x: number;
    do { x = b[p.i++]; v += (x & 0x7f) * s; s *= 128; } while (x & 0x80);
    return v;
  };
  const msgs = (b: Uint8Array, start: number, end: number, cb: (field: number, wt: number, p: { i: number }) => void) => {
    const p = { i: start };
    while (p.i < end) {
      const tag = varint(b, p), field = Math.floor(tag / 8), wt = tag & 7, before = p.i;
      cb(field, wt, p);
      if (p.i === before) {        // pole niezużyte przez cb — pomiń
        if (wt === 0) varint(b, p); else if (wt === 1) p.i += 8; else if (wt === 5) p.i += 4;
        else if (wt === 2) { const l = varint(b, p); p.i += l; }
      }
    }
  };
  const td = new TextDecoder();
  const layers: MvtLayer[] = [];
  msgs(buf, pos, buf.length, (f, wt, p) => {
    if (f !== 3 || wt !== 2) return;
    const len = varint(buf, p), s = p.i, e = s + len;
    p.i = e;
    const L: MvtLayer = { name: "", extent: 4096, features: [] };
    const keys: string[] = [], vals: any[] = [];
    const raw: { type: number; tags: number[]; cmds: number[] }[] = [];
    msgs(buf, s, e, (f2, wt2, q) => {
      if (f2 === 1 && wt2 === 2) { const l = varint(buf, q); L.name = td.decode(buf.subarray(q.i, q.i + l)); q.i += l; }
      else if (f2 === 3 && wt2 === 2) { const l = varint(buf, q); keys.push(td.decode(buf.subarray(q.i, q.i + l))); q.i += l; }
      else if (f2 === 5 && wt2 === 0) L.extent = varint(buf, q);
      else if (f2 === 4 && wt2 === 2) {
        const l = varint(buf, q), vs = q.i, ve = vs + l; q.i = ve;
        let v: any = null;
        msgs(buf, vs, ve, (f3, wt3, r) => {
          if (f3 === 1 && wt3 === 2) { const l3 = varint(buf, r); v = td.decode(buf.subarray(r.i, r.i + l3)); r.i += l3; }
          else if (f3 === 2 && wt3 === 5) { v = new DataView(buf.buffer, buf.byteOffset + r.i, 4).getFloat32(0, true); r.i += 4; }
          else if (f3 === 3 && wt3 === 1) { v = new DataView(buf.buffer, buf.byteOffset + r.i, 8).getFloat64(0, true); r.i += 8; }
          else if ((f3 === 4 || f3 === 5) && wt3 === 0) v = varint(buf, r);
          else if (f3 === 6 && wt3 === 0) { const z = varint(buf, r); v = z % 2 ? -(z + 1) / 2 : z / 2; }
          else if (f3 === 7 && wt3 === 0) v = !!varint(buf, r);
        });
        vals.push(v);
      } else if (f2 === 2 && wt2 === 2) {
        const l = varint(buf, q), fs = q.i, fe = fs + l; q.i = fe;
        const ft = { type: 0, tags: [] as number[], cmds: [] as number[] };
        msgs(buf, fs, fe, (f3, wt3, r) => {
          if (f3 === 3 && wt3 === 0) ft.type = varint(buf, r);
          else if ((f3 === 2 || f3 === 4) && wt3 === 2) {
            const l3 = varint(buf, r), end = r.i + l3, arr = f3 === 2 ? ft.tags : ft.cmds;
            while (r.i < end) arr.push(varint(buf, r));
          }
        });
        raw.push(ft);
      }
    });
    for (const ft of raw) {
      const props: Record<string, any> = {};
      for (let i = 0; i + 1 < ft.tags.length; i += 2) props[keys[ft.tags[i]]] = vals[ft.tags[i + 1]];
      const geom: [number, number][][] = [];
      let x = 0, y = 0, cur: [number, number][] = [];
      for (let i = 0; i < ft.cmds.length;) {
        const c = ft.cmds[i++], id = c & 7, n = c >> 3;
        if (id === 7) { if (cur.length) cur.push(cur[0]); continue; }
        for (let k = 0; k < n; k++) {
          const dx = ft.cmds[i++], dy = ft.cmds[i++];
          x += dx % 2 ? -(dx + 1) / 2 : dx / 2; y += dy % 2 ? -(dy + 1) / 2 : dy / 2;
          if (id === 1) { if (cur.length) geom.push(cur); cur = []; }
          cur.push([x, y]);
        }
      }
      if (cur.length) geom.push(cur);
      L.features.push({ type: ft.type, props, geom });
    }
    layers.push(L);
  });
  return layers;
}

export const tileOf = (lat: number, lon: number, z: number): [number, number] => {
  const n = 2 ** z;
  const x = Math.floor(((lon + 180) / 360) * n);
  const y = Math.floor(((1 - Math.log(Math.tan(rad(lat)) + 1 / Math.cos(rad(lat))) / Math.PI) / 2) * n);
  return [x, y];
};
const tileToLonLat = (z: number, x: number, y: number, ext: number) => (p: [number, number]): [number, number] => {
  const n = 2 ** z, X = x + p[0] / ext, Y = y + p[1] / ext;
  return [(X / n) * 360 - 180, (Math.atan(Math.sinh(Math.PI * (1 - (2 * Y) / n))) * 180) / Math.PI];
};

export type Surface = { name: string | null; kind: string; m: number; brg: number; inside: boolean };
const AREA_KIND: Record<string, string> = { s: "woda stojąca (jezioro, staw, zbiornik)", p: "rzeka (powierzchnia)", m: "morze" };
const LINE_KIND: Record<string, string> = { rzeka: "rzeka", strumien: "strumień / potok", kanal: "kanał / rów" };

/** Najbliższa woda powierzchniowa z kafli z11 (warstwy „woda” i „cieki”). Strumienie i rowy mogą okresowo wysychać —
 *  karta pokazuje też najbliższe jezioro / rzekę osobno. */
export function nearestSurface(tiles: { z: number; x: number; y: number; layers: MvtLayer[] }[], lat: number, lon: number):
  { any: Surface | null; big: Surface | null } {
  let any: Surface | null = null, big: Surface | null = null;
  const consider = (s: Surface, major: boolean) => {
    if (!any || s.m < any.m) any = s;
    if (major && (!big || s.m < big.m)) big = s;
  };
  for (const t of tiles) for (const L of t.layers) {
    const conv = tileToLonLat(t.z, t.x, t.y, L.extent);
    if (L.name === "woda") for (const f of L.features) {
      const rings = f.geom.map((g) => g.map(conv));
      const inside = rings.length > 0 && inRing(lon, lat, rings[0]) && !rings.slice(1).some((h) => inRing(lon, lat, h));
      let m = inside ? 0 : Infinity, at: [number, number] = [lon, lat];
      if (!inside) for (const r of rings) for (let i = 1; i < r.length; i++) {
        const d = segM(lon, lat, r[i - 1], r[i]);
        if (d < m) { m = d; at = r[i]; }
      }
      const ha = +(f.props.ha ?? 0);
      consider({ name: f.props.n ?? null, kind: AREA_KIND[f.props.r] || "woda", m, brg: bearing(lat, lon, at[1], at[0]), inside },
        ha >= 1 || f.props.r === "p" || f.props.r === "m");
    } else if (L.name === "cieki") for (const f of L.features) {
      for (const g of f.geom) {
        const pts = g.map(conv);
        let m = Infinity, at = pts[0];
        for (let i = 1; i < pts.length; i++) { const d = segM(lon, lat, pts[i - 1], pts[i]); if (d < m) { m = d; at = pts[i]; } }
        if (!isFinite(m)) continue;
        consider({ name: f.props.n ?? null, kind: LINE_KIND[f.props.k] || "ciek", m, brg: bearing(lat, lon, at[1], at[0]), inside: false },
          f.props.k === "rzeka" || f.props.k === "kanal" && !!f.props.n);
      }
    }
  }
  return { any, big };
}

// ------------------------------------------------------------------------------------------------ tekst do radia
export const fmtM = (m: number) => (m < 1000 ? `${Math.round(m / 10) * 10 || Math.round(m)} m` : `${(m / 1000).toFixed(1).replace(".", ",")} km`);
export const hitLabel = (h: Hit) => `${h.r.name ? `${h.r.name} (${h.r.kindLabel.toLowerCase()})` : h.r.kindLabel}`;

/** Krótka wersja karty do radia / SMS: 5–8 linii, bez źródeł (są w karcie). */
export function radioText(d: {
  title: string; address: string | null; lat: number; lon: number; here: Hit[]; near: Hit[];
  hydrantM: number | null; waterPoint: Hit | null; surface: Surface | null; wind: { kmh: number; from: number } | null;
  hazards: { hazard: string; level: number; name: string }[]; reach: string | null;
}): string {
  const L: string[] = [];
  L.push(`${d.title}${d.address ? ` — ${d.address}` : ""} (${d.lat.toFixed(5)}, ${d.lon.toFixed(5)})`);
  if (d.here.length) {
    const h = d.here[0].r;
    L.push(`Obiekt: ${hitLabel(d.here[0])}${h.katWys ? `, ${h.katWys}` : ""}${h.floors ? `, ${h.floors} kond.` : ""}` +
      `${h.pupils ? `, ${h.pupils} uczniów` : ""}${h.wood ? ", drewniany" : ""}${d.here.length > 1 ? ` (+${d.here.length - 1} inne)` : ""}`);
  } else L.push("Obiekt: brak obiektu z katalogu PSP w miejscu");
  const dz = d.near.filter((h) => DANGER_KINDS.has(h.r.kind)).slice(0, 3);
  const pp = d.near.filter((h) => !DANGER_KINDS.has(h.r.kind)).slice(0, 2);
  if (dz.length) L.push(`Uwaga ${NEAR_M} m: ${dz.map((h) => `${hitLabel(h)} ${fmtM(h.m)} ${dir8(h.brg)}`).join("; ")}`);
  if (pp.length) L.push(`Ludzie ${NEAR_M} m: ${pp.map((h) => `${hitLabel(h)} ${fmtM(h.m)} ${dir8(h.brg)}`).join("; ")}`);
  const w: string[] = [];
  if (d.hydrantM != null) w.push(`hydrant ${fmtM(d.hydrantM)}`);
  if (d.waterPoint) w.push(`zbiornik ppoż. ${fmtM(d.waterPoint.m)} ${dir8(d.waterPoint.brg)}`);
  if (d.surface) w.push(`${d.surface.name || d.surface.kind} ${fmtM(d.surface.m)} ${dir8(d.surface.brg)}`);
  L.push(`Woda: ${w.length ? w.join(", ") : "brak w źródłach"}`);
  if (d.wind) L.push(`Wiatr ${Math.round(d.wind.kmh)} km/h z ${dir8(d.wind.from)} — dym/gaz na ${dir8(downwind(d.wind.from))}`);
  const hz = d.hazards.filter((h) => h.level >= 2).slice(0, 2);
  if (hz.length) L.push(`Zagrożenia: ${hz.map((h) => `${h.name} st. ${h.level}`).join(", ")}`);
  if (d.reach) L.push(d.reach);
  return L.slice(0, 8).join("\n");
}
