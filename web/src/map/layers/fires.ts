/** Warstwy pożarowe: ryzyko (model), incydenty i obrys zaznaczonego, wykrycia satelitarne, źródła statyczne, stacje FWI,
 *  granice, spalenizny i scenariusz rozprzestrzeniania. Przeniesione z dawnej mapy widoku Pożary. */
import { useEffect, useState } from "react";
import { GeoJsonLayer, ScatterplotLayer } from "@deck.gl/layers";
import { H3HexagonLayer } from "@deck.gl/geo-layers";
import { get, hexToRgb, LC_COLORS, RISK_COLORS, RISK_NAMES, fmt } from "../../api";
import type { Time } from "../../context";
import type { Tip, Pick, Selection } from "../types";

export type FireData = { risk: any[]; incidents: any; hotspots: any; staticSrc: any; weather: any; bounds: Record<string, any>; hull: any };

const addDays = (d: string, n: number) => new Date(Date.parse(d) + n * 864e5).toISOString().slice(0, 10);
export const fwiClass = (fwi: number) => (fwi < 5.2 ? 0 : fwi < 11.2 ? 1 : fwi < 21.3 ? 2 : fwi < 38 ? 3 : 4);

export function useFireData(on: Set<string>, time: Time, windowDays: number, selection: Selection, boundsLevel: string): FireData {
  const [risk, setRisk] = useState<any[]>([]);
  const [incidents, setIncidents] = useState<any>(null);
  const [hotspots, setHotspots] = useState<any>(null);
  const [staticSrc, setStaticSrc] = useState<any>(null);
  const [weather, setWeather] = useState<any>(null);
  const [bounds, setBounds] = useState<Record<string, any>>({});
  const [hull, setHull] = useState<any>(null);
  const day = time.fireDay, end = time.incEnd;
  const start = addDays(end, 1 - windowDays);
  const has = (k: string) => time.ready && on.has(k);
  useEffect(() => {
    if (!has("risk")) return;
    let live = true;
    get(`/api/risk?day=${day}`).then((d) => live && setRisk(d)).catch(() => live && setRisk([]));
    return () => { live = false; };
  }, [day, has("risk")]);
  useEffect(() => {
    if (!has("incidents")) return;
    let live = true;
    get(`/api/incidents?start=${start}&end=${end}`).then((d) => live && setIncidents(d)).catch(() => live && setIncidents(null));
    return () => { live = false; };
  }, [start, end, has("incidents")]);
  useEffect(() => {
    if (!has("hotspots")) return;
    let live = true;
    get(`/api/hotspots?start=${start}&end=${end}&include_static=${has("staticSrc")}`).then((d) => live && setHotspots(d)).catch(() => live && setHotspots(null));
    return () => { live = false; };
  }, [start, end, has("hotspots"), has("staticSrc")]);
  useEffect(() => {
    if (!has("fwi")) return;
    let live = true;
    get(`/api/weather_points?day=${day}`).then((d) => live && setWeather(d)).catch(() => live && setWeather(null));
    return () => { live = false; };
  }, [day, has("fwi")]);
  useEffect(() => { if (has("staticSrc") && !staticSrc) get("/api/static_sources").then(setStaticSrc).catch(() => undefined); }, [has("staticSrc")]);
  useEffect(() => {
    const b = boundsLevel;
    if (b && b !== "none" && !bounds[b]) get(`/api/admin?level=${b}`).then((g) => setBounds((s) => ({ ...s, [b]: g }))).catch(() => undefined);
  }, [boundsLevel]);
  const incId = selection?.type === "incident" ? selection.id : null;
  useEffect(() => {
    if (!incId) { setHull(null); return; }
    get(`/api/incidents/${incId}`).then((d) => setHull(d.incident.hull_geojson)).catch(() => setHull(null));
  }, [incId]);
  return { risk, incidents, hotspots, staticSrc, weather, bounds, hull };
}

/** Granice i ryzyko — pod pozostałymi warstwami. */
export function buildFiresUnder(d: FireData, o: { on: Set<string>; boundsLevel: string; tip: Tip; pick: Pick }) {
  const L: any[] = [];
  const { on, tip, pick } = o;
  if (o.boundsLevel !== "none" && d.bounds[o.boundsLevel]) {
    L.push(new GeoJsonLayer({
      id: "bounds", data: d.bounds[o.boundsLevel], stroked: true, filled: true, pickable: true,
      getFillColor: [0, 0, 0, 0], getLineColor: [200, 205, 215, 110], lineWidthMinPixels: 1,
      onClick: (i: any) => i.object && pick({ type: "admin_unit", id: i.object.properties.id }),
    }));
  }
  if (on.has("risk") && d.risk.length) {
    L.push(new H3HexagonLayer({
      id: "risk", data: d.risk, getHexagon: (c: any) => c.h3, pickable: true, extruded: false, stroked: false,
      getFillColor: (c: any) => hexToRgb(RISK_COLORS[c.c], [0, 35, 95, 140, 185][c.c]),
      updateTriggers: { getFillColor: [d.risk] },
      onClick: (i: any) => i.object && pick({ type: "grid_cell", id: i.object.h3 }),
      onHover: (i: any) => tip(i.object ? `<b>Ryzyko pożaru: ${RISK_NAMES[i.object.c]}</b><br/>P(pożar) ${fmt(i.object.p * 100, 2)}% · FWI ${fmt(i.object.fwi, 1)}` : null, i),
    }));
  }
  return L;
}

export function buildFires(d: FireData, o: { on: Set<string>; selection: Selection; scenario: any; burned: any; tip: Tip; pick: Pick }) {
  const L: any[] = [];
  const { on, tip, pick } = o;
  if (on.has("staticSrc") && d.staticSrc) {
    L.push(new GeoJsonLayer({
      id: "static", data: d.staticSrc, filled: true, stroked: true, pickable: true,
      getFillColor: [152, 135, 239, 90], getLineColor: [152, 135, 239, 220], lineWidthMinPixels: 1,
      onHover: (i: any) => tip(i.object ? `<b>Źródło statyczne</b><br/>${i.object.properties.reason}<br/>${i.object.properties.detections} wykryć, ${i.object.properties.years} lat` : null, i),
    }));
  }
  if (on.has("hotspots") && d.hotspots) {
    L.push(new ScatterplotLayer({
      id: "hotspots", data: d.hotspots.features, getPosition: (f: any) => f.geometry.coordinates,
      getRadius: 190, radiusMinPixels: 1.5, pickable: true,
      getFillColor: (f: any) => (f.properties.is_static ? [152, 135, 239, 200] : [255, 197, 138, 230]),
      onHover: (i: any) => tip(i.object ? `<b>${i.object.properties.source}</b><br/>${i.object.properties.acq_ts.replace("T", " ").slice(0, 16)} UTC<br/>FRP ${fmt(i.object.properties.frp, 1)} MW${i.object.properties.is_static ? "<br/>źródło statyczne" : ""}` : null, i),
    }));
  }
  if (on.has("incidents") && d.incidents) {
    const sid = o.selection?.type === "incident" ? o.selection.id : null;
    L.push(new ScatterplotLayer({
      id: "incidents", data: d.incidents.features, getPosition: (f: any) => f.geometry.coordinates,
      getRadius: (f: any) => 4 + Math.sqrt(f.properties.area_ha || 1) / 2.2, radiusUnits: "pixels",
      radiusMaxPixels: 40, stroked: true, lineWidthMinPixels: 2,
      getFillColor: (f: any) => hexToRgb(LC_COLORS[f.properties.landcover] || "#9c9c9c", 190),
      getLineColor: (f: any) => (sid === String(f.properties.id) ? [76, 141, 255, 255] : [245, 246, 248, 230]),   // jasna obwódka: pożar czytelny na każdym poziomie zagrożenia
      updateTriggers: { getLineColor: [sid] }, pickable: true,
      onClick: (i: any) => i.object && pick({ type: "incident", id: String(i.object.properties.id) }),
      onHover: (i: any) => tip(i.object ? `<b>Pożar: ${i.object.properties.landcover}</b> · ${i.object.properties.severity}<br/>${i.object.properties.start_ts.slice(0, 10)} · ${fmt(i.object.properties.area_ha)} ha${i.object.properties.gmina ? "<br/>gm. " + i.object.properties.gmina : ""}` : null, i),
    }));
  }
  if (d.hull) {
    L.push(new GeoJsonLayer({ id: "hull", data: d.hull, filled: true, stroked: true,
      getFillColor: [255, 197, 138, 60], getLineColor: [255, 197, 138, 255], lineWidthMinPixels: 2 }));
  }
  if (o.burned) {
    L.push(new GeoJsonLayer({ id: "burned", data: { type: "Feature", geometry: o.burned, properties: {} } as any, filled: true, stroked: true,
      getFillColor: [226, 77, 139, 90], getLineColor: [226, 77, 139, 255], lineWidthMinPixels: 1.5 }));
  }
  if (o.scenario) {
    L.push(new GeoJsonLayer({ id: "scenario", data: o.scenario, filled: true, stroked: true,
      getFillColor: (f: any) => [236, 70, 71, f.properties.hours <= 1 ? 70 : f.properties.hours <= 3 ? 45 : 25],
      getLineColor: [236, 70, 71, 230], lineWidthMinPixels: 1.5, getDashArray: [4, 2], pickable: true,
      onHover: (i: any) => tip(i.object ? `<b>Scenariusz +${i.object.properties.hours} h</b><br/>czoło ${fmt(i.object.properties.head_m)} m · ${fmt(i.object.properties.area_ha)} ha<br/>ROS ${i.object.properties.ros_m_min} m/min (paliwo: ${i.object.properties.fuel})` : null, i),
    }));
  }
  if (on.has("fwi") && d.weather) {
    L.push(new ScatterplotLayer({
      id: "wx", data: d.weather.features.filter((f: any) => f.properties.fwi != null),
      getPosition: (f: any) => f.geometry.coordinates, getRadius: 7, radiusUnits: "pixels",
      stroked: true, getLineColor: [239, 239, 239, 255], lineWidthMinPixels: 1.5, pickable: true,
      getFillColor: (f: any) => hexToRgb(RISK_COLORS[fwiClass(f.properties.fwi)], 255),
      onClick: (i: any) => i.object && pick({ type: "weather_point", id: String(i.object.properties.id) }),
      onHover: (i: any) => tip(i.object ? `<b>${i.object.properties.name}</b>${i.object.properties.is_forecast ? " (prognoza)" : ""}<br/>FWI ${fmt(i.object.properties.fwi, 1)} · ISI ${fmt(i.object.properties.isi, 1)}<br/>${fmt(i.object.properties.t_noon, 1)}°C · RH ${fmt(i.object.properties.rh_noon)}% · wiatr ${fmt(i.object.properties.wind_noon)} km/h` : null, i),
    }));
  }
  return L;
}
