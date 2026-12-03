/** Burze z radaru IMGW: komórki ≥ 45 dBZ (kolor: ≥ 55 dBZ = wysokie) i przewidywana trasa 0–60 min (linia do +60). */
import { useEffect, useState } from "react";
import { PathLayer, ScatterplotLayer, TextLayer } from "@deck.gl/layers";
import { get, RISK_COLORS } from "../../api";
import type { Tip } from "../types";

const rgb = (hex: string, a: number): [number, number, number, number] =>
  [parseInt(hex.slice(1, 3), 16), parseInt(hex.slice(3, 5), 16), parseInt(hex.slice(5, 7), 16), a];

export function useRadar(on: boolean, live: boolean) {
  const [d, setD] = useState<any>(null);
  useEffect(() => {
    if (!on || !live) { setD(null); return; }
    let alive = true;
    const load = () => get("/api/delta/radar").then((x) => alive && setD(x)).catch(() => alive && setD(null));
    load();
    const t = setInterval(load, 5 * 60_000);
    return () => { alive = false; clearInterval(t); };
  }, [on, live]);
  return d;
}

export function buildRadar(d: any, o: { on: boolean; tip: Tip }) {
  if (!o.on || !d?.cells?.length) return [];
  const stale = d.stale;
  const col = (c: any) => stale ? [139, 147, 161, 160] as any : rgb(RISK_COLORS[c.dbz_max >= (d.thresholds?.core_dbz ?? 55) ? 4 : 3], 220);
  const path = (c: any) => c.track.filter((p: any) => p[0] <= 60).map((p: any) => [p[2], p[1]]);
  const tipOf = (c: any) => `<b>${c.dbz_max >= 55 ? "Silna burza, możliwy grad" : "Komórka burzowa"}</b><br/>`
    + `radar IMGW ${new Date(d.ts).toLocaleTimeString("pl-PL", { hour: "2-digit", minute: "2-digit" })} · ${Math.round(c.dbz_max)} dBZ · ${Math.round(c.area_km2)} km²<br/>`
    + `opad do ~${Math.round(c.rain_mmh)} mm/h · ` + (c.speed_kmh >= 5 ? `ruch ${Math.round(c.speed_kmh)} km/h (linia = położenie za 60 min)` : "prawie stacjonarna")
    + (stale ? `<br/><b>skan nieaktualny (${d.age_min} min)</b>` : "");
  return [
    new PathLayer({ id: "radar-track", data: d.cells.filter((c: any) => c.speed_kmh >= 5), getPath: path, widthUnits: "pixels",
      getWidth: 2, getColor: [245, 246, 248, stale ? 90 : 200], pickable: false }),
    new ScatterplotLayer({ id: "radar-end", data: d.cells.filter((c: any) => c.speed_kmh >= 5),
      getPosition: (c: any) => path(c).at(-1), radiusUnits: "pixels", getRadius: 3, getFillColor: [245, 246, 248, stale ? 90 : 220] }),
    new ScatterplotLayer({ id: "radar-cells", data: d.cells, getPosition: (c: any) => [c.lon, c.lat], radiusUnits: "meters",
      getRadius: (c: any) => Math.max(2500, Math.sqrt(c.area_km2 / Math.PI) * 1000), radiusMinPixels: 5, getFillColor: col,
      stroked: true, getLineColor: [17, 19, 23, 230], lineWidthMinPixels: 1.5, pickable: true,
      onHover: (i: any) => o.tip(i.object ? tipOf(i.object) : null, i) }),
    new TextLayer({ id: "radar-lbl", data: d.cells.filter((c: any) => c.speed_kmh >= 5), getPosition: (c: any) => path(c).at(-1),
      getText: () => "+60", getSize: 11, getColor: [245, 246, 248, 230], getPixelOffset: [12, 0], fontWeight: 600,
      outlineWidth: 2, outlineColor: [17, 19, 23, 255], fontSettings: { sdf: true } }),
  ];
}
