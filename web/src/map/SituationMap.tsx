import React, { useEffect, useRef, useState } from "react";
import maplibregl from "maplibre-gl";
import { MapboxOverlay } from "@deck.gl/mapbox";
import { areaMaskLayer, areaOutlineLayer, fitArea, useFocusMask } from "../ui";
import type { AreaInfo } from "../context";
import type { Focus } from "./types";
import { BASEMAP, getTheme, useTheme } from "../theme";

/** Jedna instancja MapLibre + nakładka deck.gl dla wszystkich warstw sytuacyjnych. Rastry WMS (ISOK od z12, EFFIS FWI)
 *  jako warstwy MapLibre; zrzut do meldunku (preserveDrawingBuffer); `compact` — bez kontrolek (pulpit, druk). */

const ISOK_WMS = "https://wody.isok.gov.pl/wss/INSPIRE/INSPIRE_NZ_HY_MZPMRP_WMS";
const GFM = "https://geoserver.gfm.eodc.eu/geoserver/gfm/wms?service=WMS&request=GetMap&version=1.3.0&layers=observed_flood_extent&styles=&format=image/png&transparent=true&crs=EPSG:3857&width=256&height=256&bbox={bbox-epsg-3857}";
const EFFIS = "https://maps.effis.emergency.copernicus.eu/effis?service=WMS&request=GetMap&version=1.1.1&layers=mf010.fwi&styles=&format=image/png&transparent=true&srs=EPSG:3857&width=256&height=256&bbox={bbox-epsg-3857}";

export type MapApi = { snapshot: () => string | null; map: () => maplibregl.Map | null };

type Props = Parameters<typeof Inner>[0];

/** Zmiana motywu = nowa instancja mapy z innym podkładem (warstwy WMS dodawane w `load` wracają same). */
export default function SituationMap(p: Props) {
  const theme = useTheme();
  return <Inner key={theme} {...p} />;
}

function Inner({ layers, area, focus, isok = false, effisDay = null, gfmRange = null, compact = false, apiRef, onZoom, tipRef, children }: {
  layers: any[]; area: AreaInfo; focus?: Focus; isok?: boolean; effisDay?: string | null; gfmRange?: string | null; compact?: boolean;
  apiRef?: React.MutableRefObject<MapApi | null>; onZoom?: (z: number) => void; tipRef?: React.RefObject<HTMLDivElement>; children?: React.ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const map = useRef<maplibregl.Map | null>(null);
  const overlay = useRef<MapboxOverlay | null>(null);
  const mask = useFocusMask();
  const [ready, setReady] = useState(false);

  useEffect(() => {
    const m = new maplibregl.Map({ container: ref.current!, style: BASEMAP[getTheme()], center: [19.3, 52.0], zoom: compact ? 5 : 5.6,
      attributionControl: { compact: true }, canvasContextAttributes: { preserveDrawingBuffer: true }, interactive: true });
    if (compact) m.scrollZoom.disable();   // na pulpicie przewijanie strony nie przybliża mapy
    else {
      m.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
      m.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-right");
    }
    const ov = new MapboxOverlay({ interleaved: false, layers: [] });
    m.addControl(ov as any);
    m.on("zoomend", () => onZoom?.(m.getZoom()));
    m.on("load", () => {
      // podgląd stref ISOK na żywo z WMS Wód Polskich (usługa renderuje dopiero od skali ok. 1:50 000)
      m.addSource("isok", { type: "raster", tileSize: 256, minzoom: 12, attribution: "Strefy zagrożenia powodziowego: Wody Polskie / ISOK",
        tiles: [ISOK_WMS + "?SERVICE=WMS&VERSION=1.3.0&REQUEST=GetMap&LAYERS=NZ.Fluvial&STYLES=&CRS=EPSG:3857&BBOX={bbox-epsg-3857}&WIDTH=256&HEIGHT=256&FORMAT=image/png&TRANSPARENT=true"] });
      m.addLayer({ id: "isok", type: "raster", source: "isok", minzoom: 12, layout: { visibility: "none" }, paint: { "raster-opacity": 0.9 } });
      setReady(true);
    });
    if (apiRef) apiRef.current = {
      map: () => map.current,
      // zrzut: podkład MapLibre + kanwa deck.gl (składane w kolejności DOM)
      snapshot: () => {
        const cs = Array.from(ref.current?.querySelectorAll("canvas") || []) as HTMLCanvasElement[];
        if (!cs.length) return null;
        const w = cs[0].width, h = cs[0].height, out = document.createElement("canvas");
        out.width = w; out.height = h;
        const ctx = out.getContext("2d")!;
        try { cs.forEach((c) => ctx.drawImage(c, 0, 0, w, h)); return out.toDataURL("image/png"); } catch { return null; }
      },
    };
    map.current = m; overlay.current = ov;
    if (focusRef.current) m.jumpTo({ center: [focusRef.current.lon, focusRef.current.lat], zoom: focusRef.current.zoom ?? 9 });   // link z kamerą (?ll=) przed utworzeniem mapy
    else if (area.id !== "pl") fitArea(m, area, compact ? 10 : 40);
    return () => { m.remove(); map.current = null; };
  }, []);

  useEffect(() => {
    const m = map.current;
    if (ready && m?.getLayer("isok")) m.setLayoutProperty("isok", "visibility", isok ? "visible" : "none");
  }, [isok, ready]);
  useEffect(() => {
    const m = map.current;
    if (!m || !ready) return;
    if (m.getLayer("effis")) m.removeLayer("effis");
    if (m.getSource("effis")) m.removeSource("effis");
    if (effisDay) {
      m.addSource("effis", { type: "raster", tileSize: 256, tiles: [`${EFFIS}&time=${effisDay}`], attribution: "FWI © EFFIS / Copernicus EMS" });
      const firstSymbol = m.getStyle().layers.find((l) => l.type === "symbol")?.id;
      m.addLayer({ id: "effis", type: "raster", source: "effis", paint: { "raster-opacity": 0.6 } }, firstSymbol);
    }
  }, [effisDay, ready]);
  // zalew z satelity (GFM / Sentinel-1): piksele ~20 m z WMS od przybliżenia 9 (niżej — heksy deck.gl)
  useEffect(() => {
    const m = map.current;
    if (!m || !ready) return;
    if (m.getLayer("gfm")) m.removeLayer("gfm");
    if (m.getSource("gfm")) m.removeSource("gfm");
    if (gfmRange) {
      m.addSource("gfm", { type: "raster", tileSize: 256, minzoom: 9, tiles: [`${GFM}&time=${gfmRange}`],
        attribution: "Zalew obserwowany: © European Union, Copernicus EMS — Global Flood Monitoring" });
      const firstSymbol = m.getStyle().layers.find((l) => l.type === "symbol")?.id;
      m.addLayer({ id: "gfm", type: "raster", source: "gfm", minzoom: 9, paint: { "raster-opacity": 0.9, "raster-hue-rotate": 211 } }, firstSymbol);
    }
  }, [gfmRange, ready]);
  const focusRef = useRef(focus);
  focusRef.current = focus;
  useEffect(() => { if (focus && map.current) map.current.flyTo({ center: [focus.lon, focus.lat], zoom: focus.zoom ?? 9, speed: 1.6 }); }, [focus]);
  const first = useRef(true);
  useEffect(() => {
    if (first.current) { first.current = false; return; }
    if (area.id === "pl") map.current?.flyTo({ center: [19.3, 52.0], zoom: compact ? 5 : 5.6 });
    else fitArea(map.current, area, compact ? 10 : 40);
  }, [area.id]);
  useEffect(() => {
    const ol = areaOutlineLayer(area);
    const mk = compact ? null : areaMaskLayer(area, mask);
    overlay.current?.setProps({ layers: [...(mk ? [mk] : []), ...layers, ...(ol ? [ol] : [])] });
  }, [layers, area, mask]);

  return (
    <div className={`map-wrap${compact ? " compact" : ""}`}>
      <div ref={ref} className="map" />
      <div ref={tipRef} className="map-tip" style={{ display: "none" }} />
      {children}
    </div>
  );
}
