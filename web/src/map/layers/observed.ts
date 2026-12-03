/** Zalew zaobserwowany z satelity (Copernicus GFM, radar Sentinel-1): heksy r6 z powierzchnią zalewu do przybliżenia 9,
 *  dalej piksele z WMS (SituationMap). Dzień obserwacji: stan rzeczywisty — ostatnie okno do dziś; odtworzenie — do dnia
 *  wydania; dzień historyczny — do tego dnia. Ćwiczenia (scenariusze syntetyczne) — bez obserwacji. */
import { useEffect, useState } from "react";
import { H3HexagonLayer } from "@deck.gl/geo-layers";
import { get, fmt } from "../../api";
import type { Tip, Pick } from "../types";

export type Observed = { day: string | null; from?: string; window_days?: number; obs_km2?: number; bld_obs?: number;
  cells: { h3: string; km2: number; bld: number }[] };
/** Cyjan: woda obserwowana — odróżniona od strefy ISOK (niebieski) i od skali pilności (ciepłe barwy). Raster GFM
 *  (różowy w usłudze) jest obracany w odcieniu do tej samej barwy (SituationMap, raster-hue-rotate). */
export const OBS_RGB: [number, number, number] = [44, 199, 232];

export function useObserved(on: boolean, date: string | null | undefined) {
  const [d, setD] = useState<Observed | null>(null);
  useEffect(() => {
    if (!on || date === null) { setD(null); return; }
    let live = true;
    get(date ? `/api/delta/observed?date=${date}` : "/api/delta/observed").then((x) => live && setD(x)).catch(() => live && setD(null));
    return () => { live = false; };
  }, [on, date]);
  return d;
}

export function buildObserved(d: Observed | null, o: { on: boolean; zoom: number; tip: Tip; pick: Pick }) {
  if (!o.on || !d?.cells?.length) return [];
  const data = d.cells.filter((c) => c.km2 >= 0.05 || c.bld >= 1);
  return [new H3HexagonLayer({
    id: "observed", data, getHexagon: (c: any) => c.h3, extruded: false, filled: true, stroked: true, pickable: true,
    visible: o.zoom < 9.5,
    getFillColor: (c: any) => [...OBS_RGB, Math.min(200, 60 + c.km2 * 40)] as any, getLineColor: [...OBS_RGB, 230] as any, lineWidthMinPixels: 1,
    onHover: (i: any) => o.tip(i.object ? `<b>Zalew z satelity (Sentinel-1)</b><br/>${fmt(i.object.km2)} km² w komórce`
      + (i.object.bld >= 1 ? ` · ~${fmt(i.object.bld)} bud.` : "") + `<br/><span class="muted">okno ${d.from} – ${d.day}; przybliż, by zobaczyć piksele</span>` : null, i),
    onClick: (i: any) => i.object && o.pick({ type: "cell", id: i.object.h3 }),
  })];
}
