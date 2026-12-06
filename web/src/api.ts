import { cellToParent, latLngToCell } from "h3-js";

/** Wersja statyczna (np. Vercel): zrzut API w /data/*.json, budowana z VITE_STATIC=1. */
export const STATIC = (import.meta as any).env?.VITE_STATIC === "1";

/** Musi odpowiadać static_path() w backend/pozoga/export_static.py. */
export function staticPath(url: string): string {
  let [path, q = ""] = url.replace(/^\/api\//, "").split("?");
  if (path.startsWith("incidents/")) { path = "ontology/incident/" + path.split("/")[1]; q = ""; }
  if (path.startsWith("weather/")) q = "";
  path = path.replace(/:/g, "_");
  q = q.replace(/&/g, "_").replace(/=/g, "-").replace(/:/g, "_");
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

// ---------------------------------------------------------------- pulpity obszarów w demo (export_static.export_areas)
const LEVEL_LABEL: Record<string, string> = { woj: "województwo", kppsp: "komenda PSP" };
const levelOf = (id: string) => id.split(":")[0];
/** Adres z parametrami w stałej kolejności, bez kodowania (jak w eksporcie). */
function rawUrl(base: string, params: [string, string | null | undefined][]) {
  const q = params.filter(([, v]) => v).map(([k, v]) => `${k}=${v}`).join("&");
  return base + (q ? "?" + q : "");
}
const liveArea = (id: string) => fetchJson(staticPath(`/api/area/${id}`));

/** Zawężenie rekomendacji do obszaru — te same reguły co api/area.scoped_recommendations. */
async function scopeRecs(rows: any[], scope: string): Promise<any[]> {
  if (!scope || scope === "pl") return rows;
  const a = await liveArea(scope);
  const lvl = levelOf(scope);
  const cells = new Set<string>(a.cells || []);
  const up = a.area.parents.map((p: any) => p.id).filter((id: string) => id !== "pl");
  const hits = (r: any) => (r.cells || []).some((c: string) => cells.has(c));
  const out = rows.filter((r) =>
    lvl === "woj" ? r.area_id === scope || r.woj_id === scope
      : lvl === "kppsp" ? r.area_id === scope || (up.includes(r.area_id) && hits(r))
        : up.includes(r.area_id) && hits(r));
  return out.map((r) => (lvl !== "woj" && r.area_id !== scope ? { ...r, scope_from: LEVEL_LABEL[levelOf(r.area_id)] } : r));
}

async function staticArea(path: string): Promise<any | undefined> {
  const [p0, qs = ""] = path.split("?");
  const P = new URLSearchParams(qs);                       // dekoduje np. powodz2024%402024-09-14
  const scn = P.get("scenario") || "";
  const at = p0.match(/^\/api\/area\/at\/([0-9a-f]+)$/);
  if (at) {
    const shard = await fetchJson(`/data/area/at/${cellToParent(at[1], 3)}.json`);
    if (!shard[at[1]]) throw new Error(NOT_IN_DEMO);
    return shard[at[1]];
  }
  if (p0 === "/api/area") {
    const ql = (P.get("q") || "").trim().toLowerCase(), lvl = P.get("level");
    const idx: any[] = await fetchJson("/data/area/index.json");
    return idx.filter((r) => (!lvl || r.level === lvl) && (!ql || r.short.toLowerCase().includes(ql))).slice(0, +(P.get("limit") || 20));
  }
  const ar = p0.match(/^\/api\/area\/([\w:]+)(\/children)?$/);
  if (ar) {
    const [, id, ch] = ar;
    const d = await fetchJson(staticPath(rawUrl(`/api/area/${id}${ch || ""}`, [["scenario", scn]])));
    if (ch) return d;
    const recs = await fetchJson(staticPath(rawUrl("/api/delta/recommendations", [["scenario", scn]]))).catch(() => []);
    const byId = new Map((await scopeRecs(recs, id).catch(() => recs)).map((r: any) => [r.id, r]));
    const top = (d.recommendations.top_ids || []).map((x: string) => byId.get(x)).filter(Boolean);
    const outline = id === "pl" ? null
      : await fetchJson(staticPath(`/api/ontology/admin_unit/${id}`)).then((o) => o.object?.geom ?? null).catch(() => null);
    return { ...d, outline, recommendations: { ...d.recommendations, top } };
  }
  const scope = P.get("scope");
  if (p0 === "/api/delta/recommendations" && scope) {
    const rows = await fetchJson(staticPath(rawUrl(p0, [["scenario", scn]])));
    return scopeRecs(rows, scope);
  }
  if (p0 === "/api/delta/briefing" && scope) {
    // gmina: briefing jej komendy; brak pliku (np. odtworzenie): briefing krajowy — zawsze z adnotacją
    let s = scope, note = "";
    if (levelOf(scope) === "gmi") {
      const a = await liveArea(scope);
      s = a.area.parents[a.area.parents.length - 1].id;
      note = `[Wersja demonstracyjna: briefing komendy PSP obejmującej gminę ${a.area.short}.]\n\n`;
    }
    const b = await fetchJson(staticPath(rawUrl(p0, [["scenario", scn], ["scope", s]])))
      .catch(async () => { note = "[Wersja demonstracyjna: briefing krajowy — brak briefingu dla tego obszaru w tym trybie.]\n\n";
        return fetchJson(staticPath(rawUrl(p0, [["scenario", scn]]))); });
    return note ? { ...b, text: note + (b.text || "") } : b;
  }
  if (p0 === "/api/plans") {        // lista planów: plik wydania, zawężony do obszaru jak rekomendacje
    const d = await fetchJson(staticPath(rawUrl(p0, [["scenario", scn]])));
    if (!scope || scope === "pl") return d;
    const a = await liveArea(scope).catch(() => null);
    const up = new Set<string>([scope, ...((a?.area.parents || []).map((x: any) => x.id))]);
    const lvl = levelOf(scope);
    const items = d.items.filter((x: any) => lvl === "woj" ? x.woj_id === scope || x.area_id === scope : up.has(x.area_id));
    return { ...d, items };
  }
  if (p0 === "/api/infra/exposure") {
    const rows: any[] = await fetchJson(`/data/infra/exposure_all${scn ? "__scenario-" + scn.replace(/:/g, "_") : ""}.json`);
    if (!scope || scope === "pl") return rows.slice(0, 300);
    const cells = new Set<string>((await liveArea(scope)).cells || []);
    return rows.filter((r) => cells.has(latLngToCell(r.lat, r.lon, 6))).slice(0, 300);
  }
  return undefined;
}

async function staticGet(path: string): Promise<any> {
  if (/^\/api\/(area|delta\/recommendations\?|delta\/briefing\?|infra\/exposure|plans(\?|$))/.test(path)) {
    const r = await staticArea(path);
    if (r !== undefined) return r;
  }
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
    // bez polskich znaków po obu stronach (jak /api/search): „gdansk” znajduje „Gdańsk”
    const fold = (x: string) => x.toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/ł/g, "l");
    const q = fold(decodeURIComponent(path.split("q=")[1] || ""));
    const idx: any[] = await fetchJson("/data/search_index.json");
    const hits = idx.filter((r) => fold(r.label || "").includes(q));
    const units = hits.filter((r) => r.type === "admin_unit").sort((a, b) => a.label.length - b.label.length).slice(0, 15);
    return [...units, ...hits.filter((r) => r.type === "fire_station").slice(0, 10),
      ...hits.filter((r) => r.type === "infra").sort((a, b) => a.label.length - b.label.length).slice(0, 10)];
  }
  return fetchJson(staticPath(path));
}

export async function get<T = any>(path: string): Promise<T> {
  if (STATIC) return staticGet(path);
  const r = await fetch(path, { credentials: "same-origin" });
  if (r.status === 401) window.dispatchEvent(new Event("pozoga:unauth"));
  if (!r.ok) throw new Error(`${r.status} ${path}`);
  return r.json();
}

/** Token CSRF (double-submit): ciasteczko pozoga_csrf → nagłówek X-Pozoga-CSRF przy każdym zapisie. */
export function csrfHeaders(): Record<string, string> {
  const m = document.cookie.match(/(?:^|; )pozoga_csrf=([^;]+)/);
  return m ? { "X-Pozoga-CSRF": decodeURIComponent(m[1]) } : {};
}

export async function send(method: string, path: string, body?: any): Promise<any> {
  if (STATIC) throw new Error("wersja demonstracyjna jest tylko do odczytu");
  const r = await fetch(path, { method, credentials: "same-origin",
    headers: { ...(body ? { "Content-Type": "application/json" } : {}), ...csrfHeaders() },
    body: body ? JSON.stringify(body) : undefined });
  if (r.status === 401 && !path.startsWith("/api/auth/login")) window.dispatchEvent(new Event("pozoga:unauth"));
  if (!r.ok) {
    let detail = `${r.status}`;
    try { const j = await r.json(); detail = typeof j.detail === "string" ? j.detail : (j.detail?.[0]?.msg || detail); } catch { /* */ }
    throw new Error(detail);
  }
  return r.json();
}
export const post = (path: string, body: any) => send("POST", path, body);
export const del = (path: string) => send("DELETE", path);
export const patch = (path: string, body: any) => send("PATCH", path, body);

/** Skala pilności (poziomy 0–4 Delty i klasy ryzyka pożaru): brak i niskie — neutralne szarości (na mapie nierysowane),
 *  umiarkowane — żółty, wysokie — pomarańczowy, bardzo wysokie — czerwony. Kolory ciepłe są zarezerwowane dla zagrożeń;
 *  konwencja ostrzeżeń IMGW / MeteoAlarm; rozróżnialność sprawdzona walidatorem (daltonizm: ΔE ≥ 11,7 dla sąsiednich). */
export const RISK_COLORS = ["#c9ccd1", "#a3aab2", "#f5c518", "#ef7d16", "#d7263d"];
/** Krycie wypełnienia heksów wg poziomu: niskie i brak nie zasłaniają mapy, „bardzo wysokie” wyraźnie dominuje. */
export const LEVEL_ALPHA = [0, 0, 70, 135, 165];
/** Skala sekwencyjna prawdopodobieństwa (jedna barwa): przedziały 10–25, 25–40, 40–60, 60–80, ≥ 80%. */
export const PROB_COLORS = ["#1757ac", "#257de0", "#519ced", "#84b9f3", "#cce3fd"];
export const PROB_BINS = [0.1, 0.25, 0.4, 0.6, 0.8];
export const probBin = (p: number) => PROB_BINS.filter((b) => p >= b).length - 1;   // walidacja: rampa porządkowa, tło #0b0c0e — PASS
// klasy ryzyka pożaru w nazewnictwie poziomów Delty (klasa k = poziom k), żeby ten sam kolor znaczył wszędzie to samo
export const RISK_NAMES = ["bardzo niskie", "niskie", "umiarkowane", "wysokie", "bardzo wysokie"];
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

/** „~12 tys. mieszkańców” — szacunek (Kontur → GUS), zaokrąglony, żeby nie udawał dokładności spisu. */
export function people(n: number | null | undefined, word = true): string {
  if (n == null) return "—";
  const w = word ? ` ${n === 1 ? "mieszkaniec" : "mieszkańców"}` : "";
  if (n < 50) return `<50${w}`;
  if (n < 1000) return `~${Math.round(n / 10) * 10}${w}`;
  if (n < 10000) return `~${(Math.round(n / 100) / 10).toLocaleString("pl-PL")} tys.${w}`;
  if (n < 1e6) return `~${Math.round(n / 1000).toLocaleString("pl-PL")} tys.${w}`;
  return `~${(Math.round(n / 1e5) / 10).toLocaleString("pl-PL")} mln${w}`;
}
