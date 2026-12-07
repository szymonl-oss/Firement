/** Obciążenie śniegiem (etap Y5): prognoza ECMWF IFS (ekwiwalent wodny × 9,81 → kN/m² na gruncie), teraz i maksimum
 *  0–72 h na siatce 0,25°, porównane z s_k strefy 1 = 0,7 kN/m² (PN-EN 1991-1-3 NA) — **założenie**: najniższa wartość
 *  w Polsce, bez zasp przy attykach i uskokach. Przesiew hal (handlowe, magazyny, hale sportowe) z obiektów PSP już
 *  wczytanych w kadrze: ≥ 50% / ≥ 80% s_k → „kontrola dachów”. W górach s_k jest wyższe — tam przesiew zawyża. */
import { useEffect, useState } from "react";
import { PolygonLayer, ScatterplotLayer } from "@deck.gl/layers";
import { get } from "../../api";
import type { Tip } from "../types";
import type { ObjRow } from "./objectsRows";

export type SnowData = { zrodlo: string; bieg: string | null; pobrano?: string; sk: number; sk_opis?: string; lat0: number; lon0: number;
  d: number; nlat: number; nlon: number; now: number[]; max: number[]; tmax: number[]; powod?: string };
export const SNOW_HALLS: Record<string, string> = { centrum_handlowe: "centrum handlowe", duzy_magazyn: "duży magazyn", hala_stadion: "hala / stadion" };
export const SNOW_WARN = 0.5, SNOW_HIGH = 0.8;

let cache: Promise<SnowData | null> | null = null, cacheT = 0;
export function loadSnow(): Promise<SnowData | null> {
  if (!cache || Date.now() - cacheT > 30 * 60_000) {
    cacheT = Date.now();
    cache = get("/api/osint/snow").then((d: any) => (d?.max?.length ? d as SnowData : null)).catch(() => { cache = null; return null; });
  }
  return cache;
}

export function useSnow(on: boolean) {
  const [d, setD] = useState<SnowData | null | undefined>(undefined);
  useEffect(() => { if (!on) return; let a = true; loadSnow().then((x) => a && setD(x)); return () => { a = false; }; }, [on]);
  return on ? d : undefined;
}

/** Wartości w najbliższym węźle siatki (kN/m²) albo null poza siatką. */
export function snowAt(d: SnowData | null | undefined, lat: number, lon: number) {
  if (!d) return null;
  const j = Math.round((d.lat0 - lat) / d.d), i = Math.round((lon - d.lon0) / d.d);
  if (j < 0 || i < 0 || j >= d.nlat || i >= d.nlon) return null;
  const k = j * d.nlon + i;
  return { now: d.now[k] / 100, max: d.max[k] / 100, tmax: d.tmax[k], ratio: d.max[k] / 100 / d.sk };
}
const kn = (x: number) => x.toFixed(2).replace(".", ",");
export const snowWhen = (d: SnowData, h: number) => d.bieg ? new Date(Date.parse(d.bieg) + h * 3.6e6).toLocaleString("pl-PL",
  { weekday: "short", day: "numeric", month: "numeric", hour: "2-digit", minute: "2-digit" }) : `+${h} h`;
export const snowText = (d: SnowData, v: NonNullable<ReturnType<typeof snowAt>>) =>
  `teraz ${kn(v.now)} kN/m², maks. 72 h ${kn(v.max)} kN/m² (${snowWhen(d, v.tmax)}) = ${Math.round(v.ratio * 100)}% s_k strefy 1`;

export function hallsAtRisk(d: SnowData | null | undefined, rows: ObjRow[]) {
  if (!d) return [];
  return rows.filter((r) => SNOW_HALLS[r.kind]).map((r) => ({ r, v: snowAt(d, r.lat, r.lon)! }))
    .filter((x) => x.v && x.v.ratio >= SNOW_WARN).sort((a, b) => b.v.ratio - a.v.ratio);
}

const COL = (r: number): [number, number, number, number] => r >= SNOW_HIGH ? [229, 57, 53, 120] : r >= SNOW_WARN ? [255, 143, 0, 105] : [100, 181, 246, 70];
export function buildSnow(d: SnowData | null | undefined, o: { on: boolean; tip: Tip; halls: ReturnType<typeof hallsAtRisk> }) {
  if (!o.on || !d) return [];
  const cells: { poly: [number, number][]; k: number; r: number }[] = [];
  const h = d.d / 2;
  for (let j = 0; j < d.nlat; j++) for (let i = 0; i < d.nlon; i++) {
    const k = j * d.nlon + i, r = d.max[k] / 100 / d.sk;
    if (r < 0.25) continue;
    const la = d.lat0 - j * d.d, lo = d.lon0 + i * d.d;
    cells.push({ k, r, poly: [[lo - h, la - h], [lo + h, la - h], [lo + h, la + h], [lo - h, la + h]] });
  }
  const tipCell = (c: typeof cells[number]) => {
    const v = { now: d.now[c.k] / 100, max: d.max[c.k] / 100, tmax: d.tmax[c.k], ratio: c.r };
    return `<b>Śnieg na gruncie (ECMWF)</b><br/>${snowText(d, v)}<br/><span style="opacity:.75">założenie: s_k = ${kn(d.sk)} kN/m² (strefa 1, najniższa w Polsce; w górach wyższa), bez zasp; średnia komórki ~25 km</span>`;
  };
  return [
    new PolygonLayer({ id: "snow", data: cells, getPolygon: (c: any) => c.poly, getFillColor: (c: any) => COL(c.r), stroked: false, pickable: true,
      onHover: (i: any) => o.tip(i.object ? tipCell(i.object) : null, i) }),
    new ScatterplotLayer({ id: "snow-halls", data: o.halls, getPosition: (x: any) => [x.r.lon, x.r.lat], radiusUnits: "pixels", getRadius: 8,
      getFillColor: (x: any) => COL(x.v.ratio).slice(0, 3).concat(235) as any, stroked: true, getLineColor: [17, 19, 23, 255], lineWidthMinPixels: 1.5, pickable: true,
      onHover: (i: any) => o.tip(i.object ? `<b>Kontrola dachu: ${SNOW_HALLS[i.object.r.kind]}</b>${i.object.r.name ? ` — ${i.object.r.name}` : ""}<br/>${snowText(d, i.object.v)}`
        + `${i.object.r.areaM2 ? `<br/>powierzchnia zabudowy ${Math.round(i.object.r.areaM2).toLocaleString("pl-PL")} m²` : ""}<br/><span style="opacity:.75">przesiew — założenie: strefa 1, bez zasp; sprawdź strefę i projekt budynku</span>` : null, i) }),
  ];
}
