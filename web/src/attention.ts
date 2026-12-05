import { useEffect, useMemo, useState } from "react";
import { get } from "./api";
import { useApp } from "./context";
import { useLive, type Incident } from "./live/store";
import { useProfile, type ProfileId } from "./profile";

/** Lista „Teraz”: pozycje z serwera (/api/attention — zagrożenia, ostrzeżenia, wodowskazy, gotowość, terminy, źródła)
 *  plus pozycje z bieżącego dziennika akcji (akcje, propozycje AI, zgłoszenia) liczone tu, bo w demo dziennik żyje
 *  w przeglądarce (ćwiczenie). Reguły — te same co w README „Porządek informacji”; każda pozycja niesie powód. */
export type Tier = 1 | 2 | 3;
export type Item = {
  id: string; kind: string; title: string; why: string; tier: Record<ProfileId, Tier>; source: string; at?: string | null;
  link?: { view: string; area?: string; params?: Record<string, string> } | null; lat?: number | null; lon?: number | null;
  level?: number | null; age_min?: number | null;
};
export type Attention = {
  area_id: string; issued: string; checked_at: string; rules_version: number; items: Item[];
  report_up: { id: number; why: string[] }[]; sources?: { counts: Record<string, number>; checked_at: string };
};
export const RULES_VERSION = 1;

const T = (kp: Tier, kw: Tier, kg: Tier, prewencja?: Tier, analityk?: Tier): Record<ProfileId, Tier> =>
  ({ kp, kw, kg, prewencja: prewencja ?? (Math.max(kp, 2) as Tier), analityk: analityk ?? (Math.min(kp, kw) as Tier) });

/** Pilne rodzaje propozycji AI: czekają na decyzję człowieka, a od niej zależy czas dojazdu albo bezpieczeństwo. */
const URGENT_PROPOSALS = new Set(["dysponowanie", "dysponowanie_wg", "przypomnienie", "ewakuacja_strefy"]);

export function inArea(i: { area_id?: string | null; kppsp_id?: string | null; woj_id?: string | null }, areaId: string) {
  return areaId === "pl" || i.area_id === areaId || i.kppsp_id === areaId || i.woj_id === areaId;
}
const mins = (at: string | null | undefined, now: number) => at ? Math.max(0, Math.round((now - Date.parse(at)) / 60000)) : null;

/** Pozycje z dziennika akcji (zasady jak w attention.py: tier dla każdego profilu, powód jawny). */
export function liveItems(live: { incidents: Incident[]; proposals: any[]; calls: any[] }, areaId: string,
                          reportUp: Map<number, string[]>, now = Date.now()): Item[] {
  const out: Item[] = [];
  const open = live.incidents.filter((i) => i.status !== "zakończone" && inArea(i, areaId));
  const incById = new Map(live.incidents.map((i) => [i.id, i]));
  for (const i of open) {
    const up = reportUp.get(i.id);
    const why: string[] = [];
    let kp: Tier = 2;
    if (i.priority === 1) { kp = 1; why.push("priorytet pilny"); }
    if (i.status === "zgłoszone" && !i.units_active) { kp = 1; why.push("zgłoszone, bez zadysponowanych sił"); }
    if (up) why.push(`do zameldowania wyżej: ${up.join(", ")}`);
    const t = up ? T(1, 1, 1, 2, 1) : T(kp, 3, 3, 3, kp);
    out.push({ id: `inc:${i.id}`, kind: "akcja", title: `#${i.id} ${i.title}`,
      why: why.length ? why.join("; ") : `akcja w toku (${i.status}); na szczeblu KW/KG — w zbiorczym liczniku`,
      tier: t, source: "dziennik akcji", at: i.last_log_at || i.updated_at, lat: i.lat, lon: i.lon,
      link: { view: "mapa", area: areaId, params: { op: String(i.id) } } });
  }
  for (const p of live.proposals.filter((p) => p.status === "oczekuje")) {
    const inc = p.incident_id ? incById.get(p.incident_id) : null;
    if (inc && !inArea(inc, areaId)) continue;
    if (!inc && p.area_id && areaId !== "pl" && p.area_id !== areaId && !p.area_id.startsWith(areaId)) continue;
    const wait = mins(p.at, now);
    const urgent = URGENT_PROPOSALS.has(p.kind);
    const up = p.incident_id ? reportUp.has(p.incident_id) : false;
    const t = urgent ? T(1, up ? 1 : 2, up ? 2 : 3, 3, 1) : T((wait ?? 0) > 2 ? 1 : 2, 3, 3, 3, 2);
    out.push({ id: `prop:${p.id}`, kind: "propozycja", title: `AI proponuje: ${p.title}`,
      why: `${urgent ? `pilny rodzaj (${p.kind_label})` : p.kind_label}; czeka na decyzję człowieka${wait != null ? ` od ${wait} min` : ""}`
        + (!urgent && (wait ?? 0) > 2 ? " (ponad 2 min)" : ""),
      tier: t, source: `asystent AI${p.provider ? ` (${p.provider})` : ""}`, at: p.at,
      link: { view: "mapa", area: areaId, params: { panel: "ai", ...(p.incident_id ? { op: String(p.incident_id) } : {}) } } });
  }
  // czynności wykonane przez AI samodzielnie, czekające na potwierdzenie (autonomia „z oknem Cofnij”) — jedna pozycja
  const un = live.proposals.filter((p) => p.awaiting_confirm && (() => {
    const inc = p.incident_id ? incById.get(p.incident_id) : null;
    return inc ? inArea(inc, areaId) : !p.area_id || areaId === "pl" || p.area_id === areaId || p.area_id.startsWith(areaId);
  })());
  if (un.length) {
    const over = un.filter((p) => p.confirm_by && Date.parse(p.confirm_by) < now);
    const ids = [...new Set(un.map((p) => p.incident_id).filter(Boolean))];
    out.push({ id: "ai:unconfirmed", kind: "ai", title: `Niepotwierdzone czynności AI: ${un.length}`,
      why: (over.length ? `po oknie potwierdzenia: ${over.length}; ` : "w oknie potwierdzenia; ") + "AI wykonało je samo — potwierdź albo cofnij"
        + (ids.length ? ` (zdarzenia: ${ids.slice(0, 6).map((i) => `#${i}`).join(", ")})` : ""),
      tier: T(over.length ? 1 : 2, 2, 3, 3, 3), source: "rój agentów AI", at: un[0].at,
      link: { view: "mapa", area: areaId, params: ids.length === 1 ? { op: String(ids[0]) } : { panel: "ai" } } });
  }
  const calls = live.calls.filter((c) => ["nowe", "przydzielone", "w realizacji"].includes(c.status) && inArea(c, areaId));
  const p1 = calls.filter((c) => c.priority === 1 && c.status === "nowe");
  for (const c of p1.slice(0, 5)) {
    out.push({ id: `call:${c.id}`, kind: "zgłoszenie", title: `Zgłoszenie: ${c.text.slice(0, 80)}`,
      why: `priorytet 1 (${c.reason || c.category_label}), nieprzydzielone`, tier: T(1, 3, 3, 3, 2),
      source: "kolejka zgłoszeń", at: c.at, lat: c.lat, lon: c.lon, link: { view: "mapa", area: areaId, params: { panel: "live" } } });
  }
  const rest = calls.length - Math.min(p1.length, 5);
  if (rest > 0) out.push({ id: "calls:rest", kind: "zgłoszenie", title: `Zgłoszenia w kolejce: ${rest}`,
    why: `otwarte zgłoszenia (nowe, przydzielone, w realizacji)${p1.length > 5 ? `, w tym ${p1.length - 5} pilnych poza listą` : ""}`,
    tier: T(p1.length > 5 ? 1 : 2, 3, 3, 3, 2), source: "kolejka zgłoszeń", at: calls[0]?.at,
    link: { view: "mapa", area: areaId, params: { panel: "live" } } });
  return out;
}

export function useAttention(enabled = true) {
  const { areaId, scenario } = useApp();
  const live = useLive();
  const prof = useProfile();
  const [srv, setSrv] = useState<Attention | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  useEffect(() => {
    if (!enabled) return;
    let on = true;
    setErr(null);
    get(`/api/attention?area=${areaId}${scenario ? `&scenario=${scenario}` : ""}`)
      .then((r) => on && setSrv(r)).catch((e) => { if (on) { setSrv(null); setErr(String(e.message || e)); } });
    const t = window.setInterval(() => setTick((x) => x + 1), 120_000);
    return () => { on = false; window.clearInterval(t); };
  }, [areaId, scenario, enabled, tick]);
  return useMemo(() => {
    const ru = new Map((srv?.report_up ?? []).map((r) => [r.id, r.why]));
    const now = Date.now();
    const li = live.available ? liveItems(live, areaId, ru, now) : [];
    const mine = new Set(li.map((x) => x.id));     // ta sama pozycja z serwera i z dziennika (np. „ai:unconfirmed”) — raz
    const all = [...li, ...(srv?.area_id === areaId ? srv.items.filter((x) => !mine.has(x.id)) : [])].map((x) => ({ ...x, t: x.tier[prof.id] ?? 3 }));
    // tier 3 akcji na szczeblu KW/KG — jedna pozycja zbiorcza zamiast listy małych zdarzeń
    const small = all.filter((x) => x.kind === "akcja" && x.t === 3);
    let items = all.filter((x) => !(x.kind === "akcja" && x.t === 3));
    if (small.length) {
      const units = new Set(small.map((x) => live.incidents.find((i) => `inc:${i.id}` === x.id)?.kppsp_id).filter(Boolean));
      items.push({ id: "inc:small", kind: "akcja", title: `${small.length} ${small.length === 1 ? "akcja" : small.length < 5 ? "akcje" : "akcji"} bez meldunku wyżej`
        + (units.size ? ` w ${units.size} ${units.size === 1 ? "komendzie" : "komendach"}` : ""),
        why: "zdarzenia prowadzone na szczeblu komendy; awansują, gdy spełnią warunek „do zameldowania wyżej”",
        tier: T(3, 3, 3), t: 3, source: "dziennik akcji", link: { view: "mapa", area: areaId, params: { panel: "live" } } });
    }
    const key = (x: any) => [x.t, x.level != null ? -x.level : 0, x.kind === "akcja" ? 0 : 1];
    items = items.sort((a, b) => {
      const ka = key(a), kb = key(b);
      for (let i = 0; i < ka.length; i++) if (ka[i] !== kb[i]) return ka[i] - kb[i];
      return 0;
    });
    const by = (t: Tier) => items.filter((x) => x.t === t);
    return { profile: prof, srv, err, items, t1: by(1), t2: by(2), t3: by(3), live: live.available };
  }, [srv, err, live, areaId, prof.id]);
}
