import { useSyncExternalStore } from "react";
import type maplibregl from "maplibre-gl";
import mlcontour from "maplibre-contour";
import type { Theme } from "../theme";
import { BASEMAP } from "../theme";
import { DEM_MAXZOOM, DEM_URL } from "./terrain";

/** Podkład mapy sytuacyjnej i teren. Cztery podkłady:
 *  „Mapa” (CARTO, lekki), „Szczegółowa” (OpenFreeMap: budynki z wysokościami, numery domów, ścieżki),
 *  „Ortofoto” (Geoportal GUGiK, ~5–25 cm; na wierzchu nazwy i numery z OSM), „Teren” (CARTO + cieniowanie z NMT 1 m).
 *  Do każdego: widok 3D (rzeźba z Mapterhorn — w Polsce NMT 1 m GUGiK) i warstwice. Bez kluczy API; kafle idą
 *  z przeglądarki prosto do źródeł, więc demo statyczne działa tak samo jak serwer. */

export type BaseId = "mapa" | "szczeg" | "orto" | "teren";
export const BASES: { id: BaseId; label: string; hint: string }[] = [
  { id: "mapa", label: "Mapa", hint: "lekki podkład (CARTO) — najlepszy pod warstwy zagrożeń" },
  { id: "szczeg", label: "Szczegółowa", hint: "budynki (w 3D z wysokościami), numery domów, ścieżki — OpenStreetMap przez OpenFreeMap" },
  { id: "orto", label: "Ortofoto", hint: "zdjęcia lotnicze GUGiK (Geoportal), od przybliżenia 15 w wysokiej rozdzielczości; nazwy i numery z OSM" },
  { id: "teren", label: "Teren", hint: "rzeźba terenu z Numerycznego Modelu Terenu 1 m (GUGiK) — skarpy, wąwozy, wały" },
];

export type BaseState = { base: BaseId; t3d: boolean; contours: boolean };
const KEY = "pozoga.basemap";
const subs = new Set<() => void>();
let st: BaseState = (() => {
  try {
    const v = JSON.parse(localStorage.getItem(KEY) || "null");
    if (v && BASES.some((b) => b.id === v.base)) return { base: v.base, t3d: !!v.t3d, contours: !!v.contours };
  } catch { /* */ }
  return { base: "mapa", t3d: false, contours: false };
})();
export function setBase(p: Partial<BaseState>) {
  st = { ...st, ...p };
  try { localStorage.setItem(KEY, JSON.stringify(st)); } catch { /* */ }
  subs.forEach((f) => f());
}
export const getBase = () => st;
export function useBasemap(): BaseState {
  return useSyncExternalStore((f) => { subs.add(f); return () => subs.delete(f); }, () => st);
}

// ------------------------------------------------------------------ źródła
export const DEM_ATTR = "Rzeźba terenu: <a href='https://mapterhorn.com/attribution'>Mapterhorn</a> (w Polsce NMT 1 m © GUGiK)";
const GEOPORTAL = "https://mapy.geoportal.gov.pl/wss/service/PZGIK/ORTO/WMS/";
const ORTO = (res: string) => `${GEOPORTAL}${res}?SERVICE=WMS&REQUEST=GetMap&VERSION=1.3.0&LAYERS=Raster&STYLES=&CRS=EPSG:3857&BBOX={bbox-epsg-3857}&WIDTH=512&HEIGHT=512&FORMAT=image/jpeg`;
const ORTO_ATTR = "Ortofotomapa © <a href='https://www.geoportal.gov.pl'>GUGiK</a>";
const OFM = "https://tiles.openfreemap.org/styles/";
const OFM_ATTR = "<a href='https://openfreemap.org'>OpenFreeMap</a> © <a href='https://www.openstreetmap.org/copyright'>współtwórcy OSM</a>";

/** Warstwy ewidencyjne z WMS GUGiK (od przybliżenia, w którym usługa ma sens) — dodawane jak ISOK. */
const KIEG = "https://integracja.gugik.gov.pl/cgi-bin/KrajowaIntegracjaEwidencjiGruntow";
const PRG = "https://mapy.geoportal.gov.pl/wss/ext/KrajowaIntegracjaNumeracjiAdresowej";
const wms = (base: string, layers: string) => `${base}?SERVICE=WMS&REQUEST=GetMap&VERSION=1.3.0&LAYERS=${layers}&STYLES=&CRS=EPSG:3857&BBOX={bbox-epsg-3857}&WIDTH=512&HEIGHT=512&FORMAT=image/png&TRANSPARENT=TRUE`;
export const CADASTRE: Record<string, { url: string; minzoom: number; attr: string; label: string }> = {
  parcels: { url: wms(KIEG, "dzialki,numery_dzialek"), minzoom: 15, attr: "Działki: Krajowa Integracja Ewidencji Gruntów © GUGiK", label: "działki" },
  egib_bld: { url: wms(KIEG, "budynki"), minzoom: 16, attr: "Budynki: Krajowa Integracja Ewidencji Gruntów © GUGiK", label: "budynki z ewidencji" },
  addresses: { url: wms(PRG, "A07_Punkty_adresowe"), minzoom: 16, attr: "Adresy: Krajowa Integracja Numeracji Adresowej © GUGiK", label: "punkty adresowe" },
};

// ------------------------------------------------------------------ DEM i warstwice (jedna instancja na stronę)
let dem: InstanceType<typeof mlcontour.DemSource> | null = null;
export function demSource(ml: typeof maplibregl) {
  if (!dem) {
    dem = new mlcontour.DemSource({ url: DEM_URL, encoding: "terrarium", maxzoom: DEM_MAXZOOM, minzoom: 5, sparse: true, worker: true,
      cacheSize: 120, timeoutMs: 15_000 });
    dem.setupMaplibre(ml);
  }
  return dem;
}

// ------------------------------------------------------------------ style
const cache = new Map<string, Promise<any>>();
const fetchStyle = (url: string) => {
  if (!cache.has(url)) cache.set(url, fetch(url).then((r) => { if (!r.ok) throw new Error(`styl ${r.status}`); return r.json(); })
    .catch((e) => { cache.delete(url); throw e; }));
  return cache.get(url)!.then((s) => JSON.parse(JSON.stringify(s)));
};

const HOUSENUMBER = (dark: boolean) => ({
  id: "housenumber", type: "symbol", source: "openmaptiles", "source-layer": "housenumber", minzoom: 16.5,
  layout: { "text-field": ["get", "housenumber"], "text-font": ["Noto Sans Regular"], "text-size": 10.5 },
  paint: { "text-color": dark ? "#c9c9c9" : "#5d5148", "text-halo-color": dark ? "#1b1b1b" : "#ffffff", "text-halo-width": 1.2 },
});

/** Styl podkładu: URL (CARTO — MapLibre pobiera sam) albo gotowy obiekt (OpenFreeMap / ortofoto). */
export async function buildStyle(base: BaseId, theme: Theme): Promise<string | any> {
  const dark = theme === "dark";
  if (base === "mapa" || base === "teren") return BASEMAP[theme];
  const lib = await fetchStyle(OFM + "liberty");
  if (base === "szczeg") {
    // bez drobnych punktów usług (sklepy, kawiarnie) i strzałek jednokierunkowych — zostają szpitale, szkoły, transport
    lib.layers = lib.layers.filter((l: any) => !/^poi_r(7|20)$|one_way/.test(l.id));
    if (!dark) {
      lib.layers.push(HOUSENUMBER(false));
      lib.sources.openmaptiles.attribution = OFM_ATTR;
      return lib;
    }
    const d = await fetchStyle(OFM + "dark");
    const b3 = lib.layers.find((l: any) => l.id === "building-3d");
    const i = d.layers.findIndex((l: any) => l.type === "symbol");
    d.layers.splice(i, 0, { ...b3, paint: { ...b3.paint, "fill-extrusion-color": "hsl(220,6%,28%)", "fill-extrusion-opacity": 0.85 } });
    d.layers.push(HOUSENUMBER(true));
    d.sources.openmaptiles.attribution = OFM_ATTR;
    return d;
  }
  // ortofoto: zdjęcia GUGiK + z OSM tylko opisy (nazwy, ulice, numery) i granice — z jasną obwódką, czytelne na zdjęciu
  const keep = lib.layers.filter((l: any) => (l.type === "symbol" && !/shield|one_way|poi_r20|poi_r7/.test(l.id)) || l.id.startsWith("boundary"))
    .map((l: any) => l.type !== "symbol" ? l : { ...l, paint: { ...(l.paint || {}), "text-color": "#ffffff", "text-halo-color": "rgba(0,0,0,0.85)", "text-halo-width": 1.4 } });
  return {
    version: 8, glyphs: lib.glyphs, sprite: lib.sprite,
    sources: {
      orto_std: { type: "raster", tiles: [ORTO("StandardResolution")], tileSize: 512, maxzoom: 19, attribution: ORTO_ATTR },
      orto_hi: { type: "raster", tiles: [ORTO("HighResolution")], tileSize: 512, maxzoom: 20, attribution: ORTO_ATTR },
      openmaptiles: { ...lib.sources.openmaptiles, attribution: OFM_ATTR },
    },
    layers: [
      { id: "background", type: "background", paint: { "background-color": "#3a3f36" } },
      { id: "orto_std", type: "raster", source: "orto_std", maxzoom: 15 },
      { id: "orto_hi", type: "raster", source: "orto_hi", minzoom: 15 },
      ...keep, HOUSENUMBER(true),
    ],
  };
}

/** Pierwsza warstwa opisów stylu — pod nią wstawiamy rastry, cieniowanie i warstwice. */
export const firstSymbol = (m: maplibregl.Map) => m.getStyle().layers.find((l) => l.type === "symbol")?.id;

/** Teren na mapie: źródło DEM (zawsze), cieniowanie (podkład „Teren”), warstwice i 3D — wg stanu. Idempotentne. */
export function applyTerrain(m: maplibregl.Map, ml: typeof maplibregl, s: BaseState, theme: Theme) {
  const d = demSource(ml);
  const dark = theme === "dark";
  if (!m.getSource("dem")) {
    m.addSource("dem", { type: "raster-dem", tiles: [d.sharedDemProtocolUrl], tileSize: 512, maxzoom: DEM_MAXZOOM, encoding: "terrarium", attribution: DEM_ATTR });
  }
  if (!m.getSource("dem3d")) {     // osobne źródło dla 3D (MapLibre zaleca nie dzielić z hillshade)
    m.addSource("dem3d", { type: "raster-dem", tiles: [d.sharedDemProtocolUrl], tileSize: 512, maxzoom: DEM_MAXZOOM, encoding: "terrarium" });
  }
  const shade = s.base === "teren" || (s.t3d && s.base !== "orto");
  if (shade && !m.getLayer("hillshade")) {
    m.addLayer({ id: "hillshade", type: "hillshade", source: "dem",
      paint: { "hillshade-exaggeration": s.base === "teren" ? 0.55 : 0.3, "hillshade-shadow-color": dark ? "#000000" : "#473b24",
        "hillshade-highlight-color": dark ? "#5a5a5a" : "#ffffff", "hillshade-accent-color": dark ? "#222222" : "#5a5040" } } as any, firstSymbol(m));
  } else if (!shade && m.getLayer("hillshade")) m.removeLayer("hillshade");

  if (s.contours && !m.getSource("contours")) {
    m.addSource("contours", { type: "vector", maxzoom: 16, tiles: [d.contourProtocolUrl({
      overzoom: 1, elevationKey: "ele", levelKey: "level", contourLayer: "contours",
      // [pomocnicza, zasadnicza] w metrach wg przybliżenia
      thresholds: { 10: [50, 250], 11: [25, 100], 12: [10, 50], 13: [10, 50], 14: [5, 25], 15: [2, 10], 16: [1, 5] },
    })] });
    const ink = s.base === "orto" ? "rgba(255,240,200,0.75)" : dark ? "rgba(220,200,160,0.55)" : "rgba(120,80,30,0.55)";
    const font = (m.getStyle().layers.find((l: any) => l.type === "symbol" && l.layout?.["text-font"]) as any)?.layout["text-font"] ?? ["Noto Sans Regular"];
    m.addLayer({ id: "contour-lines", type: "line", source: "contours", "source-layer": "contours", minzoom: 10,
      paint: { "line-color": ink, "line-width": ["match", ["get", "level"], 1, 1.1, 0.5] } }, firstSymbol(m));
    m.addLayer({ id: "contour-labels", type: "symbol", source: "contours", "source-layer": "contours", minzoom: 12,
      filter: [">", ["get", "level"], 0],
      layout: { "symbol-placement": "line", "text-size": 10, "text-field": ["concat", ["number-format", ["get", "ele"], {}], " m"], "text-font": font },
      paint: { "text-color": s.base === "orto" ? "#fff3d6" : dark ? "#d8c6a0" : "#7a5426", "text-halo-color": s.base === "orto" || dark ? "rgba(0,0,0,0.8)" : "#ffffff", "text-halo-width": 1.2 } });
  } else if (!s.contours && m.getSource("contours")) {
    for (const id of ["contour-labels", "contour-lines"]) if (m.getLayer(id)) m.removeLayer(id);
    m.removeSource("contours");
  }

  const has3d = !!m.getTerrain();
  if (s.t3d && !has3d) {
    m.setTerrain({ source: "dem3d", exaggeration: 1.3 });
    if (m.getPitch() < 30) m.easeTo({ pitch: 60, duration: 900 });
  } else if (!s.t3d && has3d) {
    m.setTerrain(null);
    m.easeTo({ pitch: 0, bearing: 0, duration: 700 });
  }
}

/** Nakładki ewidencyjne (WMS GUGiK) — włączane z panelu warstw. */
export function applyCadastre(m: maplibregl.Map, on: Set<string>) {
  for (const [id, c] of Object.entries(CADASTRE)) {
    const want = on.has(id);
    if (want && !m.getSource(id)) {
      m.addSource(id, { type: "raster", tiles: [c.url], tileSize: 512, minzoom: c.minzoom - 1, attribution: c.attr });
      m.addLayer({ id, type: "raster", source: id, minzoom: c.minzoom, paint: { "raster-opacity": id === "parcels" ? 0.9 : 1 } }, firstSymbol(m));
    } else if (!want && m.getSource(id)) {
      if (m.getLayer(id)) m.removeLayer(id);
      m.removeSource(id);
    }
  }
}
