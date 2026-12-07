/// <reference lib="webworker" />
/** Web Worker trasowania w demo: wczytuje wycinki grafu (data/routing/*.bin, data/ref/trasy/*.bin.gz) i liczy trasy A→B poza wątkiem mapy. */
import { BrowserRouter, parseGraph, type RouteResult } from "./route";

type Msg = { id: number; url: string; a: [number, number]; b: [number, number]; profile: string; alt: number };
const routers = new Map<string, Promise<BrowserRouter>>();

/** Grafy województw są zapisane jako .bin.gz; serwer może je oddać rozpakowane (Content-Encoding) albo nie — sprawdź magię gzip. */
async function gunzip(b: ArrayBuffer): Promise<ArrayBuffer> {
  const u = new Uint8Array(b, 0, Math.min(2, b.byteLength));
  if (u[0] !== 0x1f || u[1] !== 0x8b) return b;
  return new Response(new Blob([b]).stream().pipeThrough(new DecompressionStream("gzip"))).arrayBuffer();
}

const load = (url: string) => {
  let r = routers.get(url);
  if (!r) {
    r = fetch(url).then((x) => { if (!x.ok) throw new Error(`graf ${x.status}`); return x.arrayBuffer(); })
      .then((b) => gunzip(b)).then((b) => new BrowserRouter(parseGraph(b)));
    routers.set(url, r);
    r.catch(() => routers.delete(url));
  }
  return r;
};

self.onmessage = async (ev: MessageEvent<Msg>) => {
  const m = ev.data;
  try {
    const t0 = performance.now();
    const R = await load(m.url);
    const best = R.route(m.a, m.b, m.profile);
    const alts: RouteResult[] = best && m.alt ? R.alternatives(m.a, m.b, m.profile, best, m.alt) : [];
    const strip = (r: RouteResult) => ({ ...r, edges: [] as number[] });   // snap_m zostaje: odległość dociągnięcia do grafu
    (self as any).postMessage({ id: m.id, ok: true, best: best && strip(best), alts: alts.map(strip), profiles: R.g.head.profiles,
      graph: R.g.head.name, note: R.g.head.note, ms: Math.round(performance.now() - t0) });
  } catch (e: any) {
    (self as any).postMessage({ id: m.id, ok: false, error: e?.message || String(e) });
  }
};
