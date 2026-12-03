/** Opad obserwowany z ostatnich 1 / 3 / 6 / 24 h: radar IMGW (klatki CMAX, Z–R Marshall–Palmer) × współczynnik kalibracji
 *  do posterunków telemetrycznych IMGW (pary godzinowe z 72 h), przy posterunkach skorygowany ich pomiarem; do tego punkty
 *  posterunków z sumą. Tylko stan rzeczywisty — radar i telemetria IMGW nie mają publicznego archiwum. */
import { useEffect, useState } from "react";
import { H3HexagonLayer } from "@deck.gl/geo-layers";
import { ScatterplotLayer } from "@deck.gl/layers";
import { get, fmt } from "../../api";
import type { Tip, Pick } from "../types";

export type RainCal = { factor: number; pairs: number; stations?: number; calibrated: boolean; method?: string;
  mae_before?: number; mae_after?: number };
export type RadarAccum = { hours: number; from: string | null; to: string | null; hours_covered: number; max_mm: number;
  calibration: RainCal; cells: { h3: string; mm: number }[]; gauges?: { id: string; name: string; lat: number; lon: number; mm: number }[];
  telemetry_at?: string | null };

/** Rampa porządkowa (fiolet — odróżniona od niebieskiej szansy zagrożenia i cyjanu zalewu), jasne = więcej opadu.
 *  Walidacja: tło #0b0c0e, ordinal — PASS (monotoniczna jasność, odstępy ≥ 0,06, kontrast skrajny 2,43:1). */
export const RAIN_COLORS = ["#5a3aa8", "#7552d0", "#9479e2", "#b6a2ef", "#ddd2fb"];
/** Przedziały zależne od okna (mm): krótsze okno — niższe progi koloru. */
export const RAIN_BINS_H: Record<number, number[]> = { 1: [0.5, 2, 5, 10, 20], 3: [1, 3, 8, 15, 30], 6: [1, 4, 10, 20, 35], 24: [1, 5, 10, 20, 40] };
export const RAIN_HOURS = [1, 3, 6, 24];
export const RAIN_BINS = RAIN_BINS_H[24];
const binOf = (mm: number, bins: number[]) => bins.filter((b) => mm >= b).length - 1;
const rgb = (hex: string): [number, number, number] => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)) as any;

export function useRadarAccum(on: boolean, live: boolean, hours = 24) {
  const [d, setD] = useState<RadarAccum | null>(null);
  useEffect(() => {
    if (!on || !live) { setD(null); return; }
    let alive = true;
    const load = () => get(`/api/delta/radar/accum?hours=${hours}`).then((x) => alive && setD(x)).catch(() => alive && setD(null));
    load();
    const t = setInterval(load, 10 * 60_000);
    return () => { alive = false; clearInterval(t); };
  }, [on, live, hours]);
  return d;
}

export const hhmm = (s?: string | null) => s ? new Date(s).toLocaleString("pl-PL", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "—";

export function calText(c?: RainCal | null): string {
  if (!c?.calibrated) return "radar niekalibrowany (za mało mokrych par z posterunkami)";
  return `skalibrowany do ${c.stations ?? "?"} posterunków (×${String(c.factor).replace(".", ",")}`
    + (c.mae_before != null ? `, błąd godzinowy ${fmt(c.mae_before)} → ${fmt(c.mae_after)} mm` : "") + ")";
}

export function buildRadarAccum(d: RadarAccum | null, o: { on: boolean; tip: Tip; pick: Pick }) {
  if (!o.on || !d) return [];
  const bins = RAIN_BINS_H[d.hours] || RAIN_BINS;
  const data = (d.cells || []).filter((c) => c.mm >= bins[0]);
  const gauges = (d.gauges || []).filter((g) => g.mm >= bins[0]);
  const span = `${hhmm(d.from)} – ${hhmm(d.to)}`;
  return [
    new H3HexagonLayer({
      id: "radar24", data, getHexagon: (c: any) => c.h3, extruded: false, filled: true, stroked: false, pickable: true,
      getFillColor: (c: any) => [...rgb(RAIN_COLORS[binOf(c.mm, bins)]), 170] as any,
      updateTriggers: { getFillColor: [d.hours] },
      onHover: (i: any) => o.tip(i.object ? `<b>Opad obserwowany (${d.hours} h): ${fmt(i.object.mm)} mm</b><br/>`
        + `<span class="muted">${span} · ${calText(d.calibration)}</span>` : null, i),
      onClick: (i: any) => i.object && o.pick({ type: "cell", id: i.object.h3 }),
    }),
    new ScatterplotLayer({
      id: "rain-gauges", data: gauges, getPosition: (g: any) => [g.lon, g.lat], radiusUnits: "pixels", getRadius: 5,
      getFillColor: (g: any) => [...rgb(RAIN_COLORS[binOf(g.mm, bins)]), 255] as any, stroked: true,
      getLineColor: [245, 246, 248, 230], lineWidthMinPixels: 1.5, pickable: true,
      updateTriggers: { getFillColor: [d.hours] },
      onHover: (i: any) => o.tip(i.object ? `<b>Posterunek ${i.object.name}: ${fmt(i.object.mm)} mm / ${d.hours} h</b><br/>`
        + `<span class="muted">pomiar telemetryczny IMGW (sumy 10-min)</span>` : null, i),
    }),
  ];
}
