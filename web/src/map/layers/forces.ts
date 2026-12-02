/** Siły i środki: jednostki z rejestru (PSP, OSP KSRG od przybliżenia 8, kolor obwódki = gotowość), remizy z OSM,
 *  punkty wody i lądowiska. */
import { useEffect, useState } from "react";
import { ScatterplotLayer } from "@deck.gl/layers";
import { get } from "../../api";
import { STATUS_RGB, type Unit } from "../../Delta";
import type { Tip, Pick } from "../types";

export function useForceData(on: Set<string>, needUnits: boolean) {
  const [units, setUnits] = useState<Unit[]>([]);
  const [points, setPoints] = useState<any[]>([]);
  const [stations, setStations] = useState<any>(null);
  const reloadUnits = () => get("/api/delta/units").then(setUnits).catch(() => setUnits([]));
  const wantUnits = needUnits || on.has("psp") || on.has("osp");
  useEffect(() => { if (wantUnits && !units.length) reloadUnits(); }, [wantUnits]);
  useEffect(() => { if (on.has("water_pts") && !points.length) get("/api/delta/points").then(setPoints).catch(() => setPoints([])); }, [on.has("water_pts")]);
  useEffect(() => { if (on.has("remizy") && !stations) get("/api/stations").then(setStations).catch(() => undefined); }, [on.has("remizy")]);
  return { units, points, stations, reloadUnits };
}

export function buildForces(d: ReturnType<typeof useForceData>, o: { on: Set<string>; zoom: number; selId?: string; tip: Tip; pick: Pick }) {
  const L: any[] = [];
  const { on, tip, pick } = o;
  if (on.has("water_pts") && d.points.length) {
    L.push(new ScatterplotLayer({
      id: "pts-water", data: d.points, getPosition: (p: any) => [p.lon, p.lat], radiusUnits: "pixels",
      getRadius: (p: any) => (p.kind === "woda" ? 2.5 : 4), pickable: true,
      getFillColor: (p: any) => (p.kind === "woda" ? [51, 140, 237, 200] : [239, 239, 239, 220]),
      onHover: (i: any) => tip(i.object ? `<b>${i.object.kind === "woda" ? "Punkt wody" : "Lądowisko"}</b><br/>${i.object.subkind}${i.object.name ? " · " + i.object.name : ""}` : null, i),
    }));
  }
  if (on.has("remizy") && d.stations) {
    L.push(new ScatterplotLayer({
      id: "stations", data: d.stations.features, getPosition: (f: any) => f.geometry.coordinates,
      getRadius: (f: any) => (f.properties.kind === "PSP" ? 4 : 2), radiusUnits: "pixels",
      getFillColor: [239, 239, 239, 160], stroked: true, getLineColor: [17, 19, 23, 255], lineWidthMinPixels: 1, pickable: true,
      onClick: (i: any) => i.object && pick({ type: "fire_station", id: String(i.object.properties.id) }),
      onHover: (i: any) => tip(i.object ? `<b>${i.object.properties.name || "Remiza"}</b><br/>${i.object.properties.kind} (OSM)` : null, i),
    }));
  }
  const vis = d.units.filter((u: Unit) => (u[2] === "PSP" ? on.has("psp") : on.has("osp") && u[3] && o.zoom >= 8));
  if (vis.length) {
    L.push(new ScatterplotLayer({
      id: "units", data: vis, getPosition: (u: Unit) => [u[6], u[5]], radiusUnits: "pixels",
      getRadius: (u: Unit) => (u[2] === "PSP" ? (o.zoom < 7 ? 2.5 : o.zoom < 9 ? 3.8 : 5) : 3), stroked: true, lineWidthMinPixels: 1.5, pickable: true,   // przy oddaleniu siły nie zasłaniają zagrożeń
      getFillColor: (u: Unit) => (u[0] === o.selId ? [255, 255, 255, 255] : u[4] === "wyłączona" ? [90, 90, 90, 220] : u[2] === "PSP" ? [76, 141, 255, o.zoom < 7 ? 190 : 255] : [76, 141, 255, 150]),
      getLineColor: (u: Unit) => (u[4] === "gotowa" ? [17, 19, 23, 255] : [...STATUS_RGB[u[4]], 255]),
      getLineWidth: (u: Unit) => (u[4] === "gotowa" ? 1 : 2.5), lineWidthUnits: "pixels",
      updateTriggers: { getFillColor: [vis, o.selId, o.zoom < 7], getLineColor: [vis], getRadius: [o.zoom < 7, o.zoom < 9] },
      onClick: (i: any) => i.object && pick({ type: "unit", id: i.object[0] }),
      onHover: (i: any) => tip(i.object ? `<b>${i.object[1]}</b><br/>${i.object[2]}${i.object[2] === "OSP" && i.object[3] ? " (KSRG)" : ""} · ${i.object[4]}<br/>` +
        Object.entries(i.object[7]).map(([t, n]) => `${t}×${n}`).join(" ") : null, i),
    }));
  }
  return L;
}
