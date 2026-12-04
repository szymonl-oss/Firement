import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { get } from "./api";

/** Wspólny kontekst aplikacji: widok, obszar (kraj → województwo → komenda PSP → gmina) i tryb
 *  (stan rzeczywisty / ćwiczenie / odtworzenie). Źródłem prawdy jest adres: #/{widok}/{obszar}?tryb=…
 *  Stare linki (#/delta?rec=, #/infra?obj=, #/raport/{id}, #/incident/{id}) działają jako aliasy. */

export type View = "pulpit" | "mapa" | "sztab" | "sluzba" | "analityka" | "raport" | "dziennik";
export type AreaInfo = { id: string; level: "pl" | "woj" | "kppsp" | "gmi"; name: string; short: string; type?: string | null;
  level_label: string; parents: { id: string; level: string; short: string }[]; bbox: number[]; lat: number; lon: number;
  approx?: boolean; outline?: any };

const VIEWS: View[] = ["pulpit", "mapa", "sztab", "sluzba", "analityka", "raport", "dziennik"];

/** Odtworzenia pożarowe (dawne „Przykładowe zdarzenia” mapy pożarów): dzień, okno incydentów, kamera. */
export const FIRE_REPLAYS: { id: string; name: string; description: string; day: string; window: number;
  focus?: { lat: number; lon: number; zoom: number } }[] = [
  { id: "biebrza2020", name: "Odtworzenie — pożar Biebrzy IV 2020", day: "2020-04-23", window: 7,
    description: "Największy pożar torfowisk ostatnich lat: wykrycia satelitarne, obrys incydentu, ryzyko i FWI dzień po dniu.",
    focus: { lat: 53.55, lon: 22.8, zoom: 9.5 } },
  { id: "susza2022", name: "Odtworzenie — susza VII 2022", day: "2022-07-28", window: 14,
    description: "Fala pożarów upraw i nieużytków w suchym lipcu 2022." },
  { id: "wiosna2025", name: "Odtworzenie — wiosna 2025", day: "2025-04-10", window: 14,
    description: "Wiosenne wypalanie traw i pożary nieużytków." },
];

/** Moment na wspólnej osi czasu: najbliższe godziny (nowcast), dzień horyzontu 72 h albo dzień historyczny. */
export type Time = { kind: "h" | "d" | "hist"; t: string; h: number; k: number; fireDay: string; incEnd: string; delta: boolean; ready: boolean };
const addDays = (d: string, n: number) => new Date(Date.parse(d) + n * 864e5).toISOString().slice(0, 10);
// dawne zakładki map → jedna scalona mapa; zakładka prawego panelu odpowiada dawnemu widokowi
const ALIAS: Record<string, View> = { delta: "mapa", zagrozenia: "mapa", pozary: "mapa", infra: "mapa", incident: "mapa" };
const ALIAS_PANEL: Record<string, string> = { delta: "recs", zagrozenia: "recs", pozary: "fires", infra: "hot", incident: "fires" };
const MY_AREA = "pozoga.area";
export const PL: AreaInfo = { id: "pl", level: "pl", name: "Polska", short: "Polska", level_label: "kraj", parents: [],
  bbox: [14.07, 49.0, 24.15, 54.84], lat: 52.0, lon: 19.3 };

type Route = { view: View; area: string | null; params: URLSearchParams; extra?: string };

export function parseHash(h: string): Route {
  const [path, qs = ""] = decodeURIComponent(h.replace(/^#\/?/, "")).split("?");
  const params = new URLSearchParams(qs);
  const [v0, a0] = path.split("/");
  // raport: dowolna jednostka (także nadleśnictwo, powiat, RDLP) — poza obszarem pulpitu
  if (v0 === "raport") return { view: "raport", area: null, params, extra: a0 };
  if (v0 === "incident") return { view: "mapa", area: null, params, extra: a0 };
  if (ALIAS_PANEL[v0] && !params.get("panel") && !params.get("obj")) params.set("panel", ALIAS_PANEL[v0]);
  const view = (VIEWS as string[]).includes(v0) ? (v0 as View) : ALIAS[v0] ?? (v0 ? "pulpit" : "pulpit");
  return { view, area: a0 && /^(pl|woj:|kppsp:|gmi:)/.test(a0) ? a0 : null, params };
}

export function buildHash(view: View, area: string, params?: Record<string, string | undefined>): string {
  const p = Object.entries(params || {}).filter(([, v]) => v).map(([k, v]) => `${k}=${encodeURIComponent(v!)}`).join("&");
  return `#/${view}/${area}${p ? "?" + p : ""}`;
}

type Ctx = {
  view: View; extra?: string; params: URLSearchParams; areaId: string; area: AreaInfo; mode: string; rday: string; scenario: string; deltaMeta: any;
  fireMeta: any; time: Time; setTime: (t: string) => void; fireReplay: (typeof FIRE_REPLAYS)[number] | null;
  myArea: string | null; firstVisit: boolean;
  go: (view: View, opts?: { area?: string; params?: Record<string, string | undefined>; keepParams?: boolean }) => void;
  setMode: (m: string) => void; setRday: (d: string) => void; setMyArea: (id: string | null) => void; dismissFirst: () => void;
};
const C = createContext<Ctx | null>(null);
export const useApp = () => useContext(C)!;

export function AppProvider({ children }: { children: React.ReactNode }) {
  const stored = (() => { try { return localStorage.getItem(MY_AREA); } catch { return null; } })();
  const [route, setRoute] = useState<Route>(() => parseHash(location.hash));
  const [myArea, setMy] = useState<string | null>(stored);
  const [firstVisit, setFirst] = useState(!stored && !location.hash.replace(/^#\/?/, ""));
  const [area, setArea] = useState<AreaInfo>(PL);
  const [deltaMeta, setDeltaMeta] = useState<any>(null);
  const [fireMeta, setFireMeta] = useState<any>(null);
  const [rday, setRday] = useState("");
  const areaId = route.area || myArea || "pl";
  const mode = route.params.get("tryb") || "";

  useEffect(() => {
    const on = () => setRoute(parseHash(location.hash));
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  useEffect(() => { get("/api/delta/meta").then(setDeltaMeta).catch(() => setDeltaMeta(null)); }, []);
  useEffect(() => { get("/api/meta").then(setFireMeta).catch(() => setFireMeta(null)); }, []);
  useEffect(() => {
    if (areaId === "pl") { setArea(PL); return; }
    let live = true;
    get(`/api/area/${areaId}`).then((d) => live && setArea({ ...d.area, outline: d.outline })).catch(() => live && setArea(PL));
    return () => { live = false; };
  }, [areaId]);

  const replay = mode ? deltaMeta?.replays?.find((s: any) => s.id === mode) : null;
  useEffect(() => { if (replay && !rday) setRday(replay.days[Math.min(4, replay.days.length - 1)]); if (!replay) setRday(""); }, [replay?.id]);
  const fireReplay = FIRE_REPLAYS.find((r) => r.id === mode) ?? null;
  const scenario = fireReplay ? "" : replay ? (rday ? `${mode}@${rday}` : "") : mode;
  const tp = route.params.get("t") || "";
  const time = useMemo<Time>(() => {
    const today = deltaMeta?.issued || fireMeta?.default_day || new Date().toISOString().slice(0, 10);
    const base = replay && rday ? rday : today;
    const ready = !!(deltaMeta || fireMeta);   // bez metadanych „dziś” to data przeglądarki — nie pobieraj jeszcze danych dnia
    const hist = /^\d{4}-\d{2}-\d{2}$/.test(tp) ? tp : fireReplay ? fireReplay.day : null;
    if (hist) return { kind: "hist", t: hist, h: 0, k: 0, fireDay: hist, incEnd: hist, delta: false, ready: true };
    const hm = tp.match(/^h(\d+)$/);
    if (hm && !mode) return { kind: "h", t: tp, h: +hm[1], k: 0, fireDay: base, incEnd: base, delta: true, ready };
    const k = Math.min(3, +(tp.match(/^d(\d)$/)?.[1] ?? 0));
    return { kind: "d", t: `d${k}`, h: 0, k, fireDay: addDays(base, k), incEnd: base, delta: true, ready };
  }, [tp, mode, rday, replay?.id, fireReplay?.id, deltaMeta?.issued, fireMeta?.default_day, !!(deltaMeta || fireMeta)]);

  const go = useCallback((view: View, opts: { area?: string; params?: Record<string, string | undefined>; keepParams?: boolean } = {}) => {
    const keep: Record<string, string | undefined> = {};
    if (opts.keepParams) route.params.forEach((v, k) => { keep[k] = v; });
    const t = route.params.get("t") || undefined;   // moment na osi czasu idzie za użytkownikiem jak tryb
    const h = buildHash(view, opts.area || areaId, { tryb: mode || undefined, t, ...keep, ...(opts.params || {}) });
    if (h !== location.hash) location.hash = h;
  }, [route, areaId, mode]);
  const setMode = useCallback((m: string) => {
    const keep: Record<string, string | undefined> = {};
    route.params.forEach((v, k) => { if (k !== "rec" && k !== "t") keep[k] = v; });
    const fr = FIRE_REPLAYS.find((r) => r.id === m);
    location.hash = buildHash(route.view === "pulpit" && fr ? "mapa" : route.view, areaId, { ...keep, tryb: m || undefined, t: fr ? fr.day : undefined });
  }, [route, areaId]);
  const setTime = useCallback((t: string) => {
    const keep: Record<string, string | undefined> = {};
    route.params.forEach((v, k) => { keep[k] = v; });
    location.hash = buildHash(route.view, areaId, { ...keep, t: t === "d0" ? undefined : t });
  }, [route, areaId]);
  const setMyArea = useCallback((id: string | null) => {
    try { id ? localStorage.setItem(MY_AREA, id) : localStorage.removeItem(MY_AREA); } catch { /* prywatny tryb */ }
    setMy(id);
  }, []);

  const value = useMemo<Ctx>(() => ({
    view: route.view, extra: route.extra, params: route.params, areaId, area, mode, rday, scenario, deltaMeta, myArea, firstVisit,
    fireMeta, time, setTime, fireReplay,
    go, setMode, setRday, setMyArea, dismissFirst: () => setFirst(false),
  }), [route.view, route.extra, route.params, areaId, area, mode, rday, scenario, deltaMeta, fireMeta, time, fireReplay, myArea, firstVisit, go, setMode, setTime, setMyArea]);
  return <C.Provider value={value}>{children}</C.Provider>;
}

/** Nazwa trybu dla banera i przełącznika. */
export function modeInfo(mode: string, meta: any): { kind: "live" | "exercise" | "replay"; name: string; description?: string } {
  if (!mode) return { kind: "live", name: "Stan rzeczywisty" };
  const ex = meta?.scenarios?.find((s: any) => s.id === mode);
  if (ex) return { kind: "exercise", name: ex.name, description: ex.description };
  const rp = meta?.replays?.find((s: any) => s.id === mode);
  if (rp) return { kind: "replay", name: rp.name, description: rp.description };
  const fr = FIRE_REPLAYS.find((s) => s.id === mode);
  if (fr) return { kind: "replay", name: fr.name, description: fr.description };
  return { kind: "exercise", name: mode };
}
