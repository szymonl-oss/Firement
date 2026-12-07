/** Trasa A→B dla profilu pojazdu — wspólne dla karty trasy i karty wyjazdowej.
 *  Z serwerem: `/api/route` na grafie całej Polski. W demo (i gdy serwer nie ma grafu): Web Worker na wycinku grafu —
 *  najpierw obszar ćwiczeń (`routing/index.json`, pełna sieć), potem graf województwa (`ref/trasy/{woj}.bin.gz`:
 *  województwo + 15 km, bez dróg leśnych i wewnętrznych). */
import { STATIC } from "../api";

export type Pt = [number, number];
export type RouteR = { coords: Pt[]; time_s: number; length_m: number; streets: { name: string; m: number; named?: boolean }[];
  warnings: string[]; snap_m?: [number, number] };
export type RouteOut = { best: RouteR | null; alts: RouteR[]; graph: string; via: "api" | "demo"; ms?: number; error?: string };

let worker: Worker | null = null;
let seq = 0;
const waiting = new Map<number, (x: any) => void>();
function work(msg: any): Promise<any> {
  if (!worker) {
    worker = new Worker(new URL("./route.worker.ts", import.meta.url), { type: "module" });
    worker.onmessage = (e) => { const f = waiting.get(e.data.id); waiting.delete(e.data.id); f?.(e.data); };
  }
  const id = ++seq;
  return new Promise((res) => { waiting.set(id, res); worker!.postMessage({ ...msg, id }); });
}

type Region = { name: string; file: string; bbox: [number, number, number, number]; url: string; woj?: string };
let regions: Promise<Region[]> | null = null;
/** Wycinki: obszar ćwiczeń (dokładniejszy, pełna sieć) przed grafami województw. */
export const regionList = () => (regions ??= Promise.all([
  fetch("/data/routing/index.json").then((r) => (r.ok ? r.json() : [])).catch(() => [])
    .then((xs: any[]) => (Array.isArray(xs) ? xs : []).map((x) => ({ ...x, url: `/data/routing/${x.file}` }))),
  fetch("/data/ref/trasy/index.json").then((r) => (r.ok ? r.json() : null)).catch(() => null)
    .then((m: any) => (m?.woj || []).map((x: any) => ({ name: `graf dróg: woj. ${x.name}`, file: x.file, bbox: x.bbox, woj: x.woj,
      url: `/data/ref/trasy/${x.file}` }))),
]).then(([a, b]) => [...a, ...b] as Region[]));

const inBox = (p: Pt, b: number[]) => p[0] >= b[0] && p[0] <= b[2] && p[1] >= b[1] && p[1] <= b[3];
const SNAP_MAX = 1500;      // m: dalej od drogi w grafie = punkt poza wycinkiem (inny wycinek albo brak drogi)

async function viaDemo(a: Pt, b: Pt, profile: string, alt: number, woj?: string | null): Promise<RouteOut> {
  const regs = (await regionList()).filter((r) => inBox(a, r.bbox) && inBox(b, r.bbox));
  if (woj) regs.sort((x, y) => Number(!!y.woj && y.woj === woj) - Number(!!x.woj && x.woj === woj));
  if (!regs.length) return { best: null, alts: [], graph: "", via: "demo",
    error: "Brak grafu dróg dla tej pary punktów w demo (graf województwa sięga 15 km za granicę)." };
  let last = "";
  for (const reg of regs.slice(0, 3)) {
    const r = await work({ url: reg.url, a, b, profile, alt });
    if (!r.ok) { last = r.error; continue; }
    if (r.best && (r.best.snap_m || [0, 0]).every((m: number) => m <= SNAP_MAX))
      return { best: r.best, alts: r.alts, graph: reg.name, via: "demo", ms: r.ms };
    last = r.best ? "punkt daleko od drogi w grafie" : "brak przejazdu dla tego profilu";
  }
  return { best: null, alts: [], graph: regs[0].name, via: "demo", error: last };
}

async function viaApi(a: Pt, b: Pt, profile: string, alt: number): Promise<RouteOut | null> {
  const r = await fetch(`/api/route?from=${a[0]},${a[1]}&to=${b[0]},${b[1]}&profile=${profile}&alt=${alt}`, { credentials: "same-origin" });
  if (r.status === 503) return null;              // serwer bez grafu — spróbuj wycinka z demo
  const d = await r.json();
  if (!r.ok) return { best: null, alts: [], graph: "", via: "api", error: d.detail || `${r.status}` };
  const conv = (f: any): RouteR => ({ coords: f.geometry.coordinates, time_s: f.properties.time_s, length_m: f.properties.length_m,
    streets: f.properties.streets, warnings: (f.properties.warnings || []).map((w: any) => w.text || String(w)) });
  return { best: conv(d.route), alts: (d.alternatives || []).map(conv), graph: d.graph, via: "api" };
}

/** a, b: [lon, lat]. woj: kod województwa punktu docelowego (wybór grafu w demo). */
export async function routeAB(a: Pt, b: Pt, profile: string, o: { alt?: number; woj?: string | null } = {}): Promise<RouteOut> {
  const alt = o.alt ?? 0;
  let r: RouteOut | null = null;
  if (!STATIC) r = await viaApi(a, b, profile, alt).catch(() => null);
  return r ?? viaDemo(a, b, profile, alt, o.woj);
}
