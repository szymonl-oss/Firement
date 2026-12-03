/** Opad z radaru IMGW zsumowany z ostatnich 24 h (klatki CMAX co 10 min, Z–R Marshall–Palmer, kalibracja do posterunków
 *  opadowych IMGW, gdy jest ≥ 30 par). Tylko stan rzeczywisty — radar IMGW nie ma publicznego archiwum. */
import { useEffect, useState } from "react";
import { H3HexagonLayer } from "@deck.gl/geo-layers";
import { get, fmt } from "../../api";
import type { Tip, Pick } from "../types";

export type RadarAccum = { hours: number; from: string | null; to: string | null; hours_covered: number; max_mm: number;
  calibration: { factor: number; pairs: number; calibrated: boolean }; cells: { h3: string; mm: number }[] };

/** Rampa porządkowa (fiolet — odróżniona od niebieskiej szansy zagrożenia i cyjanu zalewu), jasne = więcej opadu.
 *  Walidacja: tło #0b0c0e, ordinal — PASS (monotoniczna jasność, odstępy ≥ 0,06, kontrast skrajny 2,43:1). */
export const RAIN_COLORS = ["#5a3aa8", "#7552d0", "#9479e2", "#b6a2ef", "#ddd2fb"];
export const RAIN_BINS = [1, 5, 10, 20, 40];
const rainBin = (mm: number) => RAIN_BINS.filter((b) => mm >= b).length - 1;
const rgb = (hex: string): [number, number, number] => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)) as any;

export function useRadarAccum(on: boolean, live: boolean) {
  const [d, setD] = useState<RadarAccum | null>(null);
  useEffect(() => {
    if (!on || !live) { setD(null); return; }
    let alive = true;
    const load = () => get("/api/delta/radar/accum?hours=24").then((x) => alive && setD(x)).catch(() => alive && setD(null));
    load();
    const t = setInterval(load, 10 * 60_000);
    return () => { alive = false; clearInterval(t); };
  }, [on, live]);
  return d;
}

export const hhmm = (s?: string | null) => s ? new Date(s).toLocaleString("pl-PL", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" }) : "—";

export function buildRadarAccum(d: RadarAccum | null, o: { on: boolean; tip: Tip; pick: Pick }) {
  if (!o.on || !d?.cells?.length) return [];
  const data = d.cells.filter((c) => c.mm >= RAIN_BINS[0]);
  const cal = d.calibration?.calibrated ? `skalibrowany do posterunków IMGW (×${d.calibration.factor}, ${d.calibration.pairs} par)` : "niekalibrowany (za mało par z posterunkami)";
  return [new H3HexagonLayer({
    id: "radar24", data, getHexagon: (c: any) => c.h3, extruded: false, filled: true, stroked: false, pickable: true,
    getFillColor: (c: any) => [...rgb(RAIN_COLORS[rainBin(c.mm)]), 170] as any,
    onHover: (i: any) => o.tip(i.object ? `<b>Opad z radaru (24 h): ${fmt(i.object.mm)} mm</b><br/>`
      + `<span class="muted">${hhmm(d.from)} – ${hhmm(d.to)} · radar ${cal}</span>` : null, i),
    onClick: (i: any) => i.object && o.pick({ type: "cell", id: i.object.h3 }),
  })];
}
