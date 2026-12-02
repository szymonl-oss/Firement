import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { get } from "./api";

/** Wspólny kontekst aplikacji: widok, obszar (kraj → województwo → komenda PSP → gmina) i tryb
 *  (stan rzeczywisty / ćwiczenie / odtworzenie). Źródłem prawdy jest adres: #/{widok}/{obszar}?tryb=…
 *  Stare linki (#/delta?rec=, #/infra?obj=, #/raport/{id}, #/incident/{id}) działają jako aliasy. */

export type View = "pulpit" | "zagrozenia" | "pozary" | "infra" | "analityka" | "raport";
export type AreaInfo = { id: string; level: "pl" | "woj" | "kppsp" | "gmi"; name: string; short: string; type?: string | null;
  level_label: string; parents: { id: string; level: string; short: string }[]; bbox: number[]; lat: number; lon: number;
  approx?: boolean; outline?: any };

const VIEWS: View[] = ["pulpit", "zagrozenia", "pozary", "infra", "analityka", "raport"];
const ALIAS: Record<string, View> = { delta: "zagrozenia", mapa: "pozary", incident: "pozary" };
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
  if (v0 === "incident") return { view: "pozary", area: null, params, extra: a0 };
  const view = (VIEWS as string[]).includes(v0) ? (v0 as View) : ALIAS[v0] ?? (v0 ? "pulpit" : "pulpit");
  return { view, area: a0 && /^(pl|woj:|kppsp:|gmi:)/.test(a0) ? a0 : null, params };
}

export function buildHash(view: View, area: string, params?: Record<string, string | undefined>): string {
  const p = Object.entries(params || {}).filter(([, v]) => v).map(([k, v]) => `${k}=${encodeURIComponent(v!)}`).join("&");
  return `#/${view}/${area}${p ? "?" + p : ""}`;
}

type Ctx = {
  view: View; extra?: string; params: URLSearchParams; areaId: string; area: AreaInfo; mode: string; rday: string; scenario: string; deltaMeta: any;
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
  const [rday, setRday] = useState("");
  const areaId = route.area || myArea || "pl";
  const mode = route.params.get("tryb") || "";

  useEffect(() => {
    const on = () => setRoute(parseHash(location.hash));
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  useEffect(() => { get("/api/delta/meta").then(setDeltaMeta).catch(() => setDeltaMeta(null)); }, []);
  useEffect(() => {
    if (areaId === "pl") { setArea(PL); return; }
    let live = true;
    get(`/api/area/${areaId}`).then((d) => live && setArea({ ...d.area, outline: d.outline })).catch(() => live && setArea(PL));
    return () => { live = false; };
  }, [areaId]);

  const replay = mode ? deltaMeta?.replays?.find((s: any) => s.id === mode) : null;
  useEffect(() => { if (replay && !rday) setRday(replay.days[Math.min(4, replay.days.length - 1)]); if (!replay) setRday(""); }, [replay?.id]);
  const scenario = replay ? (rday ? `${mode}@${rday}` : "") : mode;

  const go = useCallback((view: View, opts: { area?: string; params?: Record<string, string | undefined>; keepParams?: boolean } = {}) => {
    const keep: Record<string, string | undefined> = {};
    if (opts.keepParams) route.params.forEach((v, k) => { keep[k] = v; });
    const h = buildHash(view, opts.area || areaId, { tryb: mode || undefined, ...keep, ...(opts.params || {}) });
    if (h !== location.hash) location.hash = h;
  }, [route, areaId, mode]);
  const setMode = useCallback((m: string) => {
    const keep: Record<string, string | undefined> = {};
    route.params.forEach((v, k) => { if (k !== "rec") keep[k] = v; });
    location.hash = buildHash(route.view, areaId, { ...keep, tryb: m || undefined });
  }, [route, areaId]);
  const setMyArea = useCallback((id: string | null) => {
    try { id ? localStorage.setItem(MY_AREA, id) : localStorage.removeItem(MY_AREA); } catch { /* prywatny tryb */ }
    setMy(id);
  }, []);

  const value = useMemo<Ctx>(() => ({
    view: route.view, extra: route.extra, params: route.params, areaId, area, mode, rday, scenario, deltaMeta, myArea, firstVisit,
    go, setMode, setRday, setMyArea, dismissFirst: () => setFirst(false),
  }), [route.view, route.extra, route.params, areaId, area, mode, rday, scenario, deltaMeta, myArea, firstVisit, go, setMode, setMyArea]);
  return <C.Provider value={value}>{children}</C.Provider>;
}

/** Nazwa trybu dla banera i przełącznika. */
export function modeInfo(mode: string, meta: any): { kind: "live" | "exercise" | "replay"; name: string; description?: string } {
  if (!mode) return { kind: "live", name: "Stan rzeczywisty" };
  const ex = meta?.scenarios?.find((s: any) => s.id === mode);
  if (ex) return { kind: "exercise", name: ex.name, description: ex.description };
  const rp = meta?.replays?.find((s: any) => s.id === mode);
  if (rp) return { kind: "replay", name: rp.name, description: rp.description };
  return { kind: "exercise", name: mode };
}
