/** Jakość powietrza GIOŚ (etap Y3): indeks ogólny na stacjach PMŚ, kolor wg skali GIOŚ 0–5. Odczyt stacji, nie pomiar
 *  w miejscu zdarzenia. Serwer: co godzinę; demo: kopia z eksportu dziennego — etykieta czasu danych zawsze widoczna. */
import { useEffect, useState } from "react";
import { ScatterplotLayer, TextLayer } from "@deck.gl/layers";
import { get } from "../../api";
import type { Tip } from "../types";

/** Kolory skali indeksu GIOŚ (bardzo dobry … bardzo zły) — oficjalna legenda serwisu powietrze.gios.gov.pl. */
export const AQ_COLORS = ["#57b108", "#b0dd10", "#ffd911", "#e58100", "#e50000", "#990000"];
export const AQ_POLL: Record<string, string> = { PM10: "PM10", "PM2.5": "PM2,5", NO2: "NO₂", SO2: "SO₂", O3: "O₃" };
export type AqStation = { id: number; name: string; city: string; lat: number; lon: number; idx: number | null; cat: string | null;
  at: string | null; per: Record<string, number> };
export type AqData = { zrodlo: string; pobrano: string; skala: string[]; s: AqStation[] };

const rgb = (hex: string, a = 255): [number, number, number, number] =>
  [parseInt(hex.slice(1, 3), 16), parseInt(hex.slice(3, 5), 16), parseInt(hex.slice(5, 7), 16), a];

export const decodeAirq = (d: any): AqData | null => d?.s ? {
  zrodlo: d.zrodlo, pobrano: d.pobrano, skala: d.skala || [],
  s: d.s.map((r: any[]) => ({ id: r[0], name: r[1], city: r[2], lat: r[3], lon: r[4], idx: r[5], cat: r[6], at: r[7], per: r[8] || {} })),
} : null;

let cache: Promise<AqData | null> | null = null, cacheT = 0;
/** Jedno pobranie na 10 min, wspólne dla mapy i karty wyjazdowej. */
export function loadAirq(): Promise<AqData | null> {
  if (!cache || Date.now() - cacheT > 10 * 60_000) {
    cacheT = Date.now();
    cache = get("/api/osint/airq").then(decodeAirq).catch(() => { cache = null; return null; });
  }
  return cache;
}

export function useAirq(on: boolean) {
  const [d, setD] = useState<AqData | null>(null);
  useEffect(() => {
    if (!on) return;
    let alive = true;
    const load = () => loadAirq().then((x) => alive && setD(x));
    load();
    const t = setInterval(load, 15 * 60_000);
    return () => { alive = false; clearInterval(t); };
  }, [on]);
  return on ? d : null;
}

export const hhmm = (iso: string | null) => iso ? new Date(iso).toLocaleString("pl-PL", { day: "numeric", month: "numeric", hour: "2-digit", minute: "2-digit" }) : "—";
/** Wiek danych w godzinach (od najnowszego odczytu stacji). */
export const airqAgeH = (d: AqData | null) => {
  if (!d?.s.length) return null;
  const t = Math.max(...d.s.map((s) => (s.at ? Date.parse(s.at) : 0)));
  return t ? (Date.now() - t) / 3.6e6 : null;
};
export const perText = (per: Record<string, number>, skala: string[]) =>
  Object.entries(per).map(([k, v]) => `${AQ_POLL[k] || k}: ${skala[v] || v}`).join(", ");

export function buildAirq(d: AqData | null, o: { on: boolean; tip: Tip; zoom: number }) {
  if (!o.on || !d?.s.length) return [];
  const col = (s: AqStation) => (s.idx == null ? [139, 147, 161, 200] as any : rgb(AQ_COLORS[Math.min(5, s.idx)], 235));
  const tipOf = (s: AqStation) => `<b>Jakość powietrza: ${s.cat ?? "brak indeksu ogólnego"}</b><br/>`
    + `stacja GIOŚ ${s.name}${s.city && !s.name.includes(s.city) ? ` (${s.city})` : ""}<br/>`
    + (Object.keys(s.per).length ? `${perText(s.per, d.skala)}<br/>` : "")
    + `dane z ${hhmm(s.at)} · odczyt stacji, nie pomiar w miejscu zdarzenia`;
  const data = [...d.s].sort((a, b) => (a.idx ?? -1) - (b.idx ?? -1));     // gorsze na wierzchu
  return [
    new ScatterplotLayer({ id: "airq", data, getPosition: (s: AqStation) => [s.lon, s.lat], radiusUnits: "pixels",
      getRadius: (s: AqStation) => (s.idx != null && s.idx >= 3 ? 7 : 5), getFillColor: col, stroked: true,
      getLineColor: [17, 19, 23, 230], lineWidthMinPixels: 1.2, pickable: true, onHover: (i: any) => o.tip(i.object ? tipOf(i.object) : null, i) }),
    ...(o.zoom >= 8 ? [new TextLayer({ id: "airq-lbl", data: data.filter((s) => s.idx != null), getPosition: (s: AqStation) => [s.lon, s.lat],
      getText: (s: AqStation) => String(s.idx), getSize: 10, getColor: [17, 19, 23, 255], fontWeight: 700, getPixelOffset: [0, 0],
      fontSettings: { sdf: true }, outlineWidth: 0 })] : []),
  ];
}
