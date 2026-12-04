/** Słownik PSP i wielkość zdarzenia (lustro backend/pozoga/psp_dict.py — ten sam plik słownika, te same progi).
 *  Używa go karta zdarzenia (podpowiedzi) i odtwarzacz ćwiczenia (bez serwera). */
import DICT from "./data/psp_slownik.json";

export const PSP = DICT as unknown as {
  zrodlo: string; kategorie: Record<string, string>; af_typy: Record<string, string>;
  wielkosc: Record<"P" | "MZ", Record<string, string>>; pozar_lasu_typy: Record<string, string>;
  podrodzaje: Record<"P" | "MZ", Record<string, string>>; rodzaje_mz: Record<string, string>; obiekty: Record<string, string>;
  obiekty_teren: string[]; przyczyny: Record<"P" | "MZ", Record<string, string>>; dzialania: Record<string, string>;
  dzialania_mdr: string[]; sprzet: Record<string, string>; miejsce: Record<string, string>; flagi: Record<string, string>;
  un: Record<string, string>;
  rodzaje_live: Record<string, { category: string; subtype?: string; mz_types?: string[]; flags?: string[]; object_code?: string }>;
};

export type SizeBy = { param: string; value: number; level: string; text: string };
export type Size = { class: string; level: string; label: string; why: string; by: SizeBy[] };
export type Ewid = { category: string | null; subtype: string | null; mz_types: string[]; af_type: string | null; flags: string[];
  params: Record<string, any>; auto: Record<string, any>; size: Size | null; label: string };

const SHORT: Record<string, string> = { S: "Ś", GLK: "GlK" };
const P_ORDER = ["M", "S", "D", "BD"];
const MZ_ORDER = ["M", "L", "S", "D", "GLK"];
const fmt = (v: number) => (v >= 10 || v === Math.trunc(v) ? Math.round(v).toLocaleString("pl-PL").replace(/ /g, " ") : v.toFixed(1).replace(".", ","));
const band = (v: number, edges: number[]) => { for (let i = 0; i < edges.length; i++) if (v <= edges[i]) return i; return edges.length; };
const num = (x: any): number | null => (x == null || x === "" || isNaN(Number(x)) ? null : Number(x));

const P_CRIT: [string, number[], string, string[]][] = [
  ["area_m2", [70, 300, 1000], "m² spalonej powierzchni", ["do 70", "71–300", "301–1000", "powyżej 1000"]],
  ["volume_m3", [350, 1500, 5000], "m³ spalonej kubatury", ["do 350", "351–1500", "1501–5000", "powyżej 5000"]],
  ["area_ha", [1, 10, 100], "ha lasu / upraw / traw", ["do 1", "powyżej 1 do 10", "powyżej 10 do 100", "powyżej 100"]],
];
const STREAMS: [number[], Forms, string[]] = [[4, 12, 36], ["prąd gaśniczy jednocześnie", "prądy gaśnicze jednocześnie", "prądów gaśniczych jednocześnie"], ["do 4", "5–12", "13–36", "powyżej 36"]];
type Forms = [string, string, string];
/** Odmiana po liczebniku (lustro psp_dict.plural): 1 ofiara, 2–4 ofiary, 5 ofiar. */
export const plural = (n: number, f: Forms) => (n !== Math.trunc(n) ? f[1] : n === 1 ? f[0]
  : [2, 3, 4].includes(n % 10) && ![12, 13, 14].includes(n % 100) ? f[1] : f[2]);
const MZ_CRIT: [string, number[], Forms, string[]][] = [
  ["fatalities", [1, 3], ["ofiara śmiertelna", "ofiary śmiertelne", "ofiar śmiertelnych"], ["do 1", "2–3", "powyżej 3"]],
  ["zrm", [3, 10], ["osoba zabrana przez ZRM", "osoby zabrane przez ZRM", "osób zabranych przez ZRM"], ["do 3", "4–10", "powyżej 10"]],
  ["zastepy", [4, 12], ["zastęp jednocześnie", "zastępy jednocześnie", "zastępów jednocześnie"], ["do 4", "5–12", "powyżej 12"]],
];

export function sizeClass(category: string | null | undefined, p: Record<string, any> = {}): Size | null {
  const mk = (cat: "P" | "MZ", by: SizeBy[], order: string[]): Size => {
    const top = by.reduce((a, b) => (order.indexOf(b.level) > order.indexOf(a.level) ? b : a));
    return { class: `${cat}/${SHORT[top.level] ?? top.level}`, level: top.level, label: PSP.wielkosc[cat][top.level], why: top.text, by };
  };
  if (category === "P") {
    const by: SizeBy[] = [];
    for (const [k, edges, unit, bands] of P_CRIT) {
      const v = num(p[k]);
      if (v != null && v > 0) { const i = band(v, edges); by.push({ param: k, value: v, level: P_ORDER[i], text: `${fmt(v)} ${unit} (${bands[i]})` }); }
    }
    if (!by.length) {
      const v = num(p.streams);
      if (v != null && v > 0) { const i = band(v, STREAMS[0]); by.push({ param: "streams", value: v, level: P_ORDER[i], text: `${fmt(v)} ${plural(v, STREAMS[1])} (${STREAMS[2][i]})` }); }
    }
    return by.length ? mk("P", by, P_ORDER) : null;
  }
  if (category === "MZ") {
    const by: SizeBy[] = [];
    if (p.battalion) by.push({ param: "battalion", value: 1, level: "GLK", text: "siły co najmniej batalionu pod jednym KDR" });
    const fat = num(p.fatalities) || 0, zrm = num(p.zrm) || 0;
    if (p.limited && !fat && !zrm && !by.length)
      return { class: "MZ/M", level: "M", label: PSP.wielkosc.MZ.M, why: "ograniczony zakres działań (rozpoznanie, zabezpieczenie, bez sprzętu specjalnego)",
        by: [{ param: "limited", value: 1, level: "M", text: "ograniczony zakres działań" }] };
    for (const [k, edges, unit, bands] of MZ_CRIT) {
      const v = num(p[k]);
      if (v != null && v > 0) { const i = band(v, edges); by.push({ param: k, value: v, level: ["L", "S", "D"][i], text: `${fmt(v)} ${plural(v, unit)} (${bands[i]})` }); }
    }
    const sgr = num(p.sgr) || 0;
    if (sgr >= 1) by.push({ param: "sgr", value: sgr, level: "S", text: "udział grupy specjalistycznej" });
    return by.length ? mk("MZ", by, MZ_ORDER) : null;
  }
  return null;
}

export function ewidLabel(category: string | null, subtype?: string | null, mz?: string[] | null, af?: string | null) {
  if (!category) return "";
  const parts = [category];
  if (category === "AF" && af) parts.push(PSP.af_typy[af] ?? af);
  else if (subtype) parts.push((PSP.podrodzaje as any)[category]?.[subtype] ?? subtype);
  if (mz?.length) parts.push(mz.map((t) => PSP.rodzaje_mz[t] ?? t).join(", "));
  return parts.join(" · ");
}

/** Największa liczba zastępów jednocześnie w działaniach (od przybycia — albo zadysponowania — do powrotu). */
export function concurrentUnits(d: { dispatched_at: string; onscene_at?: string | null; returning_at?: string | null; done_at?: string | null }[]) {
  const ev: [string, number][] = [];
  for (const x of d) {
    const a = x.onscene_at || x.dispatched_at, b = x.returning_at || x.done_at;
    if (a) { ev.push([a, 1]); if (b) ev.push([b, -1]); }
  }
  ev.sort((p, q) => (p[0] < q[0] ? -1 : p[0] > q[0] ? 1 : p[1] - q[1]));
  let n = 0, top = 0;
  for (const [, v] of ev) { n += v; top = Math.max(top, n); }
  return top;
}

/** Ewidencja zdarzenia bez serwera (odtwarzacz): domyślne z rodzaju, parametry ręczne nadpisują wyliczone. */
export function ewidLocal(kind: string, cur: Partial<Ewid> | undefined, dispatches: any[], extraAuto: Record<string, any> = {}): Ewid {
  const d = PSP.rodzaje_live[kind] ?? PSP.rodzaje_live.inne;
  const category = cur?.category ?? d.category;
  const subtype = cur?.category ? cur.subtype ?? null : d.subtype ?? null;
  const mz_types = cur?.category ? cur.mz_types ?? [] : d.mz_types ?? [];
  const af_type = cur?.af_type ?? null;
  const flags = cur?.category ? cur.flags ?? [] : d.flags ?? [];
  const params = cur?.params ?? (d.object_code ? { object_code: d.object_code } : {});
  const auto: Record<string, any> = { ...(dispatches.length ? { zastepy: concurrentUnits(dispatches) } : {}), ...extraAuto };
  const eff = { ...auto, ...Object.fromEntries(Object.entries(params).filter(([, v]) => v !== "" && v != null)) };
  return { category, subtype, mz_types, af_type, flags, params, auto, size: sizeClass(category, eff), label: ewidLabel(category, subtype, mz_types, af_type) };
}

export const PARAM_LABEL: Record<string, string> = { area_m2: "powierzchnia (m²)", volume_m3: "kubatura (m³)", area_ha: "powierzchnia (ha)",
  streams: "prądy gaśnicze jednocześnie", fatalities: "ofiary śmiertelne", zrm: "osoby zabrane przez ZRM", zastepy: "zastępy jednocześnie",
  sgr: "grupy specjalistyczne", object_code: "kod obiektu", floors: "kondygnacje nadziemne", persons: "osoby zagrożone" };
