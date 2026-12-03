/** Katalog warstw jednej scalonej mapy sytuacyjnej (zagrożenia + pożary + infrastruktura). Warstwa = identyfikator w
 *  zbiorze `on`; pełne sektory infrastruktury: `infra:{rodzaj}`, granice: `bounds:{poziom}` (jedna naraz). */

export type LayerDef = { id: string; label: string; hint?: string; source?: string };
export type Group = { id: string; label: string; layers: LayerDef[] };

export const GROUPS: Group[] = [
  { id: "hazards", label: "Zagrożenia", layers: [
    { id: "hz", label: "Poziom zagrożenia (siatka)", hint: "najwyższy poziom w komórce ~36 km² w wybranym momencie", source: "silnik Delta: prognozy, wodowskazy, ostrzeżenia IMGW, ISOK" },
    { id: "prob", label: "Szansa zagrożenia ≥ umiarkowane", hint: "prawdopodobieństwo z prognozy zespołowej (51 scenariuszy ECMWF) i modelu skutków; tylko stan rzeczywisty", source: "ECMWF IFS ENS (Open-Meteo), model skutków Delta" },
    { id: "recs", label: "Rekomendacje", hint: "numer = priorytet", source: "silnik Delta" },
    { id: "radar", label: "Burze z radaru (0–60 min)", hint: "komórki ≥ 45 dBZ i ich położenie za godzinę (ekstrapolacja ruchu); tylko stan rzeczywisty", source: "IMGW-PIB, kompozyt radarowy POLRAD" },
  ] },
  { id: "water", label: "Ostrzeżenia i wody", layers: [
    { id: "warn", label: "Ostrzeżenia IMGW", source: "IMGW-PIB" },
    { id: "hydro", label: "Wodowskazy", hint: "kolor = stan względem ostrzegawczego / alarmowego", source: "IMGW-PIB" },
    { id: "radar24", label: "Opad obserwowany (radar + posterunki)", hint: "suma 1 / 3 / 6 / 24 h z klatek radaru, skalibrowana do posterunków telemetrycznych; tylko stan rzeczywisty", source: "IMGW-PIB: kompozyt radarowy POLRAD, posterunki telemetryczne" },
    { id: "observed", label: "Zalew z satelity (Sentinel-1)", hint: "woda zaobserwowana radarem w ostatnich ~4 dniach; od przybliżenia 9 — piksele", source: "Copernicus EMS — Global Flood Monitoring" },
    { id: "isok", label: "Strefy zalewowe ISOK (Q 1%)", hint: "po dużym przybliżeniu — obrysy z WMS Wód Polskich", source: "Wody Polskie / ISOK" },
  ] },
  { id: "fires", label: "Pożary", layers: [
    { id: "risk", label: "Ryzyko pożaru (model)", source: "model LightGBM, FWI" },
    { id: "incidents", label: "Incydenty", hint: "wielkość = ślad, kolor = teren", source: "NASA FIRMS" },
    { id: "hotspots", label: "Wykrycia satelitarne", source: "NASA FIRMS" },
    { id: "staticSrc", label: "Źródła statyczne (przemysł)" },
    { id: "fwi", label: "FWI na stacjach IMGW" },
    { id: "effis", label: "FWI EFFIS (Copernicus)", source: "EFFIS" },
  ] },
  { id: "infra", label: "Infrastruktura", layers: [
    { id: "hotinfra", label: "Zagrożona infrastruktura", hint: "obiekty krytyczne w komórkach z zagrożeniem ≥ wysokie w 72 h; obwódka = poziom", source: "OSM + silnik Delta" },
  ] },
  { id: "forces", label: "Siły i środki", layers: [
    { id: "psp", label: "Jednostki PSP (rejestr)" },
    { id: "osp", label: "OSP KSRG (od przybliżenia)" },
    { id: "remizy", label: "Remizy PSP / OSP (OSM)" },
    { id: "water_pts", label: "Punkty wody i lądowiska (OSM)" },
  ] },
];
export const BOUNDS: [string, string][] = [["woj", "województwa"], ["kppsp", "komendy PSP"], ["nadl", "nadleśnictwa"], ["none", "bez granic"]];

/** Domyślnie: wszystko, co wymaga uwagi — zagrożenia, zadania, ostrzeżenia i wody, pożary, zagrożone obiekty, PSP. */
export const DEFAULT_LAYERS = ["hz", "recs", "radar", "warn", "hydro", "observed", "incidents", "hotinfra", "psp"];

const KEY = "pozoga.layers.mapa";
export function loadLayers(): Set<string> {
  try { const v = localStorage.getItem(KEY); if (v) return new Set(JSON.parse(v)); } catch { /* */ }
  return new Set(DEFAULT_LAYERS);
}
export function saveLayers(on: Set<string>) {
  try { localStorage.setItem(KEY, JSON.stringify([...on])); } catch { /* */ }
}
