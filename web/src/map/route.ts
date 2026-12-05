/** Trasowanie w przeglądarce (demo bez serwera): wycinek grafu drogowego z `routing/browser.py` i A* po czasie przejazdu.
 *  Czasy liczone jak na serwerze (`Router._base_time`): prędkość klasy drogi × profil pojazdu, droga gruntowa wolniej,
 *  dostęp ograniczony z karą, limity masy / wysokości i brody — zakaz dla profilu. Dociąganie do najbliższego węzła. */

export type Profile = { id: string; label: string; mass_t: number; height_m: number; speed_mult: number; unpaved_mult: number; ford_ok: boolean };
export type Graph = {
  head: { name: string; bbox: [number, number, number, number]; n: number; m: number; k: number; names: string[]; classes: string[];
    class_pl: Record<string, string>; speed: number[]; profiles: Profile[]; flags: Record<string, number>; note: string };
  node_lon: Float32Array; node_lat: Float32Array; indptr: Uint32Array; adj_dst: Uint32Array; adj_edge: Uint32Array;
  e_len: Float32Array; e_name: Int32Array; g_start: Uint32Array; g_lon: Float32Array; g_lat: Float32Array;
  adj_dir: Uint8Array; e_cls: Uint8Array; e_flags: Uint8Array; e_mw: Uint8Array; e_mh: Uint8Array;
};
export type RouteResult = { coords: [number, number][]; time_s: number; length_m: number; streets: { name: string; m: number; named: boolean }[];
  warnings: string[]; snap_m: [number, number]; profile: string; edges: number[] };

const TYPES: Record<string, any> = { float32: Float32Array, uint32: Uint32Array, int32: Int32Array, uint8: Uint8Array };

export function parseGraph(buf: ArrayBuffer): Graph {
  const dv = new DataView(buf);
  if (dv.getUint32(0, true) !== 0x47525a50) throw new Error("to nie jest plik grafu drogowego");
  const hl = dv.getUint32(4, true);
  const head = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 8, hl)));
  let off = 8 + hl;
  const g: any = { head };
  for (const [name, dtype, size] of head.arrays as [string, string, number][]) {
    const T = TYPES[dtype];
    g[name] = new T(buf, off, size);
    off += size * T.BYTES_PER_ELEMENT;
    off += (4 - (off % 4)) % 4;
  }
  return g as Graph;
}

/** Czas przejazdu odcinka [s] dla profilu (Infinity = zakaz). */
export function edgeTimes(g: Graph, p: Profile): Float32Array {
  const F = g.head.flags, t = new Float32Array(g.head.m);
  for (let e = 0; e < g.head.m; e++) {
    let x = g.e_len[e] / (g.head.speed[g.e_cls[e]] / 3.6) * p.speed_mult;
    const fl = g.e_flags[e];
    if (fl & F.unpaved) x *= p.unpaved_mult;
    if (fl & F.access) x = x * 1.5 + 30;
    const mw = g.e_mw[e] / 2, mh = g.e_mh[e] / 10;
    if ((mw > 0 && mw < p.mass_t) || (mh > 0 && mh < p.height_m) || (!p.ford_ok && (fl & F.ford))) x = Infinity;
    t[e] = x;
  }
  return t;
}

const R = 6371000, rad = Math.PI / 180;
export const hav = (a: [number, number], b: [number, number]) => {
  const dl = (b[1] - a[1]) * rad, dn = (b[0] - a[0]) * rad;
  const s = Math.sin(dl / 2) ** 2 + Math.cos(a[1] * rad) * Math.cos(b[1] * rad) * Math.sin(dn / 2) ** 2;
  return 2 * R * Math.asin(Math.sqrt(s));
};

/** Siatka do szukania najbliższego węzła (komórki ~ 0,01°). */
function nodeIndex(g: Graph) {
  const [x0, y0] = g.head.bbox, C = 0.01, cells = new Map<number, number[]>();
  const key = (i: number, j: number) => i * 100000 + j;
  for (let n = 0; n < g.head.n; n++) {
    if (g.indptr[n + 1] === g.indptr[n]) continue;                 // węzeł bez wyjazdu (np. koniec jednokierunkowej)
    const k = key(Math.floor((g.node_lon[n] - x0) / C), Math.floor((g.node_lat[n] - y0) / C));
    let a = cells.get(k); if (!a) cells.set(k, (a = []));
    a.push(n);
  }
  return (lon: number, lat: number): [number, number] => {
    const ci = Math.floor((lon - x0) / C), cj = Math.floor((lat - y0) / C);
    let best = -1, bd = Infinity;
    for (let r = 0; r <= 6 && (best < 0 || r <= 1); r++)
      for (let i = ci - r; i <= ci + r; i++) for (let j = cj - r; j <= cj + r; j++) {
        if (Math.max(Math.abs(i - ci), Math.abs(j - cj)) !== r) continue;
        for (const n of cells.get(key(i, j)) || []) {
          const d = hav([lon, lat], [g.node_lon[n], g.node_lat[n]]);
          if (d < bd) { bd = d; best = n; }
        }
      }
    return [best, bd];
  };
}

/** Kopiec binarny (czas, węzeł). */
class Heap {
  k: number[] = []; v: number[] = [];
  push(key: number, val: number) {
    const k = this.k, v = this.v; let i = k.length; k.push(key); v.push(val);
    while (i > 0) { const p = (i - 1) >> 1; if (k[p] <= key) break; k[i] = k[p]; v[i] = v[p]; i = p; }
    k[i] = key; v[i] = val;
  }
  pop(): [number, number] {
    const k = this.k, v = this.v, top: [number, number] = [k[0], v[0]];
    const lk = k.pop()!, lv = v.pop()!;
    if (k.length) {
      let i = 0; const n = k.length;
      for (;;) {
        let c = 2 * i + 1; if (c >= n) break;
        if (c + 1 < n && k[c + 1] < k[c]) c++;
        if (k[c] >= lk) break;
        k[i] = k[c]; v[i] = v[c]; i = c;
      }
      k[i] = lk; v[i] = lv;
    }
    return top;
  }
  get size() { return this.k.length; }
}

export class BrowserRouter {
  g: Graph; near: (lon: number, lat: number) => [number, number]; cache = new Map<string, Float32Array>(); vmax: number;
  constructor(g: Graph) {
    this.g = g; this.near = nodeIndex(g);
    this.vmax = Math.max(...g.head.speed) / 3.6 / Math.min(...g.head.profiles.map((p) => p.speed_mult));
  }
  times(pid: string) {
    let t = this.cache.get(pid);
    if (!t) { const p = this.g.head.profiles.find((x) => x.id === pid) || this.g.head.profiles[1]; this.cache.set(pid, (t = edgeTimes(this.g, p))); }
    return t;
  }
  contains(lon: number, lat: number) { const [x0, y0, x1, y1] = this.g.head.bbox; return lon >= x0 && lon <= x1 && lat >= y0 && lat <= y1; }

  /** A* z heurystyką odległość / prędkość maksymalna (dopuszczalna — trasa najkrótsza w czasie). `penal` — dodatkowa kara krawędzi. */
  route(a: [number, number], b: [number, number], pid: string, penal?: Map<number, number>): RouteResult | null {
    const g = this.g, t = this.times(pid);
    const [s, ds] = this.near(a[0], a[1]), [z, dz] = this.near(b[0], b[1]);
    if (s < 0 || z < 0) return null;
    const n = g.head.n, dist = new Float64Array(n).fill(Infinity), prev = new Int32Array(n).fill(-1), done = new Uint8Array(n);
    const zx = g.node_lon[z], zy = g.node_lat[z];
    const h = (v: number) => hav([g.node_lon[v], g.node_lat[v]], [zx, zy]) / this.vmax;
    const H = new Heap(); dist[s] = 0; H.push(h(s), s);
    while (H.size) {
      const [, u] = H.pop();
      if (done[u]) continue;
      done[u] = 1;
      if (u === z) break;
      for (let i = g.indptr[u]; i < g.indptr[u + 1]; i++) {
        const e = g.adj_edge[i];
        let w = t[e];
        if (!isFinite(w)) continue;
        if (penal) w = w * (penal.get(e) ?? 1);
        const v = g.adj_dst[i], nd = dist[u] + w;
        if (nd < dist[v]) { dist[v] = nd; prev[v] = i; H.push(nd + h(v), v); }
      }
    }
    if (!isFinite(dist[z])) return null;
    const legs: number[] = [];
    for (let v = z; v !== s; ) { const i = prev[v]; legs.push(i); v = this.src(i); }
    legs.reverse();
    return this.build(legs, t, pid, [Math.round(ds), Math.round(dz)]);
  }

  /** Węzeł początkowy wpisu sąsiedztwa i (wyszukiwanie binarne w indptr). */
  src(i: number) {
    const p = this.g.indptr; let lo = 0, hi = this.g.head.n;
    while (lo < hi) { const m = (lo + hi) >> 1; if (p[m + 1] <= i) lo = m + 1; else hi = m; }
    return lo;
  }

  build(legs: number[], t: Float32Array, pid: string, snap: [number, number]): RouteResult {
    const g = this.g, F = g.head.flags, coords: [number, number][] = [], streets: RouteResult["streets"] = [], warn = new Set<string>();
    let len = 0, time = 0;
    const edges: number[] = [];
    for (const i of legs) {
      const e = g.adj_edge[i], fwd = g.adj_dir[i] === 1;
      edges.push(e);
      const a = g.g_start[e], b = g.g_start[e + 1];
      const pts: [number, number][] = [];
      for (let k = a; k < b; k++) pts.push([g.g_lon[k], g.g_lat[k]]);
      if (!fwd) pts.reverse();
      coords.push(...(coords.length ? pts.slice(1) : pts));
      len += g.e_len[e]; time += t[e];
      const ni = g.e_name[e], named = ni >= 0;
      let nm = named ? g.head.names[ni] : (g.head.class_pl[g.head.classes[g.e_cls[e]]] || "droga");
      if (/^\d+$/.test(nm)) nm = `droga nr ${nm}`;
      const last = streets[streets.length - 1];
      if (last && last.name === nm) last.m += g.e_len[e]; else streets.push({ name: nm, m: g.e_len[e], named });
      const fl = g.e_flags[e];
      if (fl & F.ford) warn.add("bród na trasie");
      if (fl & F.unpaved && g.e_len[e] > 100) warn.add("odcinki drogi gruntowej / leśnej");
      if (fl & F.access) warn.add("droga z ograniczonym dostępem (pojazd uprzywilejowany)");
      if (fl & F.bridge && (g.e_mw[e] || g.e_mh[e])) warn.add(`most z limitem${g.e_mw[e] ? ` ${g.e_mw[e] / 2} t` : ""}${g.e_mh[e] ? ` ${g.e_mh[e] / 10} m` : ""}`);
    }
    return { coords, time_s: time, length_m: len, streets: streets.map((s) => ({ ...s, m: Math.round(s.m) })), warnings: [...warn], snap_m: snap,
      profile: pid, edges };
  }

  /** Trasy alternatywne: kara ×1,6 na krawędzie poprzednich; przyjęta, gdy wspólne < 80% długości i czas ≤ 1,6× (jak serwer). */
  alternatives(a: [number, number], b: [number, number], pid: string, best: RouteResult, n = 2): RouteResult[] {
    const out: RouteResult[] = [], pen = new Map<number, number>();
    const t = this.times(pid), lenOf = (es: number[]) => es.reduce((s, e) => s + this.g.e_len[e], 0);
    let used = [best];
    for (let k = 0; k < n * 2 && out.length < n; k++) {
      for (const r of used) for (const e of r.edges) pen.set(e, (pen.get(e) ?? 1) * 1.6);
      const r = this.route(a, b, pid, pen);
      if (!r) break;
      r.time_s = r.edges.reduce((s, e) => s + t[e], 0);         // czas rzeczywisty (bez kar)
      const shared = lenOf(r.edges.filter((e) => best.edges.includes(e) || out.some((o) => o.edges.includes(e))));
      used = [r];
      if (shared / r.length_m < 0.8 && r.time_s <= best.time_s * 1.6) out.push(r);
    }
    return out;
  }
}

/** Najdłuższe nazwane drogi trasy (≥ 200 m), w kolejności przejazdu — jak `plan.via` na serwerze. */
export function via(streets: { name: string; m: number; named?: boolean }[], n = 3): string[] {
  const tot = new Map<string, number>();
  for (const s of streets) if (s.named !== false && s.m >= 200) tot.set(s.name, (tot.get(s.name) || 0) + s.m);
  const top = new Set([...tot.keys()].sort((a, b) => tot.get(b)! - tot.get(a)!).slice(0, n));
  const out = [...tot.keys()].filter((k) => top.has(k));
  return out.length ? out : ["drogami lokalnymi"];
}
