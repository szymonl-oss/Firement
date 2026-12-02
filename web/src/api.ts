import { cellToParent } from "h3-js";

/** Wersja statyczna (np. Vercel): zrzut API w /data/*.json, budowana z VITE_STATIC=1. */
export const STATIC = (import.meta as any).env?.VITE_STATIC === "1";

/** Musi odpowiadać static_path() w backend/pozoga/export_static.py. */
export function staticPath(url: string): string {
  let [path, q = ""] = url.replace(/^\/api\//, "").split("?");
  if (path.startsWith("incidents/")) { path = "ontology/incident/" + path.split("/")[1]; q = ""; }
  if (path.startsWith("weather/")) q = "";
  path = path.replace(/:/g, "_");
  q = q.replace(/&/g, "_").replace(/=/g, "-");
  return `/data/${path}${q ? "__" + q : ""}.json`;
}

const NOT_IN_DEMO = "obiekt poza zakresem wersji demonstracyjnej";
const cache = new Map<string, Promise<any>>();
function fetchJson(url: string): Promise<any> {
  if (!cache.has(url)) {
    cache.set(url, fetch(url).then((r) => {
      const ct = r.headers.get("content-type") || "";
      if (!r.ok || !ct.includes("json")) throw new Error(NOT_IN_DEMO);
      return r.json();
    }).catch((e) => { cache.delete(url); throw e; }));
  }
  return cache.get(url)!;
}

/** Musi odpowiadać infra_bucket() w backend/pozoga/export_static.py. */
export function infraBucket(id: string): number {
  let h = 0;
  for (const ch of id) h = (Math.imul(h, 31) + ch.charCodeAt(0)) >>> 0;
  return h % 16;
}

async function staticGet(path: string): Promise<any> {
  const iobj = path.match(/^\/api\/infra\/object\/(.+)$/);
  if (iobj) {  // szczegóły obiektów infrastruktury: shardy rodzaj__hash (export_static.export_infra)
    const id = decodeURIComponent(iobj[1]);
    const shard = await fetchJson(`/data/infra/object/${id.split(":")[1]}__${infraBucket(id)}.json`);
    if (!shard[id]) throw new Error(NOT_IN_DEMO);
    return shard[id];
  }
  const dcell = path.match(/^\/api\/delta\/cell\/([0-9a-f]+)(?:\?scenario=([\w@-]+))?$/);
  if (dcell) {  // szczegóły komórek Delta: shardy H3 r3 (export_static.export_delta)
    const shard = await fetchJson(`/data/delta/cell/${cellToParent(dcell[1], 3)}${dcell[2] ? "__scenario-" + dcell[2] : ""}.json`);
    if (!shard[dcell[1]]) throw new Error(NOT_IN_DEMO);
    return shard[dcell[1]];
  }
  const cell = path.match(/^\/api\/ontology\/grid_cell\/([0-9a-f]+)/);
  if (cell) {
    const shard = await fetchJson(`/data/ontology/grid_cell/${cellToParent(cell[1], 3)}.json`);
    if (!shard[cell[1]]) throw new Error(NOT_IN_DEMO);
    return shard[cell[1]];
  }
  if (path.startsWith("/api/search")) {
    const q = decodeURIComponent(path.split("q=")[1] || "").toLowerCase();
    const idx: any[] = await fetchJson("/data/search_index.json");
    const hits = idx.filter((r) => (r.label || "").toLowerCase().includes(q));
    const units = hits.filter((r) => r.type === "admin_unit").sort((a, b) => a.label.length - b.label.length).slice(0, 15);
    return [...units, ...hits.filter((r) => r.type === "fire_station").slice(0, 10),
      ...hits.filter((r) => r.type === "infra").sort((a, b) => a.label.length - b.label.length).slice(0, 10)];
  }
  return fetchJson(staticPath(path));
}

export async function get<T = any>(path: string): Promise<T> {
  if (STATIC) return staticGet(path);
  const r = await fetch(path);
  if (!r.ok) throw new Error(`${r.status} ${path}`);
  return r.json();
}

export async function send(method: string, path: string, body?: any): Promise<any> {
  if (STATIC) throw new Error("wersja demonstracyjna jest tylko do odczytu");
  const r = await fetch(path, { method, headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined });
  if (!r.ok) {
    let detail = `${r.status}`;
    try { const j = await r.json(); detail = typeof j.detail === "string" ? j.detail : (j.detail?.[0]?.msg || detail); } catch { /* */ }
    throw new Error(detail);
  }
  return r.json();
}
export const post = (path: string, body: any) => send("POST", path, body);
export const del = (path: string) => send("DELETE", path);

export const RISK_COLORS = ["#7a3518", "#a8481c", "#d26326", "#f28c3e", "#ffc58a"]; // walidowana rampa (ciemne tło)
export const RISK_NAMES = ["niskie", "umiarkowane", "podwyższone", "wysokie", "bardzo wysokie"];
// kategorie pokrycia terenu (sloty 1–5 palety kategorycznej, tryb ciemny)
export const LC_COLORS: Record<string, string> = {
  "las": "#0aac23",
  "las/mozaika": "#0aac23",
  "łąki/nieużytki": "#d28e05",
  "uprawy": "#e76624",
  "mozaika rolna": "#e76624",
  "torfowisko/mokradło": "#00a888",
  "zabudowa": "#9887ef",
};
export const LC_LABELS: [string, string][] = [
  ["las", "las"], ["łąki/nieużytki", "łąki / nieużytki"], ["uprawy", "uprawy / mozaika rolna"],
  ["torfowisko/mokradło", "torfowisko / mokradło"], ["zabudowa", "zabudowa"],
];

export function hexToRgb(hex: string, a = 255): [number, number, number, number] {
  const n = parseInt(hex.slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255, a];
}

export const fmt = (v: number | null | undefined, d = 0) =>
  v == null ? "—" : Number(v).toLocaleString("pl-PL", { maximumFractionDigits: d, minimumFractionDigits: d });

export const pct = (v: number | null | undefined, d = 0) => (v == null ? "—" : `${fmt(v * 100, d)}%`);
