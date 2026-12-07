import React, { useEffect, useRef, useState } from "react";
import maplibregl from "maplibre-gl";
import { MapboxOverlay } from "@deck.gl/mapbox";
import { areaMaskLayer, areaOutlineLayer, fitArea, useFocusMask } from "../ui";
import type { AreaInfo } from "../context";
import type { Focus } from "./types";
import { BASEMAP, getTheme, useTheme } from "../theme";
import { applyCadastre, applyHydro, applyTerrain, buildStyle, useBasemap, type BaseId } from "./basemap";

/** Jedna instancja MapLibre + nakładka deck.gl dla wszystkich warstw sytuacyjnych. Rastry WMS (ISOK od z12, EFFIS FWI)
 *  jako warstwy MapLibre; zrzut do meldunku (preserveDrawingBuffer); `compact` — bez kontrolek (pulpit, druk). */

const ISOK_WMS = "https://wody.isok.gov.pl/wss/INSPIRE/INSPIRE_NZ_HY_MZPMRP_WMS";
const GFM = "https://geoserver.gfm.eodc.eu/geoserver/gfm/wms?service=WMS&request=GetMap&version=1.3.0&layers=observed_flood_extent&styles=&format=image/png&transparent=true&crs=EPSG:3857&width=256&height=256&bbox={bbox-epsg-3857}";
const EFFIS = "https://maps.effis.emergency.copernicus.eu/effis?service=WMS&request=GetMap&version=1.1.1&layers=mf010.fwi&styles=&format=image/png&transparent=true&srs=EPSG:3857&width=256&height=256&bbox={bbox-epsg-3857}";

export type MapApi = { snapshot: () => string | null; map: () => maplibregl.Map | null };

type Props = Parameters<typeof Inner>[0];

/** Zmiana motywu albo podkładu = nowa instancja mapy (warstwy WMS dodawane w `load` wracają same, kamera też). */
export default function SituationMap(p: Props) {
  const theme = useTheme();
  const bm = useBasemap();
  const base = p.compact ? "mapa" : bm.base;
  return <Inner key={`${theme}:${base}`} base={base} {...p} />;
}

/** Kamera przy przebudowie mapy (zmiana podkładu / motywu): zapis przy odmontowaniu, odczyt przy montażu tuż po nim. */
let lastView: { at: number; area: string; center: [number, number]; zoom: number; pitch: number; bearing: number } | null = null;

function Inner({ layers, area, focus, isok = false, effisDay = null, gfmRange = null, compact = false, apiRef, onZoom, tipRef, children,
  base = "mapa", cadastre = [], hydro = false, onContext }: {
  layers: any[]; area: AreaInfo; focus?: Focus; isok?: boolean; effisDay?: string | null; gfmRange?: string | null; compact?: boolean;
  apiRef?: React.MutableRefObject<MapApi | null>; onZoom?: (z: number) => void; tipRef?: React.RefObject<HTMLDivElement>; children?: React.ReactNode;
  base?: BaseId; cadastre?: string[]; hydro?: boolean; onContext?: (lon: number, lat: number) => void;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const map = useRef<maplibregl.Map | null>(null);
  const overlay = useRef<MapboxOverlay | null>(null);
  const mask = useFocusMask();
  const bm = useBasemap();
  const theme = getTheme();
  const [ready, setReady] = useState(false);
  const [styleErr, setStyleErr] = useState<string | null>(null);
  const ctxRef = useRef(onContext);
  ctxRef.current = onContext;
  const focusRef = useRef(focus);
  focusRef.current = focus;
  const areaIdRef = useRef(area.id);
  areaIdRef.current = area.id;
  // najnowsze warstwy / obszar / maska — nakładka deck.gl powstaje asynchronicznie (po buildStyle), więc w chwili jej
  // utworzenia musi dostać bieżący stan, a nie pustą listę (inaczej po zmianie podkładu / motywu znikały wszystkie punkty)
  const layersRef = useRef(layers);
  layersRef.current = layers;
  const areaRef = useRef(area);
  areaRef.current = area;
  const maskRef = useRef(mask);
  maskRef.current = mask;
  const [ovReady, setOvReady] = useState(false);
  // warstwa użyta przez poprzednią instancję deck.gl (sprzed przebudowy mapy) jest już sfinalizowana — nowa nakładka
  // dostaje jej kopię z tymi samymi właściwościami (ta sama instancja dałaby „deck.gl: assertion failed”)
  const clones = useRef(new WeakMap<object, any>());
  const composeLayers = () => {
    const a = areaRef.current;
    const ol = areaOutlineLayer(a);
    const mk = compact ? null : areaMaskLayer(a, maskRef.current);
    const own = (layersRef.current as any[]).flat(Infinity).filter(Boolean).map((l: any) => {
      if (!l.lifecycle || l.lifecycle === "Awaiting state" || l.lifecycle === "Initialized" || l.lifecycle.startsWith("Matched")) return l;
      let c = clones.current.get(l);
      if (!c) { c = l.clone({}); clones.current.set(l, c); }
      return c;
    });
    return [...(mk ? [mk] : []), ...own, ...(ol ? [ol] : [])];
  };

  useEffect(() => {
    let alive = true;
    let m: maplibregl.Map | null = null;
    const restore = !compact && lastView && Date.now() - lastView.at < 3000 && lastView.area === area.id ? lastView : null;
    buildStyle(base, theme).catch((e) => { setStyleErr(String(e.message || e)); return BASEMAP[theme]; }).then((style) => {
      if (!alive) return;
      m = new maplibregl.Map({ container: ref.current!, style, center: restore?.center ?? [19.3, 52.0], zoom: restore?.zoom ?? (compact ? 5 : 5.6),
        pitch: restore?.pitch ?? 0, bearing: restore?.bearing ?? 0, maxPitch: 75,
        attributionControl: { compact: true }, canvasContextAttributes: { preserveDrawingBuffer: true }, interactive: true });
      // brak kafla / źródła (np. bez sieci poza zapisaną okolicą) — ostrzeżenie zamiast błędu konsoli; mapa działa dalej
      m.on("error", (e: any) => { if (!navigator.onLine || e?.sourceId || e?.tile) console.warn("mapa:", e?.error?.message || e?.error || e); else console.error(e?.error || e); });
      if (compact) { m.scrollZoom.disable(); m.dragRotate.disable(); m.touchZoomRotate.disableRotation(); }   // na pulpicie przewijanie strony nie przybliża mapy
      else {
        m.addControl(new maplibregl.NavigationControl({ showCompass: true, visualizePitch: true }), "top-right");
        m.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-right");
      }
      const ov = new MapboxOverlay({ interleaved: false, layers: composeLayers() });
      m.addControl(ov as any);
      m.on("zoomend", () => onZoom?.(m!.getZoom()));
      if (!compact) {
        m.on("contextmenu", (e) => { e.preventDefault(); ctxRef.current?.(e.lngLat.lng, e.lngLat.lat); });
        // telefon: przytrzymanie palca ~0,6 s = „co tu jest?”
        let lp: number | undefined;
        const clear = () => { window.clearTimeout(lp); lp = undefined; };
        m.on("touchstart", (e) => { clear(); if (e.points.length === 1) { const ll = e.lngLat; lp = window.setTimeout(() => ctxRef.current?.(ll.lng, ll.lat), 600); } });
        for (const ev of ["touchend", "touchcancel", "touchmove", "movestart"] as const) m.on(ev, clear);
      }
      m.on("load", () => {
        // podgląd stref ISOK na żywo z WMS Wód Polskich (usługa renderuje dopiero od skali ok. 1:50 000)
        m!.addSource("isok", { type: "raster", tileSize: 256, minzoom: 12, attribution: "Strefy zagrożenia powodziowego: Wody Polskie / ISOK",
          tiles: [ISOK_WMS + "?SERVICE=WMS&VERSION=1.3.0&REQUEST=GetMap&LAYERS=NZ.Fluvial&STYLES=&CRS=EPSG:3857&BBOX={bbox-epsg-3857}&WIDTH=256&HEIGHT=256&FORMAT=image/png&TRANSPARENT=true"] });
        m!.addLayer({ id: "isok", type: "raster", source: "isok", minzoom: 12, layout: { visibility: "none" }, paint: { "raster-opacity": 0.9 } });
        setReady(true);
      });
      map.current = m; overlay.current = ov;
      setOvReady(true);
      // do testów E2E (Playwright) i diagnostyki
      ((window as any).__pozogaOverlays ||= {})[compact ? "mini" : "main"] = ov;
      if (!compact) (window as any).__pozogaMap = m;
      if (restore) { /* kamera z poprzedniej instancji */ }
      else if (focusRef.current) m.jumpTo({ center: [focusRef.current.lon, focusRef.current.lat], zoom: focusRef.current.zoom ?? 9 });   // link z kamerą (?ll=) przed utworzeniem mapy
      else if (area.id !== "pl") fitArea(m, area, compact ? 10 : 40);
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
    return () => {
      alive = false;
      if (m && !compact) { const c = m.getCenter(); lastView = { at: Date.now(), area: areaIdRef.current, center: [c.lng, c.lat], zoom: m.getZoom(), pitch: m.getPitch(), bearing: m.getBearing() }; }
      m?.remove(); map.current = null; overlay.current = null;
    };
  }, []);   // eslint-disable-line react-hooks/exhaustive-deps
  // teren (DEM, cieniowanie, warstwice, 3D) i nakładki ewidencyjne — bez przebudowy mapy
  useEffect(() => {
    const m = map.current;
    if (!m || !ready || compact) return;
    applyTerrain(m, maplibregl, { ...bm, base }, theme);
  }, [ready, bm.t3d, bm.contours]);   // eslint-disable-line react-hooks/exhaustive-deps
  const cadKey = cadastre.join(",");
  useEffect(() => {
    const m = map.current;
    if (!m || !ready || compact) return;
    applyCadastre(m, new Set(cadastre));
  }, [ready, cadKey]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {    // sieć wodna BDOT10k (kafle wektorowe)
    const m = map.current;
    if (!m || !ready || compact) return;
    applyHydro(m, maplibregl, hydro, theme, base);
  }, [ready, hydro]);   // eslint-disable-line react-hooks/exhaustive-deps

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
  useEffect(() => { if (focus && map.current) map.current.flyTo({ center: [focus.lon, focus.lat], zoom: focus.zoom ?? 9, speed: 1.6,
    ...(focus.pad ? { offset: [((focus.pad.left || 0) - (focus.pad.right || 0)) / 2, ((focus.pad.top || 0) - (focus.pad.bottom || 0)) / 2] as [number, number] } : {}) }); }, [focus]);
  const first = useRef(true);
  useEffect(() => {
    if (first.current) { first.current = false; return; }
    if (area.id === "pl") map.current?.flyTo({ center: [19.3, 52.0], zoom: compact ? 5 : 5.6 });
    else fitArea(map.current, area, compact ? 10 : 40);
  }, [area.id]);
  useEffect(() => {
    if (ovReady) overlay.current?.setProps({ layers: composeLayers() });
  }, [layers, area, mask, ovReady]);   // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className={`map-wrap${compact ? " compact" : ""}`}>
      <div ref={ref} className="map" />
      <div ref={tipRef} className="map-tip" style={{ display: "none" }} />
      {styleErr && <div className="map-note small">Podkład niedostępny ({styleErr}) — pokazuję zwykłą mapę.</div>}
      {children}
    </div>
  );
}
