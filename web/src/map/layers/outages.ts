/** Wyłączenia prądu OSD (etap Y5): awarie i wyłączenia planowane PGE i Tauron, teraz + 48 h. Źródło nieoficjalne (mapy
 *  wyłączeń na stronach operatorów) — etykieta zawsze widoczna. Serwer: harmonogram co 15 min; demo: funkcja Vercel
 *  `/api/osint/outages` (ten sam adres, odpowiedź w CDN 15 min). Enea, Energa, Stoen: brak otwartego źródła.
 *  Przy włączonej warstwie „Obiekty PSP — ludzie / infrastruktura krytyczna” podpowiedź wymienia szpitale, DPS i SUW
 *  w obszarze wyłączenia (tylko obiekty już wczytane w kadrze). */
import { useEffect, useState } from "react";
import { PolygonLayer, ScatterplotLayer } from "@deck.gl/layers";
import type { Tip } from "../types";
import type { ObjRow } from "./objectsRows";

export type Outage = { src: string; id: string; k: "awaria" | "planowane"; s: string | null; e: string | null; d: string;
  lat: number; lon: number; poly: [number, number][] | null; gm: string };
export type OutData = { zrodlo: string; pobrano: string | null; okno_h?: number; op: Record<string, string>; o: Outage[]; powod?: string };

export const OUT_COLORS: Record<Outage["k"], [number, number, number]> = { awaria: [229, 57, 53], planowane: [255, 179, 0] };
/** Obiekty, przy których brak prądu zmienia działania (zasilanie awaryjne, ewakuacja, woda) — rodzaje z katalogu PSP. */
export const POWER_CRIT: Record<string, string> = { szpital: "szpital", dps: "DPS", placowka_opiekuncza: "placówka opiekuńcza", suw: "SUW (woda)" };

let cache: Promise<OutData | null> | null = null, cacheT = 0;
/** Jedno pobranie na 5 min, wspólne dla mapy i karty wyjazdowej. */
export function loadOutages(): Promise<OutData | null> {
  if (!cache || Date.now() - cacheT > 5 * 60_000) {
    cacheT = Date.now();
    cache = fetch("/api/osint/outages").then((r) => (r.ok ? r.json() : null)).then((d) => (d?.o ? d as OutData : null))
      .catch(() => { cache = null; return null; });
  }
  return cache;
}

export function useOutages(on: boolean) {
  const [d, setD] = useState<OutData | null | undefined>(undefined);
  useEffect(() => {
    if (!on) return;
    let alive = true;
    const load = () => loadOutages().then((x) => alive && setD(x));
    load();
    const t = setInterval(load, 10 * 60_000);
    return () => { alive = false; clearInterval(t); };
  }, [on]);
  return on ? d : undefined;
}

export const isNow = (o: Outage, t = Date.now()) => (!o.s || Date.parse(o.s) <= t) && (!o.e || Date.parse(o.e) >= t);
const fmt = (iso: string | null, withDay: boolean) => iso ? new Date(iso).toLocaleString("pl-PL", withDay
  ? { day: "numeric", month: "numeric", hour: "2-digit", minute: "2-digit" } : { hour: "2-digit", minute: "2-digit" }) : "?";
/** „7.12 09:15–15:15” albo „7.12 22:00 – 8.12 06:00”. */
export const outWhen = (o: Outage) => {
  const sameDay = o.s && o.e && new Date(o.s).toDateString() === new Date(o.e).toDateString();
  return `${fmt(o.s, true)}${sameDay ? `–${fmt(o.e, false)}` : ` – ${fmt(o.e, true)}`}`;
};
export const outLabel = (o: Outage) => (o.k === "awaria" ? "Awaria prądu" : "Wyłączenie planowane");

/** Punkt w wielokącie (promień parzystości; współrzędne [lon, lat]). */
export function inPoly(lon: number, lat: number, poly: [number, number][]) {
  let ins = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, yi] = poly[i], [xj, yj] = poly[j];
    if ((yi > lat) !== (yj > lat) && lon < ((xj - xi) * (lat - yi)) / (yj - yi) + xi) ins = !ins;
  }
  return ins;
}

/** Obiekty krytyczne (POWER_CRIT) w obszarze każdego wyłączenia z wielokątem — z wierszy obiektów już wczytanych. */
export function critInside(d: OutData | null | undefined, rows: ObjRow[]): Map<string, ObjRow[]> {
  const out = new Map<string, ObjRow[]>();
  const crit = rows.filter((r) => POWER_CRIT[r.kind]);
  if (!d || !crit.length) return out;
  for (const o of d.o) {
    if (!o.poly) continue;
    let w = 180, e = -180, s = 90, n = -90;
    for (const [x, y] of o.poly) { w = Math.min(w, x); e = Math.max(e, x); s = Math.min(s, y); n = Math.max(n, y); }
    const hit = crit.filter((r) => r.lon >= w && r.lon <= e && r.lat >= s && r.lat <= n && inPoly(r.lon, r.lat, o.poly!));
    if (hit.length) out.set(o.id, hit);
  }
  return out;
}

export function outTip(o: Outage, crit?: ObjRow[]) {
  const c = crit?.length ? `<br/><b>W obszarze:</b> ${crit.slice(0, 4).map((r) => `${POWER_CRIT[r.kind]}${r.name ? ` ${r.name}` : ""}`).join("; ")}${crit.length > 4 ? ` i ${crit.length - 4} więcej` : ""}` : "";
  return `<b>${outLabel(o)}</b> · ${o.src}${isNow(o) ? " · <b>trwa</b>" : ""}<br/>${outWhen(o)}${o.gm ? ` · ${o.gm}` : ""}`
    + `${o.d ? `<br/>${o.d}` : ""}${c}<br/><span style="opacity:.75">mapa wyłączeń operatora — źródło nieoficjalne; obszar orientacyjny${o.poly ? "" : " (tylko punkt)"}</span>`;
}

export function buildOutages(d: OutData | null | undefined, o: { on: boolean; tip: Tip; crit: Map<string, ObjRow[]> }) {
  if (!o.on || !d?.o.length) return [];
  const t = Date.now();
  const col = (x: Outage, a: number) => [...OUT_COLORS[x.k], isNow(x, t) ? a : Math.round(a * 0.45)] as [number, number, number, number];
  const hov = (i: any) => o.tip(i.object ? outTip(i.object, o.crit.get(i.object.id)) : null, i);
  const polys = d.o.filter((x) => x.poly).sort((a, b) => (a.k === "awaria" ? 1 : 0) - (b.k === "awaria" ? 1 : 0));
  const pts = d.o.filter((x) => !x.poly);
  return [
    new PolygonLayer({ id: "outages", data: polys, getPolygon: (x: Outage) => x.poly!, getFillColor: (x: Outage) => col(x, 90),
      getLineColor: (x: Outage) => col(x, 235), lineWidthMinPixels: 1.5, stroked: true, filled: true, pickable: true, onHover: hov }),
    new ScatterplotLayer({ id: "outages-pt", data: pts, getPosition: (x: Outage) => [x.lon, x.lat], radiusUnits: "pixels", getRadius: 6,
      getFillColor: (x: Outage) => col(x, 220), stroked: true, getLineColor: [17, 19, 23, 230], lineWidthMinPixels: 1.2, pickable: true, onHover: hov }),
    new ScatterplotLayer({ id: "outages-crit", data: [...o.crit.values()].flat(), getPosition: (r: ObjRow) => [r.lon, r.lat], radiusUnits: "pixels",
      getRadius: 9, filled: false, stroked: true, getLineColor: [229, 57, 53, 255], lineWidthMinPixels: 2.5 }),
  ];
}
