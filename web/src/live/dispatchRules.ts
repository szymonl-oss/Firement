/** Dysponowanie wg ramowych wytycznych (lustro backend/pozoga/dispatch_rules.py — ten sam plik tabel).
 *  Serwer liczy `wym` w karcie zdarzenia; tu ta sama logika dla odtwarzacza ćwiczenia (bez serwera). */
import TAB from "./data/dysponowanie.json";

type Extra = { poj?: Record<string, number>; sgr?: string; zestaw?: string; uwaga?: string; rat?: number };
export type Row = { id: string; tab: "P" | "MZ"; nr: string; grupa: string; obiekt: string; warunek: string; pojazdy: Record<string, number>;
  ratownicy: number; ratownicy_max: number; dodatkowo: Record<string, Extra>; kody: string[]; rodzaje: string[]; przypisy: string[];
  kondygnacje?: [number | null, number | null]; ha?: [number | null, number | null]; osoby?: [number | null, number | null];
  osp?: boolean | "KPP"; sgr?: string };
export const DISP = TAB as unknown as { zrodlo: string; pojazdy: Record<string, string>; zestawy: Record<string, string>;
  grupy: Record<string, string>; okolicznosci: Record<"P" | "MZ", Record<string, string>>; uwagi: string[]; wiersze: Row[] };

export type Req = { vehicles: Record<string, number>; kits: string[]; groups: string[]; rescuers: number; notes: string[]; circ: string[];
  osp: boolean | "KPP" };
export type Cover = { vehicles: Record<string, number>; missing: Record<string, number>; kits: string[]; kits_missing: string[];
  groups: string[]; groups_missing: string[]; rescuers: number | null; rescuers_missing: number };
export type Wym = { row: Pick<Row, "id" | "tab" | "nr" | "grupa" | "obiekt" | "warunek" | "przypisy"> | null; why: string; auto: boolean;
  candidates: string[]; ok: boolean | null; circ: string[]; circ_available?: Record<string, string>; requirement?: Req; cover?: Cover;
  osp_warnings?: string[]; summary?: string };

const SATISFY: Record<string, string[]> = { GBA: ["GBA", "GCBA"], GCBA: ["GCBA"], "SD/SH": ["SCD", "SH"], SRt: ["SRt", "SCRt"],
  SLRt: ["SLRt", "SRt", "SCRt"], GPr: ["GPr"] };
const DEFAULT_ROW: Record<string, string> = { cbrne: "MZ-5.1", medyczne: "MZ-7.1" };
const CAUTIOUS = new Set(["mz_drogowe", "budowlane", "chemiczne", "co_gaz", "woda_lod"]);
export const row = (id: string) => DISP.wiersze.find((r) => r.id === id) ?? null;
const inR = (v: number, [lo, hi]: [number | null, number | null]) => (lo == null || v >= lo) && (hi == null || v <= hi);
const inHa = (v: number, [lo, hi]: [number | null, number | null]) => (lo == null || v > lo) && (hi == null || v <= hi);

export function match(kind: string, category: string | null | undefined, p: Record<string, any> = {}) {
  const rows = DISP.wiersze;
  if (p.row) { const r = row(p.row); if (r) return { row: r, why: "wiersz wybrany ręcznie", auto: false, candidates: [r.id] }; }
  if (category !== "P" && category !== "MZ")
    return { row: null, why: category === "AF" ? "alarm fałszywy — bez wymagań dysponowania" : "brak rodzaju zdarzenia", auto: true, candidates: [] };
  let cand: Row[]; const why: string[] = [];
  if (category === "P") {
    const code = p.object_code;
    cand = rows.filter((r) => r.tab === "P" && code && r.kody.includes(code));
    if (code) why.push(`kod obiektu ${code}`);
    if (!cand.length && kind === "pozar_lasu") { cand = rows.filter((r) => r.nr === "6.1"); why.splice(0, why.length, "pożar lasu"); }
    if (!cand.length) return { row: null, why: "podaj kod obiektu (ewidencja) albo wybierz wiersz tabeli 1", auto: true, candidates: [] };
    if (cand.some((r) => r.ha)) {
      if (p.area_ha == null) { const c = cand.filter((r) => r.ha?.[0] != null); if (c.length) cand = c; why.push("powierzchnia nieznana — przyjęto powyżej 1 ha (przypis 6)"); }
      else { const c = cand.filter((r) => !r.ha || inHa(Number(p.area_ha), r.ha)); if (c.length) cand = c; why.push(`${p.area_ha} ha`); }
    }
    if (cand.some((r) => r.kondygnacje)) {
      if (p.floors == null) { cand = [...cand].sort((a, b) => b.ratownicy_max - a.ratownicy_max).slice(0, 1); why.push("liczba kondygnacji nieznana — przyjęto wariant z większymi siłami"); }
      else { const c = cand.filter((r) => !r.kondygnacje || inR(Number(p.floors), r.kondygnacje)); if (c.length) cand = c; why.push(`${p.floors} kondygn.`); }
    }
  } else {
    cand = rows.filter((r) => r.tab === "MZ" && r.rodzaje.includes(kind));
    if (DEFAULT_ROW[kind]) { cand.sort((a, b) => Number(a.id !== DEFAULT_ROW[kind]) - Number(b.id !== DEFAULT_ROW[kind])); why.push("wiersz domyślny dla rodzaju — doprecyzuj, jeśli to inne zdarzenie z tej grupy"); }
    if (!cand.length) return { row: null, why: "tabela 2 nie obejmuje tego rodzaju zdarzenia — dysponuj wg oceny (np. SGPR przy poszukiwaniach)", auto: true, candidates: [] };
    if (cand.some((r) => r.osoby)) {
      let n = p.persons;
      if (n == null) { n = CAUTIOUS.has(kind) ? 1 : 0; why.push("liczba zagrożonych osób nieznana — przyjęto " + (n ? "pojedyncze osoby" : "tylko mienie")); }
      else why.push(`zagrożone osoby: ${n}`);
      const c = cand.filter((r) => !r.osoby || inR(Number(n), r.osoby)); if (c.length) cand = c;
    }
  }
  return { row: cand[0], why: why.join(", ") || "rodzaj zdarzenia", auto: true, candidates: cand.map((c) => c.id) };
}

export function requirement(r: Row, circ: string[] = []): Req {
  const vehicles = { ...r.pojazdy }; const kits: string[] = []; const groups: string[] = r.sgr ? [r.sgr] : [];
  const notes = [...r.przypisy]; let rescuers = r.ratownicy; const used: string[] = [];
  for (const c of circ) {
    const d = r.dodatkowo[c]; if (!d) continue;
    used.push(c);
    for (const [t, n] of Object.entries(d.poj || {})) vehicles[t] = (vehicles[t] || 0) + n;
    if (d.zestaw && !kits.includes(d.zestaw)) kits.push(d.zestaw);
    if (d.sgr && !groups.includes(d.sgr)) groups.push(d.sgr);
    if (d.uwaga) notes.push(d.uwaga);
    rescuers += d.rat || 0;
  }
  if (r.tab === "MZ" && r.nr === "7.1") kits.push("R1");
  return { vehicles, kits, groups, rescuers, notes, circ: used, osp: r.osp ?? true };
}

type U = { kind?: string; name?: string; eq: Record<string, number>; staff?: number | null; groups?: string[] };
export function cover(req: Req, units: U[]): Cover {
  const pool: Record<string, number> = {};
  for (const u of units) for (const [t, n] of Object.entries(u.eq || {})) pool[t] = (pool[t] || 0) + Number(n || 0);
  const vehicles: Record<string, number> = {}, missing: Record<string, number> = {};
  for (const t of Object.keys(req.vehicles).sort((a, b) => (SATISFY[a]?.length ?? 1) - (SATISFY[b]?.length ?? 1))) {
    const need = req.vehicles[t]; let got = 0;
    for (const s of SATISFY[t] ?? [t]) { const take = Math.min(pool[s] || 0, need - got); pool[s] = (pool[s] || 0) - take; got += take; if (got >= need) break; }
    vehicles[t] = got; if (got < need) missing[t] = need - got;
  }
  const kits = req.kits.filter((k) => units.some((u) => (u.eq || {})[k]));
  const groups = req.groups.filter((g) => units.some((u) => (u.groups || []).includes(g)));
  const known = units.every((u) => u.staff != null);
  const rescuers = known ? units.reduce((a, u) => a + Number(u.staff || 0), 0) : null;
  return { vehicles, missing, kits, kits_missing: req.kits.filter((k) => !kits.includes(k)), groups,
    groups_missing: req.groups.filter((g) => !groups.includes(g)), rescuers, rescuers_missing: rescuers == null ? 0 : Math.max(0, req.rescuers - rescuers) };
}

export function summary(req: Req, c?: Cover) {
  const extra = [...req.groups, ...req.kits];
  let s = `${Object.entries(req.vehicles).map(([t, n]) => `${n} ${t}`).join(" + ")}${extra.length ? " + " + extra.join(", ") : ""}, min. ${req.rescuers} ratowników`;
  if (c) {
    const miss = [...Object.entries(c.missing).map(([t, n]) => `${n} ${t}`), ...c.groups_missing, ...c.kits_missing];
    if (c.rescuers_missing) miss.push(`ratownicy ${c.rescuers}/${req.rescuers}`);
    s += miss.length ? " — brakuje: " + miss.join(", ") : " — spełnione";
  }
  return s;
}

function ospWarnings(req: Req, units: U[]) {
  const out: string[] = [];
  for (const u of units) {
    if (u.kind !== "OSP") continue;
    if (req.osp === false) out.push(`${u.name}: wytyczne — nie dysponować OSP do tego zdarzenia`);
    else if (req.osp === "KPP" && !(u.eq || {}).R1) out.push(`${u.name}: OSP do IZRM tylko z zestawem R1 + AED i 2 ratownikami KPP`);
    else if (req.osp === "KPP") out.push(`${u.name}: sprawdź, czy w obsadzie są 2 ratownicy z ważnym tytułem KPP`);
  }
  return out;
}

/** Wymagania i braki (odtwarzacz): zastępy bez obsady w nagraniu → ratownicy nieznani (nie liczą się do braków). */
export function evaluate(kind: string, ewid: { category: string | null; params: Record<string, any>; auto?: Record<string, any> } | undefined,
  dispatches: { status: string; unit_name?: string; unit_kind?: string; equipment?: Record<string, number>; staff?: number | null; groups?: string[] }[]): Wym {
  const params = { ...(ewid?.auto || {}), ...Object.fromEntries(Object.entries(ewid?.params || {}).filter(([, v]) => v != null && v !== "")) };
  const m = match(kind, ewid?.category, params);
  const out: Wym = { row: null, why: m.why, auto: m.auto, candidates: m.candidates, ok: null, circ: params.circ || [] };
  if (!m.row) return out;
  const r = m.row; const req = requirement(r, params.circ || []);
  const units: U[] = dispatches.filter((d) => d.status !== "zakończony")
    .map((d) => ({ kind: d.unit_kind, name: d.unit_name, eq: d.equipment || {}, staff: d.staff ?? null, groups: d.groups || [] }));
  const c = cover(req, units);
  return { ...out, row: { id: r.id, tab: r.tab, nr: r.nr, grupa: r.grupa, obiekt: r.obiekt, warunek: r.warunek, przypisy: r.przypisy },
    circ_available: Object.fromEntries(Object.keys(r.dodatkowo).map((k) => [k, DISP.okolicznosci[r.tab][k] ?? k])),
    requirement: req, cover: c, ok: !Object.keys(c.missing).length && !c.kits_missing.length && !c.groups_missing.length && !c.rescuers_missing,
    osp_warnings: ospWarnings(req, units), summary: summary(req, c) };
}
