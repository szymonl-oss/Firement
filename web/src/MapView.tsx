import React, { useEffect, useMemo, useRef, useState } from "react";
import maplibregl from "maplibre-gl";
import { MapboxOverlay } from "@deck.gl/mapbox";
import { GeoJsonLayer, ScatterplotLayer } from "@deck.gl/layers";
import { H3HexagonLayer } from "@deck.gl/geo-layers";
import { get, hexToRgb, LC_COLORS, RISK_COLORS, RISK_NAMES, fmt } from "./api";
import { areaOutlineLayer, fitArea } from "./ui";
import type { AreaInfo } from "./context";

export type Layers = {
  risk: boolean; incidents: boolean; hotspots: boolean; staticSrc: boolean; stations: boolean;
  boundaries: "woj" | "nadl" | "kppsp" | "none"; effis: boolean; weather: boolean;
};
export type Selection = { type: string; id: string; lat?: number; lon?: number } | null;

const STYLE = "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json";

export default function MapView({ day, windowDays, layers, selection, onSelect, scenario, focus, burned, area }: {
  day: string; windowDays: number; layers: Layers; selection: Selection; onSelect: (s: Selection) => void;
  scenario: any | null; burned?: any | null; focus: { lat: number; lon: number; zoom?: number } | null; area?: AreaInfo;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const map = useRef<maplibregl.Map | null>(null);
  const overlay = useRef<MapboxOverlay | null>(null);
  const [risk, setRisk] = useState<any[]>([]);
  const [incidents, setIncidents] = useState<any>(null);
  const [hotspots, setHotspots] = useState<any>(null);
  const [staticSrc, setStaticSrc] = useState<any>(null);
  const [stations, setStations] = useState<any>(null);
  const [bounds, setBounds] = useState<Record<string, any>>({});
  const [weather, setWeather] = useState<any>(null);
  const [hull, setHull] = useState<any>(null);
  const [hover, setHover] = useState<{ x: number; y: number; html: string } | null>(null);
  const [ready, setReady] = useState(false);

  const start = useMemo(() => {
    const d = new Date(day);
    d.setDate(d.getDate() - windowDays + 1);
    return d.toISOString().slice(0, 10);
  }, [day, windowDays]);

  useEffect(() => {
    const m = new maplibregl.Map({ container: ref.current!, style: STYLE, center: [19.3, 52.0], zoom: 5.6,
      attributionControl: { compact: true } });
    m.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    m.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "top-left");
    const ov = new MapboxOverlay({ interleaved: false, layers: [] });
    m.addControl(ov as any);
    m.on("load", () => setReady(true));
    map.current = m;
    overlay.current = ov;
    return () => m.remove();
  }, []);

  // dane zależne od dnia
  useEffect(() => { get(`/api/risk?day=${day}`).then(setRisk).catch(() => setRisk([])); }, [day]);
  useEffect(() => { get(`/api/incidents?start=${start}&end=${day}`).then(setIncidents).catch(() => setIncidents(null)); }, [start, day]);
  useEffect(() => {
    if (layers.hotspots) get(`/api/hotspots?start=${start}&end=${day}&include_static=${layers.staticSrc}`).then(setHotspots);
  }, [start, day, layers.hotspots, layers.staticSrc]);
  useEffect(() => { if (layers.weather) get(`/api/weather_points?day=${day}`).then(setWeather); }, [day, layers.weather]);
  useEffect(() => { if (layers.staticSrc && !staticSrc) get("/api/static_sources").then(setStaticSrc); }, [layers.staticSrc]);
  useEffect(() => { if (layers.stations && !stations) get("/api/stations").then(setStations); }, [layers.stations]);
  useEffect(() => {
    const b = layers.boundaries;
    if (b !== "none" && !bounds[b]) get(`/api/admin?level=${b}`).then((g) => setBounds((s) => ({ ...s, [b]: g })));
  }, [layers.boundaries]);
  useEffect(() => {
    if (selection?.type === "incident") get(`/api/incidents/${selection.id}`).then((d) => setHull(d.incident.hull_geojson)).catch(() => setHull(null));
    else setHull(null);
  }, [selection]);
  useEffect(() => {
    if (focus && map.current) map.current.flyTo({ center: [focus.lon, focus.lat], zoom: focus.zoom ?? 10, speed: 1.6 });
  }, [focus]);
  // obszar pulpitu → kamera (chyba że link prowadzi do konkretnego zdarzenia)
  useEffect(() => { if (area && area.id !== "pl" && !focus) fitArea(map.current, area); }, [area?.id]);

  // EFFIS FWI jako warstwa rastrowa WMS
  useEffect(() => {
    const m = map.current;
    if (!m || !ready) return;
    if (m.getLayer("effis")) m.removeLayer("effis");
    if (m.getSource("effis")) m.removeSource("effis");
    if (layers.effis) {
      m.addSource("effis", {
        type: "raster", tileSize: 256,
        tiles: [`https://maps.effis.emergency.copernicus.eu/effis?service=WMS&request=GetMap&version=1.1.1&layers=mf010.fwi&styles=&format=image/png&transparent=true&srs=EPSG:3857&width=256&height=256&bbox={bbox-epsg-3857}&time=${day}`],
        attribution: "FWI © EFFIS / Copernicus EMS",
      });
      const firstSymbol = m.getStyle().layers.find((l) => l.type === "symbol")?.id;
      m.addLayer({ id: "effis", type: "raster", source: "effis", paint: { "raster-opacity": 0.6 } }, firstSymbol);
    }
  }, [layers.effis, day, ready]);

  const deckLayers = useMemo(() => {
    const L: any[] = [];
    if (layers.boundaries !== "none" && bounds[layers.boundaries]) {
      L.push(new GeoJsonLayer({
        id: "bounds", data: bounds[layers.boundaries], stroked: true, filled: true, pickable: true,
        getFillColor: [0, 0, 0, 0], getLineColor: [200, 205, 215, 110], lineWidthMinPixels: 1,
        onClick: (i: any) => i.object && onSelect({ type: "admin_unit", id: i.object.properties.id }),
      }));
    }
    if (layers.risk && risk.length) {
      L.push(new H3HexagonLayer({
        id: "risk", data: risk, getHexagon: (d: any) => d.h3, pickable: true, extruded: false, stroked: false,
        getFillColor: (d: any) => hexToRgb(RISK_COLORS[d.c], d.c === 0 ? 40 : 90 + d.c * 30),
        updateTriggers: { getFillColor: [risk] },
        onClick: (i: any) => i.object && onSelect({ type: "grid_cell", id: i.object.h3 }),
        onHover: (i: any) => setHover(i.object ? { x: i.x, y: i.y, html:
          `<b>Ryzyko: ${RISK_NAMES[i.object.c]}</b><br/>P(pożar) ${fmt(i.object.p * 100, 2)}% · FWI ${fmt(i.object.fwi, 1)}` } : null),
      }));
    }
    if (layers.staticSrc && staticSrc) {
      L.push(new GeoJsonLayer({
        id: "static", data: staticSrc, filled: true, stroked: true, pickable: true,
        getFillColor: [152, 135, 239, 90], getLineColor: [152, 135, 239, 220], lineWidthMinPixels: 1,
        onHover: (i: any) => setHover(i.object ? { x: i.x, y: i.y, html:
          `<b>Źródło statyczne</b><br/>${i.object.properties.reason}<br/>${i.object.properties.detections} wykryć, ${i.object.properties.years} lat` } : null),
      }));
    }
    if (layers.stations && stations) {
      L.push(new ScatterplotLayer({
        id: "stations", data: stations.features, getPosition: (f: any) => f.geometry.coordinates,
        getRadius: (f: any) => (f.properties.kind === "PSP" ? 5 : 2.5), radiusUnits: "pixels",
        getFillColor: (f: any) => (f.properties.kind === "PSP" ? [51, 140, 237, 255] : [51, 140, 237, 150]),
        stroked: true, getLineColor: [17, 19, 23, 255], lineWidthMinPixels: 1, pickable: true,
        onClick: (i: any) => i.object && onSelect({ type: "fire_station", id: String(i.object.properties.id) }),
        onHover: (i: any) => setHover(i.object ? { x: i.x, y: i.y, html:
          `<b>${i.object.properties.name || "Remiza"}</b><br/>${i.object.properties.kind}` } : null),
      }));
    }
    if (layers.hotspots && hotspots) {
      L.push(new ScatterplotLayer({
        id: "hotspots", data: hotspots.features, getPosition: (f: any) => f.geometry.coordinates,
        getRadius: 190, radiusMinPixels: 1.5, pickable: true,
        getFillColor: (f: any) => (f.properties.is_static ? [152, 135, 239, 200] : [255, 197, 138, 230]),
        onHover: (i: any) => setHover(i.object ? { x: i.x, y: i.y, html:
          `<b>${i.object.properties.source}</b><br/>${i.object.properties.acq_ts.replace("T", " ").slice(0, 16)} UTC<br/>FRP ${fmt(i.object.properties.frp, 1)} MW${i.object.properties.is_static ? "<br/>źródło statyczne" : ""}` } : null),
      }));
    }
    if (layers.incidents && incidents) {
      L.push(new ScatterplotLayer({
        id: "incidents", data: incidents.features, getPosition: (f: any) => f.geometry.coordinates,
        getRadius: (f: any) => 4 + Math.sqrt(f.properties.area_ha || 1) / 2.2, radiusUnits: "pixels",
        radiusMaxPixels: 40, stroked: true, lineWidthMinPixels: 2,
        getFillColor: (f: any) => hexToRgb(LC_COLORS[f.properties.landcover] || "#9c9c9c", 190),
        getLineColor: (f: any) => (selection?.type === "incident" && selection.id === String(f.properties.id)
          ? [255, 255, 255, 255] : [17, 19, 23, 255]),
        updateTriggers: { getLineColor: [selection] }, pickable: true,
        onClick: (i: any) => i.object && onSelect({ type: "incident", id: String(i.object.properties.id) }),
        onHover: (i: any) => setHover(i.object ? { x: i.x, y: i.y, html:
          `<b>${i.object.properties.landcover}</b> · ${i.object.properties.severity}<br/>${i.object.properties.start_ts.slice(0, 10)} · ${fmt(i.object.properties.area_ha)} ha${i.object.properties.gmina ? "<br/>gm. " + i.object.properties.gmina : ""}` } : null),
      }));
    }
    if (hull) {
      L.push(new GeoJsonLayer({ id: "hull", data: hull, filled: true, stroked: true,
        getFillColor: [255, 197, 138, 60], getLineColor: [255, 197, 138, 255], lineWidthMinPixels: 2 }));
    }
    if (burned) {
      L.push(new GeoJsonLayer({ id: "burned", data: { type: "Feature", geometry: burned, properties: {} } as any, filled: true, stroked: true,
        getFillColor: [226, 77, 139, 90], getLineColor: [226, 77, 139, 255], lineWidthMinPixels: 1.5 }));
    }
    if (scenario) {
      L.push(new GeoJsonLayer({ id: "scenario", data: scenario, filled: true, stroked: true,
        getFillColor: (f: any) => [236, 70, 71, f.properties.hours <= 1 ? 70 : f.properties.hours <= 3 ? 45 : 25],
        getLineColor: [236, 70, 71, 230], lineWidthMinPixels: 1.5, getDashArray: [4, 2], pickable: true,
        onHover: (i: any) => setHover(i.object ? { x: i.x, y: i.y, html:
          `<b>Scenariusz +${i.object.properties.hours} h</b><br/>czoło ${fmt(i.object.properties.head_m)} m · ${fmt(i.object.properties.area_ha)} ha<br/>ROS ${i.object.properties.ros_m_min} m/min (paliwo: ${i.object.properties.fuel})` } : null),
      }));
    }
    if (layers.weather && weather) {
      L.push(new ScatterplotLayer({
        id: "wx", data: weather.features.filter((f: any) => f.properties.fwi != null),
        getPosition: (f: any) => f.geometry.coordinates, getRadius: 7, radiusUnits: "pixels",
        stroked: true, getLineColor: [239, 239, 239, 255], lineWidthMinPixels: 1.5, pickable: true,
        getFillColor: (f: any) => hexToRgb(RISK_COLORS[fwiClass(f.properties.fwi)], 255),
        onClick: (i: any) => i.object && onSelect({ type: "weather_point", id: String(i.object.properties.id) }),
        onHover: (i: any) => setHover(i.object ? { x: i.x, y: i.y, html:
          `<b>${i.object.properties.name}</b>${i.object.properties.is_forecast ? " (prognoza)" : ""}<br/>FWI ${fmt(i.object.properties.fwi, 1)} · ISI ${fmt(i.object.properties.isi, 1)}<br/>${fmt(i.object.properties.t_noon, 1)}°C · RH ${fmt(i.object.properties.rh_noon)}% · wiatr ${fmt(i.object.properties.wind_noon)} km/h` } : null),
      }));
    }
    const ol = area ? areaOutlineLayer(area) : null;
    if (ol) L.push(ol);
    return L;
  }, [layers, risk, incidents, hotspots, staticSrc, stations, bounds, weather, hull, scenario, burned, selection, area]);

  useEffect(() => { overlay.current?.setProps({ layers: deckLayers }); }, [deckLayers]);

  return (
    <div className="map-wrap">
      <div ref={ref} className="map" />
      {hover && <div className="map-tip" style={{ left: hover.x + 12, top: hover.y + 12 }} dangerouslySetInnerHTML={{ __html: hover.html }} />}
    </div>
  );
}

function fwiClass(fwi: number): number {
  return fwi < 5.2 ? 0 : fwi < 11.2 ? 1 : fwi < 21.3 ? 2 : fwi < 38 ? 3 : 4;
}
