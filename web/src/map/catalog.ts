import { useSyncExternalStore } from "react";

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
  { id: "osint", label: "Powietrze, lotnictwo, prąd, śnieg", layers: [
    { id: "airq", label: "Jakość powietrza (stacje GIOŚ)", hint: "indeks ogólny 0–5 i wskaźniki PM10, PM2,5, NO₂, SO₂, O₃; dym z pożaru, wsparcie przy zdarzeniu chemicznym — odczyt stacji, nie pomiar w miejscu zdarzenia; demo: kopia z eksportu dziennego", source: "GIOŚ — Państwowy Monitoring Środowiska" },
    { id: "aircraft", label: "Statki powietrzne (ADS-B)", hint: "wokół środka kadru, od przybliżenia 7, odświeżanie co 60 s; wyróżnione LPR, śmigłowce i typy używane do gaszenia; nisko lecące śmigłowce bywają niewidoczne", source: "ADSB.lol (dane ODbL)" },
    { id: "outages", label: "Wyłączenia prądu (OSD, nieoficjalne)", hint: "awarie (czerwone) i wyłączenia planowane (żółte) PGE i Tauron, teraz + 48 h; jaśniejsze = jeszcze nie trwa; z warstwą Obiekty PSP — ludzie / infrastruktura krytyczna obwiedzione szpitale, DPS i SUW w obszarze; Enea, Energa, Stoen — brak otwartego źródła", source: "mapy wyłączeń PGE Dystrybucja i Tauron Dystrybucja — źródło nieoficjalne, może przestać działać" },
    { id: "snow", label: "Śnieg na dachach (przesiew hal)", hint: "obciążenie śniegiem gruntu z prognozy ECMWF (teraz i maks. 72 h) jako % s_k strefy 1 = 0,7 kN/m² — założenie: najniższa w Polsce, bez zasp; z warstwą Obiekty PSP (ludzie, pożar) hale, centra handlowe i duże magazyny ≥ 50% / ≥ 80% wyróżnione — kontrola dachów; w górach przesiew zawyża", source: "ECMWF IFS open data (CC BY 4.0); norma PN-EN 1991-1-3 (strefa 1 — założenie)" },
  ] },
  { id: "infra", label: "Infrastruktura", layers: [
    { id: "bigareas", label: "Duże obiekty (obrysy)", hint: "jeziora i zbiorniki ≥ 1 km², lotniska, elektrownie, kopalnie, bazy paliw, porty, zakłady Seveso — cały obszar zamiast punktu; mniejsze od progu czytelności jako punkt", source: "OpenStreetMap (© współtwórcy OSM); zakłady Seveso: GIOŚ + teren z OSM" },
    { id: "hotinfra", label: "Zagrożona infrastruktura", hint: "obiekty krytyczne w komórkach z zagrożeniem ≥ wysokie w 72 h; obwódka = poziom", source: "OSM + silnik Delta" },
  ] },
  { id: "objects", label: "Obiekty PSP (cała Polska)", layers: [
    { id: "obj:ludzie", label: "Ludzie — ewakuacja i ratowanie", hint: "szpitale, DPS, szkoły i przedszkola (z liczbą uczniów), hotele, obiekty sakralne, budynki wysokie, zakłady karne, hale", source: "BDOT10k (GUGiK), RSPO/SIO (MEN), OpenStreetMap" },
    { id: "obj:materialy", label: "Materiały niebezpieczne", hint: "zakłady Seveso, stacje paliw i LPG, zbiorniki gazu, paliw i chemikaliów, biogazownie, składowiska", source: "GIOŚ, BDOT10k, OSM" },
    { id: "obj:pozar", label: "Pożar i wybuch", hint: "duże magazyny, silosy, tartaki, farmy PV, elektrownie, stacje WN", source: "BDOT10k, OSM" },
    { id: "obj:dziedzictwo", label: "Zabytki", hint: "drewniane obiekty sakralne i zabytki z rejestru NID", source: "NID (rejestr zabytków), OSM" },
    { id: "obj:krytyczna", label: "Infrastruktura krytyczna", hint: "ujęcia wody, zapory, łączność, lotniska, porty, pogotowie, policja, kopalnie", source: "BDOT10k, OSM" },
    { id: "obj:dostep", label: "Woda i dostęp", hint: "zbiorniki przeciwpożarowe, tunele, mosty", source: "BDOT10k, OSM" },
    { id: "objf:potw", label: "— tylko potwierdzone (≥ 2 źródła)", hint: "filtr warstw obiektów PSP" },
    { id: "objf:kryt3", label: "— tylko krytyczność 3", hint: "filtr warstw obiektów PSP" },
  ] },
  { id: "terrain", label: "Teren i ewidencja", layers: [
    { id: "wody", label: "Wody: rzeki, strumienie, jeziora, stawy", hint: "cała sieć wodna z BDOT10k; duże rzeki i jeziora od skali kraju, stawy i strumienie od przybliżenia 10–11", source: "BDOT10k (GUGiK)" },
    { id: "parcels", label: "Działki ewidencyjne", hint: "granice i numery działek; od przybliżenia 15", source: "Krajowa Integracja Ewidencji Gruntów (GUGiK)" },
    { id: "addresses", label: "Punkty adresowe", hint: "numery porządkowe z PRG; od przybliżenia 16", source: "Krajowa Integracja Numeracji Adresowej (GUGiK)" },
    { id: "egib_bld", label: "Budynki z ewidencji", hint: "obrysy budynków z EGiB; od przybliżenia 16", source: "Krajowa Integracja Ewidencji Gruntów (GUGiK)" },
  ] },
  { id: "forces", label: "Siły i środki", layers: [
    { id: "psp", label: "Jednostki PSP (rejestr)" },
    { id: "osp", label: "OSP KSRG (od przybliżenia)" },
    { id: "remizy", label: "Remizy PSP / OSP (OSM)" },
    { id: "water_pts", label: "Punkty wody i lądowiska (OSM)" },
  ] },
];
export const BOUNDS: [string, string][] = [["woj", "województwa"], ["kppsp", "komendy PSP"], ["nadl", "nadleśnictwa"], ["none", "bez granic"]];

/** Presety warstw: jedno kliknięcie zamiast kilkunastu pól. Granice zostają, filtr zagrożenia ustawia preset. */
export type Preset = { id: string; label: string; layers: string[]; hazard: string; hint: string };
export const PRESETS: Preset[] = [
  { id: "przeglad", label: "Przegląd", hazard: "all", layers: ["hz", "recs", "warn", "bigareas", "hotinfra"], hint: "zagrożenia, zadania, ostrzeżenia, duże obiekty, zagrożone obiekty" },
  { id: "powodz", label: "Powódź", hazard: "flood", layers: ["hz", "recs", "warn", "hydro", "wody", "radar24", "observed", "isok"], hint: "wodowskazy, rzeki i jeziora, opad obserwowany, zalew z satelity, strefy ISOK" },
  { id: "wichura", label: "Wichura i burze", hazard: "wind", layers: ["hz", "recs", "warn", "radar", "hotinfra"], hint: "burze z radaru, ostrzeżenia" },
  { id: "pozary", label: "Pożary", hazard: "wildfire", layers: ["hz", "recs", "risk", "incidents", "hotspots"], hint: "ryzyko z modelu, incydenty, wykrycia satelitarne" },
  { id: "akcje", label: "Akcje i siły", hazard: "all", layers: ["hz", "recs", "warn", "hotinfra", "bigareas"], hint: "akcje na żywo, zagrożenia, zagrożone obiekty i obrysy dużych obiektów — widok dyżurnego komendy; jednostki pokazują się przy otwartym zdarzeniu (tryb akcji) albo w presecie „Siły”" },
  { id: "obiekty", label: "Obiekty PSP", hazard: "all", layers: ["obj:ludzie", "obj:materialy", "obj:pozar", "obj:dziedzictwo", "obj:krytyczna", "obj:dostep", "psp"], hint: "obiekty ważne dla PSP w całej Polsce (BDOT10k, rejestry, OSM) i jednostki PSP" },
  { id: "sily", label: "Siły", hazard: "all", layers: ["hz", "recs", "psp", "osp", "water_pts"], hint: "jednostki PSP i OSP, punkty wody" },
];

/** Domyślnie tylko to, co wymaga decyzji: preset „Przegląd”. Reszta — jednym kliknięciem w preset albo pole. */
export const DEFAULT_LAYERS = PRESETS[0].layers;

/** Który preset odpowiada bieżącym warstwom (bez granic i sektorów infrastruktury) — do podświetlenia. */
export function presetOf(on: Set<string>, hazard: string): string | null {
  const core = [...on].filter((x) => !x.startsWith("bounds:")).sort().join(",");
  return PRESETS.find((p) => p.hazard === hazard && [...p.layers].sort().join(",") === core)?.id ?? null;
}

const KEY = "pozoga.layers.mapa4";   // nowy klucz: lżejszy zestaw domyślny (bez kropek wszystkich jednostek)
/** Zapamiętany zestaw warstw; bez zapisu — zestaw presetu profilu widoku (profile.ts). */
export function loadLayers(def: string[] = DEFAULT_LAYERS): Set<string> {
  try { const v = localStorage.getItem(KEY); if (v) return new Set(JSON.parse(v)); } catch { /* */ }
  return new Set(def);
}
export function saveLayers(on: Set<string>) {
  try { localStorage.setItem(KEY, JSON.stringify([...on])); } catch { /* */ }
}

/** Próg rysowania siatki zagrożeń: domyślnie ≥ wysokie (3); „umiarkowane” na życzenie (2). Wspólny dla mapy i mini-mapy. */
const MKEY = "pozoga.minLevel";
const subs = new Set<() => void>();
let minLevel = (() => { try { return localStorage.getItem(MKEY) === "2" ? 2 : 3; } catch { return 3; } })();
export function setMinLevel(l: number) {
  minLevel = l;
  try { localStorage.setItem(MKEY, String(l)); } catch { /* */ }
  subs.forEach((f) => f());
}
export function useMinLevel(): number {
  return useSyncExternalStore((f) => { subs.add(f); return () => subs.delete(f); }, () => minLevel);
}
