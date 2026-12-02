/** Katalog warstw jednej mapy sytuacyjnej i zestawy dla zakładek. Warstwa = identyfikator w zbiorze `on`;
 *  infrastruktura: `infra:{rodzaj}`, granice: `bounds:{poziom}` (jedna naraz). */
import { DEFAULT_ON } from "../Infra";

export type Preset = "zagrozenia" | "pozary" | "infra";

export type LayerDef = { id: string; label: string; hint?: string; source?: string };
export type Group = { id: string; label: string; layers: LayerDef[] };

export const GROUPS: Group[] = [
  { id: "hazards", label: "Zagrożenia", layers: [
    { id: "hz", label: "Poziom zagrożenia (siatka)", hint: "najwyższy poziom w komórce ~36 km² w wybranym momencie", source: "silnik Delta: prognozy, wodowskazy, ostrzeżenia IMGW, ISOK" },
    { id: "recs", label: "Rekomendacje", hint: "numer = priorytet", source: "silnik Delta" },
  ] },
  { id: "water", label: "Ostrzeżenia i wody", layers: [
    { id: "warn", label: "Ostrzeżenia IMGW", source: "IMGW-PIB" },
    { id: "hydro", label: "Wodowskazy", hint: "kolor = stan względem ostrzegawczego / alarmowego", source: "IMGW-PIB" },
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
  { id: "forces", label: "Siły i środki", layers: [
    { id: "psp", label: "Jednostki PSP (rejestr)" },
    { id: "osp", label: "OSP KSRG (od przybliżenia)" },
    { id: "remizy", label: "Remizy PSP / OSP (OSM)" },
    { id: "water_pts", label: "Punkty wody i lądowiska (OSM)" },
  ] },
];
export const BOUNDS: [string, string][] = [["woj", "województwa"], ["kppsp", "komendy PSP"], ["nadl", "nadleśnictwa"], ["none", "bez granic"]];

export const PRESETS: Record<Preset, string[]> = {
  zagrozenia: ["hz", "warn", "hydro", "psp", "recs"],
  pozary: ["risk", "incidents", "bounds:woj"],
  infra: ["hz", ...DEFAULT_ON.map((k) => `infra:${k}`)],
};
export const PRESET_LABEL: Record<Preset, string> = { zagrozenia: "Zagrożenia", pozary: "Pożary", infra: "Infrastruktura" };

const KEY = (p: Preset) => `pozoga.layers.${p}`;
export function loadLayers(p: Preset): Set<string> {
  try { const v = localStorage.getItem(KEY(p)); if (v) return new Set(JSON.parse(v)); } catch { /* */ }
  return new Set(PRESETS[p]);
}
export function saveLayers(p: Preset, on: Set<string>) {
  try { localStorage.setItem(KEY(p), JSON.stringify([...on])); } catch { /* */ }
}
