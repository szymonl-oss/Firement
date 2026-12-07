/** Karta wyjazdowa „pierwsze 60 sekund”: składanie z danych, które system już ma — obiekty PSP województwa (z obrysami),
 *  komórka Delty (dojazd z modelu, hydranty, zagrożenia 72 h, najbliższe JRG), obszar (gmina, komenda), kafle wód BDOT10k,
 *  dla zdarzenia: karta zdarzenia i obraz taktyczny. Wiatr dla zwykłego punktu: Open-Meteo w przeglądarce.
 *  Działa tak samo w demo statycznym i z serwerem (get() z api.ts). Brak danych = jawne „brak w źródłach”. */
import { latLngToCell, cellToParent } from "h3-js";
import { get, STATIC } from "../api";
import { toRows, attachShapes, type ObjRow } from "../map/layers/objectsRows";
import { toPuwg92 } from "../map/terrain";
import { parcelAt } from "../map/uldk";
import { coldMechs } from "../ui";
import { LPR_BASES, LPR_SOURCE, lprOnDuty } from "./lpr";
import type { Detail, Tactical, BasisRec, IncObject } from "../live/store";
import { pickHere, pickNear, pickWaterPoint, decodeMvt, tileOf, nearestSurface, distM, radioText, NEAR_M, HERE_M, WATER_POINT_M, DANGER_KINDS as DANGER, dir8pl,
  type Hit, type Surface, type MvtLayer } from "./core";

export type DepHazard = { date: string; hazard: string; level: number; reasons: string[]; name: string };
export type DepWind = { kmh: number; from: number; gust: number | null; src: string; at: string | null; t60?: { kmh: number; from: number; gust: number | null } | null };
export type DepUnit = { name: string; minutes: number; status: string; equipment: Record<string, number>; lat?: number; lon?: number; kind?: string };
/** Trasa jednostka → miejsce (liczona po złożeniu karty, osobno — graf województwa ładuje się kilka sekund). */
export type DepRoute = { from: string; time_s?: number; length_m?: number; warnings: string[]; coords: [number, number][];
  graph: string; via: "api" | "demo"; error?: string };
export type DepKsrg = { teryt6: string; lata: [number, number]; zrodlo: string; rows: { kind: string; label: string; perYear: number }[];
  peakP: number | null; peakMZ: number | null; mP: number[]; mMZ: number[] };
export type DepAid = { name: string; km: number; brg: number; lat: number; lon: number; onDuty?: boolean; h24?: boolean; min?: number; note?: string };
export type Departure = {
  lat: number; lon: number; made: string; title: string; incidentId?: number; exercise?: boolean;
  where: { address: string | null; gmina: string | null; powiat: string | null; kppsp: string | null; woj: string | null; x92: number; y92: number;
    parcel?: string | null; adminFrom?: "uldk" | "h3" | null };
  here: Hit[]; opCard: IncObject | null;
  near: Hit[]; nearCount: number;
  water: { hydrantM: number | null; hydrants200: number | null; hydrantFrom: string | null; cellHydrants: number | null;
    point: Hit | null; tac: { kind: string; name: string | null; m: number }[]; surface: Surface | null; surfaceAny: Surface | null; tilesOk: boolean };
  reach: { dispatches: { name: string; status: string; minutes: number | null; onscene: boolean }[];
    psp: DepUnit[];
    tPsp: number | null; tOsp: number | null; n20: number | null; objTPsp: number | null };
  wind: DepWind | null; windNote: string | null;
  hazards: DepHazard[];
  wojCode: string | null;
  route?: DepRoute | null;
  ksrg: DepKsrg | null;
  sor: DepAid[]; sorNote: string | null;
  lpr: DepAid[];
  seveso: { name: string | null; label: string; m: number }[];
  unknown: { what: string; why: string }[];
  basis: Record<string, BasisRec[]>;
  failed: string[];
  radio: string;
};

const HZ_NAME: Record<string, string> = { wind: "wichura / burza", flood: "opad / podtopienia", heat: "upał / susza", wildfire: "pożary lasu", cold: "zima" };
const hzName = (h: { hazard: string; reasons?: string[] }) => {
  if (h.hazard !== "cold") return HZ_NAME[h.hazard] || h.hazard;
  const m = coldMechs(h.reasons);
  return m.length ? m.join(", ") : HZ_NAME.cold;
};

let metaP: Promise<any> | null = null;
const objMeta = () => (metaP ??= get("/api/objects/pl/meta").catch((e) => { metaP = null; throw e; }));
const CATS = ["ludzie", "materialy", "pozar", "dziedzictwo", "krytyczna", "dostep"];

/** Wiersze obiektów PSP województwa (6 kategorii) z obrysami tylko tam, gdzie jest coś blisko punktu. */
async function objectsAround(woj: string, lat: number, lon: number): Promise<{ rows: ObjRow[]; date: string | null }> {
  const meta = await objMeta();
  const per = await Promise.all(CATS.map((c) => get(`/api/objects/pl/woj/${woj}?cat=${c}`).then((d) => toRows(d, meta, woj, c)).catch(() => [] as ObjRow[])));
  // obrysy: duże (tier big — tereny zakładów, kampusy) dla kategorii z obiektem w 2 km; budynki (small) — w 400 m
  const tiers: Promise<void>[] = [];
  per.forEach((rows, i) => {
    let m = Infinity;
    for (const r of rows) m = Math.min(m, distM(lat, lon, r.lat, r.lon));
    for (const [tier, lim] of [["big", 2000], ["small", 400]] as const) if (m <= lim)
      tiers.push(get(`/api/objects/pl/shapes/${woj}?cat=${CATS[i]}&tier=${tier}`).then((d) => attachShapes(rows, d)).catch(() => {}));
  });
  await Promise.all(tiers);
  const rows = per.flat();
  const date = rows.reduce<string | null>((a, r) => (r.date && (!a || r.date > a) ? r.date : a), null);
  return { rows, date };
}

async function surfaceWater(lat: number, lon: number): Promise<{ any: Surface | null; big: Surface | null } | null> {
  const z = 11, [x, y] = tileOf(lat, lon, z);
  const tiles: { z: number; x: number; y: number; layers: MvtLayer[] }[] = [];
  let ok = 0;
  await Promise.all([-1, 0, 1].flatMap((dx) => [-1, 0, 1].map(async (dy) => {
    const r = await fetch(`/data/hydro/${z}/${x + dx}/${y + dy}.pbf`).catch(() => null);
    if (!r) return;
    ok++;     // odpowiedź jest (także 404 = kafel bez wód)
    if (!r.ok || /html|json/.test(r.headers.get("content-type") || "")) return;
    try { tiles.push({ z, x: x + dx, y: y + dy, layers: decodeMvt(new Uint8Array(await r.arrayBuffer())) }); } catch { /* uszkodzony kafel */ }
  })));
  return ok ? nearestSurface(tiles, lat, lon) : null;
}

/** Wiatr teraz i za ok. 1 h z Open-Meteo (model łączony, bez klucza). Współrzędne zaokrąglone do 0,01° (~1 km). */
async function pointWind(lat: number, lon: number): Promise<DepWind> {
  const u = `https://api.open-meteo.com/v1/forecast?latitude=${lat.toFixed(2)}&longitude=${lon.toFixed(2)}` +
    "&current=wind_speed_10m,wind_direction_10m,wind_gusts_10m&hourly=wind_speed_10m,wind_direction_10m,wind_gusts_10m" +
    "&forecast_hours=3&wind_speed_unit=kmh&timezone=UTC";
  const r = await fetch(u, { signal: AbortSignal.timeout(8000) });
  if (!r.ok) throw new Error(`Open-Meteo ${r.status}`);
  const d = await r.json();
  const c = d.current;
  const now = c.time ? Date.parse(c.time + "Z") : Date.now();
  const hs: string[] = d.hourly?.time || [];
  const k = hs.findIndex((t) => Date.parse(t + "Z") >= now + 45 * 60000);
  return { kmh: c.wind_speed_10m, from: c.wind_direction_10m, gust: c.wind_gusts_10m ?? null, src: "Open-Meteo (prognoza, model łączony)",
    at: c.time ? c.time + "Z" : null,
    t60: k >= 0 ? { kmh: d.hourly.wind_speed_10m[k], from: d.hourly.wind_direction_10m[k], gust: d.hourly.wind_gusts_10m?.[k] ?? null } : null };
}

const UNKNOWN: { what: string; why: string }[] = [
  { what: "dokumentacja operacyjna obiektu", why: "plany, drogi pożarowe, przyłącza, wyłączniki — prowadzi KM/KP PSP; w systemie tylko karty dopisane w „Służba → Obiekty”" },
  { what: "ludzie w obiekcie teraz", why: "liczba uczniów z SIO to stan ewidencyjny, nie obecność; pacjenci, goście, pracownicy — brak otwartego źródła" },
  { what: "sprawność i wydajność hydrantów", why: "hydranty z OSM bez ciśnienia i stanu; dane ma przedsiębiorstwo wodociągowe" },
  { what: "położenie zastępów na żywo (AVL)", why: "czasy dojazdu z modelu sieci drogowej, nie z GPS pojazdów" },
  { what: "treść zgłoszenia z CPR / SWD PSP", why: "system nie jest połączony z SWD PSP — informacje od zgłaszającego przekazuje dyżurny" },
];

/** Demo: szczegóły komórki Delty są tylko dla komórek z zagrożeniem ≥ wysokie i z rekomendacji — dla pozostałych
 *  dojazd z modelu z delta/reach (cała Polska) i poziomy zagrożeń z map dziennych (bez powodów). */
async function lightCell(h6: string, scenario?: string): Promise<any> {
  const sh = await get(`/api/delta/reach/${cellToParent(h6, 3)}`);
  const c = sh?.c?.[h6];
  if (!c) throw new Error("brak komórki");
  const meta = await get(`/api/delta/meta${scenario ? `?scenario=${scenario}` : ""}`).catch(() => null);
  const days: string[] = meta?.days || [];
  const hz = await Promise.all(days.map((d, k) => get(`/api/delta/hazards?k=${k}${scenario ? `&scenario=${scenario}` : ""}`)
    .then((rows: any[]) => { const r = rows.find((x) => x.h3 === h6); return r ? Object.entries(r.lv).map(([hazard, level]) => ({ date: d, hazard, level, reasons: [], prob: null })) : []; })
    .catch(() => [])));
  return { light: true, cell: { h3: h6, t_psp: c[0], t_osp: c[1], n_psp_20: c[2], hydrants: c[3] }, hazards: hz.flat(),
    nearest_psp: (c[4] || []).map(([u, m]: [number, number]) => ({ ...unitOf(sh.u[u]), minutes: m, status: "", equipment: {} })) };
}
/** Jednostka z pliku delta/reach: [nazwa, lat, lon, rodzaj] (od Y1) albo sama nazwa (starsze eksporty). */
const unitOf = (u: any) => (Array.isArray(u) ? { name: u[0], lat: u[1], lon: u[2], kind: u[3] } : { name: String(u ?? "") });

/** Współrzędne najbliższych jednostek, gdy komórka ich nie ma (pełna komórka demo sprzed Y1): z pliku delta/reach. */
async function unitCoords(h6: string, units: DepUnit[]): Promise<DepUnit[]> {
  if (!units.length || units.every((u) => u.lat != null)) return units;
  const sh = await get(`/api/delta/reach/${cellToParent(h6, 3)}`).catch(() => null);
  const byName = new Map<string, any>((sh?.u || []).map(unitOf).filter((u: any) => u.lat != null).map((u: any) => [u.name, u]));
  return units.map((u) => (u.lat != null ? u : { ...u, ...(byName.get(u.name) || {}), name: u.name }));
}

const KSRG_LABEL: Record<string, string> = { fire: "pożary", mz: "miejscowe zagrożenia", road: "wypadki i kolizje drogowe",
  forest_fire: "pożary lasu", wind: "silny wiatr", flood: "przybory wód", rain: "opady deszczu", snow: "opady śniegu",
  heating: "pożary od urządzeń grzewczych (w tym sadze)", co: "czad / ulatniający się gaz w mieszkaniach", ice: "zdarzenia na lodzie i wodzie zimą" };
const MONTHS = ["styczeń", "luty", "marzec", "kwiecień", "maj", "czerwiec", "lipiec", "sierpień", "wrzesień", "październik", "listopad", "grudzień"];
export const monthName = (m: number | null) => (m == null ? "" : MONTHS[m]);
const peak = (a: number[]) => { const s = a.reduce((x, y) => x + y, 0); if (s < 12) return null; const m = Math.max(...a); return a.indexOf(m); };

const ksrgP = new Map<string, Promise<any>>();
/** Historia KSRG województwa: demo — plik z paczki ref (nie z codziennego eksportu), serwer — /api/delta/ksrg. */
const ksrgWoj = (w: string) => {
  if (!ksrgP.has(w)) ksrgP.set(w, (STATIC ? fetch(`/data/ref/ksrg/${w}.json`).then((r) => (r.ok ? r.json() : Promise.reject(new Error(`${r.status}`))))
    : get(`/api/delta/ksrg/${w}`)).catch((e) => { ksrgP.delete(w); throw e; }));
  return ksrgP.get(w)!;
};
async function ksrgFor(teryt6: string): Promise<DepKsrg | null> {
  const d = await ksrgWoj(teryt6.slice(0, 2));
  const g = d?.g?.[teryt6];
  if (!g) return null;
  const order = ["fire", "mz", "road", "forest_fire", "heating", "co", "wind", "flood", "rain", "snow", "ice"];
  const rows = order.filter((k) => (g.r?.[k] ?? 0) > 0).map((k) => ({ kind: k, label: KSRG_LABEL[k] || k, perYear: g.r[k] }));
  return { teryt6, lata: d.lata, zrodlo: d.zrodlo, rows, peakP: peak(g.mP || []), peakMZ: peak(g.mMZ || []), mP: g.mP || [], mMZ: g.mMZ || [] };
}

let sorP: Promise<any> | null = null;
const sorList = () => (sorP ??= get("/api/delta/sor").catch((e) => { sorP = null; throw e; }));
const brgOf = (lat: number, lon: number, la2: number, lo2: number) => {
  const y = Math.sin(((lo2 - lon) * Math.PI) / 180) * Math.cos((la2 * Math.PI) / 180);
  const x = Math.cos((lat * Math.PI) / 180) * Math.sin((la2 * Math.PI) / 180) -
    Math.sin((lat * Math.PI) / 180) * Math.cos((la2 * Math.PI) / 180) * Math.cos(((lo2 - lon) * Math.PI) / 180);
  return ((Math.atan2(y, x) * 180) / Math.PI + 360) % 360;
};
/** Najbliższe SOR (prosta odległość; OSM emergency=yes — lista niepełna). */
async function nearestSor(lat: number, lon: number): Promise<DepAid[]> {
  const d = await sorList();
  return (d?.s || []).map(([name, la, lo]: [string, number, number]) => ({ name, lat: la, lon: lo, km: distM(lat, lon, la, lo) / 1000, brg: brgOf(lat, lon, la, lo) }))
    .sort((a: DepAid, b: DepAid) => a.km - b.km).slice(0, 2);
}
/** Lot śmigłowca LPR — założenie: 220 km/h przelotowo + 5 min na start (bez pogody i zadań w toku). */
export const LPR_KMH = 220, LPR_START_MIN = 5;
export function nearestLpr(lat: number, lon: number, now = new Date()): DepAid[] {
  return LPR_BASES.filter((b) => !b.note?.startsWith("transport")).map((b) => {
    const km = distM(lat, lon, b.lat, b.lon) / 1000;
    return { name: b.name, lat: b.lat, lon: b.lon, km, brg: brgOf(lat, lon, b.lat, b.lon), h24: b.h24, onDuty: lprOnDuty(b, now),
      min: Math.round(LPR_START_MIN + (km / LPR_KMH) * 60), note: b.note };
  }).sort((a, b) => a.km - b.km).slice(0, 2);
}

export type DepartureIn = { lat: number; lon: number; address?: string | null; incident?: Detail | null; tactical?: Tactical | null; scenario?: string };

export async function buildDeparture(inp: DepartureIn): Promise<Departure> {
  const { lat, lon, incident: inc, tactical: tac } = inp;
  const failed: string[] = [];
  const h6 = latLngToCell(lat, lon, 6);
  const [areaR, cellR, windR, surfR, parR] = await Promise.allSettled([
    get(`/api/area/at/${h6}`),
    get(`/api/delta/cell/${h6}${inp.scenario ? `?scenario=${inp.scenario}` : ""}`),
    tac?.conditions ? Promise.reject(new Error("z obrazu taktycznego")) : pointWind(lat, lon),
    surfaceWater(lat, lon),
    Promise.race([parcelAt(lon, lat), new Promise<never>((_, no) => setTimeout(() => no(new Error("ULDK: brak odpowiedzi w 6 s")), 6000))]),
  ]);
  const parcel = parR.status === "fulfilled" ? parR.value : null;
  const area: any[] = areaR.status === "fulfilled" ? areaR.value : [];
  let cellD: any = cellR.status === "fulfilled" ? cellR.value : null;
  if (!cellD && STATIC) cellD = await lightCell(h6, inp.scenario).catch(() => null);
  if (cellD?.nearest_psp?.length) cellD.nearest_psp = await unitCoords(h6, cellD.nearest_psp.slice(0, 3)).catch(() => cellD.nearest_psp);
  if (!area.length) failed.push("obszar administracyjny (gmina, komenda)");
  if (!cellD) failed.push("komórka Delty (dojazd z modelu, zagrożenia 72 h)");
  const wojId = (area.find((a) => a.level === "woj")?.id || "").split(":")[1] || (inc?.woj_id || "").split(":")[1] || null;
  let rows: ObjRow[] = [], objDate: string | null = null;
  if (wojId) { try { ({ rows, date: objDate } = await objectsAround(wojId, lat, lon)); } catch { failed.push("obiekty PSP województwa"); } }
  else failed.push("obiekty PSP (nie ustalono województwa)");

  const gmiArea = area.find((a) => a.level === "gmi")?.id as string | undefined;
  const teryt6 = parcel?.teryt && /^\d{6}/.test(parcel.teryt) ? parcel.teryt.slice(0, 6) : gmiArea?.startsWith("gmi:") ? gmiArea.slice(4, 10) : null;
  const [ksR, sorR] = await Promise.allSettled([teryt6 ? ksrgFor(teryt6) : Promise.resolve(null), nearestSor(lat, lon)]);
  if (ksR.status === "rejected") failed.push("historia interwencji KSRG gminy");
  if (sorR.status === "rejected") failed.push("lista SOR");
  const ksrg = ksR.status === "fulfilled" ? ksR.value : null;
  const sor = sorR.status === "fulfilled" ? sorR.value : [];
  const lpr = nearestLpr(lat, lon);

  const here = pickHere(rows, lat, lon);
  const nearAll = pickNear(rows, lat, lon, here, 999);
  const near = nearAll.slice(0, 12);
  const wp = pickWaterPoint(rows, lat, lon);
  const h0 = here[0]?.r;
  const surf = surfR.status === "fulfilled" ? surfR.value : null;

  // wiatr: zdarzenie — warunki z obrazu taktycznego (i zmiana za 60 min z roju), punkt — Open-Meteo
  let wind: DepWind | null = null, windNote: string | null = null;
  if (tac?.conditions) {
    const c = tac.conditions, w60 = tac.swarm?.wiatr_za_60;
    wind = { kmh: c.wind_kmh, from: c.wind_from, gust: w60?.now.gust ?? null, src: `obraz taktyczny zdarzenia (${c.source})`, at: c.date,
      t60: w60 ? { kmh: w60.t60.kmh, from: w60.t60.from, gust: w60.t60.gust ?? null } : null };
  } else if (windR.status === "fulfilled") wind = windR.value;
  else windNote = "prognoza wiatru niedostępna (brak połączenia z Open-Meteo) — sprawdź na miejscu";

  const today = new Date().toISOString().slice(0, 10);
  const hzAll: DepHazard[] = (cellD?.hazards || []).map((h: any) => ({ ...h, name: hzName(h) }));
  const fut = hzAll.filter((h) => h.date >= today);
  const lastDay = hzAll.reduce((a, h) => (h.date > a ? h.date : a), "");
  const hazards = (fut.length ? fut : hzAll.filter((h) => h.date === lastDay)).filter((h) => h.level >= 1)
    .sort((a, b) => a.date.localeCompare(b.date) || b.level - a.level).slice(0, 8);

  const c = cellD?.cell || {};
  // gmina / powiat / województwo z działki ULDK (dokładnie w punkcie); bez niej — z komórki H3 (~36 km², przy granicy bywa sąsiednia gmina)
  const gm = parcel?.gmina || area.find((a) => a.level === "gmi")?.short || null;
  const kp = area.find((a) => a.level === "kppsp")?.short ?? c.kppsp ?? null;
  const wj = parcel?.woj ? `woj. ${parcel.woj}` : area.find((a) => a.level === "woj")?.short ?? null;
  const [x92, y92] = toPuwg92(lon, lat);
  const title = inc ? `#${inc.id} ${inc.kind_label}: ${inc.title}` : "Miejsce wskazane na mapie";
  const address = inp.address ?? inc?.address ?? null;
  const objB: BasisRec = { zrodlo: "Obiekty PSP (OSM, BDOT10k, NID, RSPO/SIO, GIOŚ — łączone)", czas: objDate || undefined,
    metoda: `obiekt w obrysie albo punkt do ${HERE_M} m (założenie); sąsiedztwo ${NEAR_M} m od krawędzi obrysu (założenie)`, typ: "dane" };
  const cellB: BasisRec = { zrodlo: "Delta — komórka H3 r6 (~36 km²)", rekord: h6, typ: "prognoza",
    czas: hazards[0]?.date, metoda: "poziomy zagrożeń 0–4 z prognozy i ostrzeżeń IMGW; dojazd z modelu sieci drogowej" };
  const pspList = (cellD?.nearest_psp || []).slice(0, 3);
  const reachTxt = inc?.dispatches?.length
    ? `Zastępy: ${inc.dispatches.filter((x) => x.status !== "zakończony").slice(0, 3).map((x) => `${x.unit_name.replace(/Jednostka Ratowniczo-Gaśnicza Państwowej Straży Pożarnej/i, "JRG")}${x.minutes != null && !x.onscene_at ? ` ${Math.round(x.minutes)} min` : x.onscene_at ? " na miejscu" : ""}`).join(", ")}`
    : c.t_psp != null ? `Dojazd JRG PSP ok. ${Math.round(c.t_psp)} min, OSP ok. ${c.t_osp != null ? Math.round(c.t_osp) : "?"} min (model)` : null;

  const dep: Departure = {
    lat, lon, made: new Date().toISOString(), title, incidentId: inc?.id, exercise: inc?.mode === "exercise",
    where: { address, gmina: gm, powiat: parcel?.powiat ? (/^powiat/i.test(parcel.powiat) ? parcel.powiat : `pow. ${parcel.powiat}`) : null, kppsp: kp, woj: wj, x92, y92,
      parcel: parcel ? `dz. ${parcel.nr}, obręb ${parcel.obreb}` : null, adminFrom: parcel ? "uldk" : area.length ? "h3" : null },
    here, opCard: inc?.object ?? null,
    near, nearCount: nearAll.length,
    water: { hydrantM: h0?.hydrantM ?? null, hydrants200: h0?.hydrants200 ?? null, hydrantFrom: h0 ? h0.kindLabel : null,
      cellHydrants: c.hydrants ?? null, point: wp, tac: (tac?.water || []).slice(0, 4).map((w) => ({ kind: w.kind, name: w.name, m: w.m })),
      surface: surf?.big ?? null, surfaceAny: surf?.any ?? null, tilesOk: !!surf },
    reach: { dispatches: (inc?.dispatches || []).filter((x) => x.status !== "zakończony").map((x) => ({ name: x.unit_name || x.unit_id, status: x.status,
      minutes: x.minutes, onscene: !!x.onscene_at })),
      psp: pspList.map((u: any) => ({ name: u.name, minutes: u.minutes, status: u.status, equipment: u.equipment || {},
        lat: u.lat ?? undefined, lon: u.lon ?? undefined, kind: u.kind ?? undefined })),
      tPsp: c.t_psp ?? null, tOsp: c.t_osp ?? null, n20: c.n_psp_20 ?? null, objTPsp: h0?.tPsp ?? null },
    wind, windNote, hazards,
    wojCode: (parcel?.teryt && /^\d{2}/.test(parcel.teryt) ? parcel.teryt.slice(0, 2) : null) || wojId,
    route: null, ksrg, sor, sorNote: "SOR z OpenStreetMap (emergency=yes) — lista niepełna, brak otwartego rejestru; sprawdź z CPR / dyspozytorem medycznym",
    lpr,
    seveso: (tac?.seveso || []).slice(0, 4).map((s) => ({ name: s.name, label: s.label, m: s.m })),
    unknown: UNKNOWN.filter((u) => !(u.what.startsWith("dokumentacja") && inc?.object)),
    basis: {
      where: [...(parcel ? [{ zrodlo: "ULDK (GUGiK) — działka w punkcie: gmina, powiat, województwo", rekord: parcel.teryt, typ: "dane" } as BasisRec] : []),
        { zrodlo: parcel ? "Podział Delty — komenda PSP (komórka H3 r6)" : "PRG / podział Delty (gmina, komenda PSP) — komórka H3 r6, przy granicy przybliżenie",
          rekord: h6, typ: "dane" },
        { zrodlo: "Współrzędne PUWG 1992", metoda: "przeliczone w przeglądarce z WGS84", typ: "dane" }],
      here: [objB], near: [objB],
      water: [{ zrodlo: "OpenStreetMap — hydranty (odległość liczona dla obiektu PSP)", typ: "dane", czas: objDate || undefined },
        { zrodlo: "BDOT10k (GUGiK) — wody powierzchniowe, kafle z11", metoda: "najbliższa krawędź / oś cieku, ±kilka m", typ: "dane" },
        ...(tac ? [{ zrodlo: "Obraz taktyczny — punkty czerpania wody", typ: "dane" } as BasisRec] : [])],
      reach: [cellB, ...(inc ? [{ zrodlo: "Karta zdarzenia — zadysponowane zastępy", typ: "meldunek" } as BasisRec] : [])],
      wind: wind ? [{ zrodlo: wind.src, czas: wind.at || undefined, wartosc: `${Math.round(wind.kmh)} km/h z ${Math.round(wind.from)}°`, typ: "prognoza" }] : [],
      hazards: [cellB],
      ksrg: ksrg ? [{ zrodlo: ksrg.zrodlo, rekord: `gmina TERYT ${ksrg.teryt6}`, czas: `${ksrg.lata[0]}–${ksrg.lata[1]}`,
        metoda: "średnio na rok; kategorie z meldunku mogą się nakładać (np. pożar lasu jest też pożarem)", typ: "dane" }] : [],
      aid: [{ zrodlo: "OpenStreetMap — szpitale z emergency=yes (SOR), lista niepełna", metoda: "odległość w linii prostej", typ: "dane" },
        { zrodlo: LPR_SOURCE, metoda: `czas lotu: założenie ${LPR_KMH} km/h + ${LPR_START_MIN} min na start, w linii prostej; dyżur wg listy MZ (bez pogody)`, typ: "dane" }],
    },
    failed,
    radio: "",
  };
  dep.radio = radioText({ title: inc ? `#${inc.id} ${inc.kind_label}` : "Karta wyjazdowa", address, lat, lon, here, near,
    hydrantM: dep.water.hydrantM, waterPoint: wp, surface: dep.water.surface, wind, hazards, reach: reachTxt });
  return dep;
}

export { NEAR_M, HERE_M, WATER_POINT_M };

/** Trasa najbliższej JRG PSP (z modelu dojazdu komórki; bez współrzędnych — pierwsza jednostka z nimi) do miejsca,
 *  profil „ciężki” (wóz gaśniczy ciężki: tonaż i wysokość z OSM maxweight / maxheight). */
export async function departureRoute(d: Departure): Promise<DepRoute | null> {
  const withLL = d.reach.psp.filter((u) => u.lat != null && u.lon != null);
  const u = withLL.find((x) => x.kind === "PSP") ?? withLL[0];
  if (!u) return null;
  const { routeAB } = await import("../map/routeClient");
  const r = await routeAB([u.lon!, u.lat!], [d.lon, d.lat], "ciezki", { woj: d.wojCode });
  const b = r.best;
  return { from: u.name, graph: r.graph, via: r.via, error: b ? undefined : r.error || "brak trasy", warnings: b?.warnings || [],
    coords: b?.coords || [], time_s: b?.time_s, length_m: b?.length_m };
}

/** Karta z dopisaną trasą (tekst do radia: linia „Trasa” przed dojazdem, jeśli mieści się w 8 liniach). */
export function withRoute(d: Departure, route: DepRoute | null): Departure {
  let radio = d.radio;
  if (route?.time_s != null && route.length_m != null) {
    const line = `Trasa z ${shortUnit(route.from)}: ${(route.length_m / 1000).toFixed(1).replace(".", ",")} km, ok. ${Math.round(route.time_s / 60)} min` +
      `${route.warnings.length ? ` — uwaga: ${route.warnings.slice(0, 2).join("; ")}` : ""}`;
    const L = radio.split("\n");
    if (L.length < 8) radio = [...L, line].join("\n");
  }
  return { ...d, route, radio };
}
export const shortUnit = (n: string) => n.replace(/Jednostka Ratowniczo-Gaśnicza( Państwowej Straży Pożarnej)?/i, "JRG")
  .replace(/Ochotnicza Straż Pożarna/i, "OSP");

/** Tekst do czytania na głos w kabinie: pełne słowa zamiast skrótów (m, km, NE), bez współrzędnych. */
export function speechText(d: Departure): string {
  const m = (x: number) => (x < 1000 ? `${Math.round(x / 10) * 10 || Math.round(x)} metrów` : `${(x / 1000).toFixed(1).replace(".", ",")} kilometra`);
  const L: string[] = [d.incidentId ? d.title.replace(/^#\d+\s*/, "Zdarzenie: ") : "Karta wyjazdowa."];
  if (d.where.address) L.push(`Adres: ${d.where.address}.`);
  if (d.where.gmina) L.push(`Gmina ${d.where.gmina}.`);
  if (d.here.length) {
    const r = d.here[0].r;
    L.push(`Obiekt w miejscu: ${r.name || r.kindLabel}${r.name ? `, ${r.kindLabel}` : ""}${r.floors ? `, ${r.floors} kondygnacji` : ""}${r.pupils ? `, ${r.pupils} uczniów` : ""}${r.wood ? ", budynek drewniany" : ""}.`);
  } else L.push("W miejscu brak obiektu z katalogu PSP.");
  const dz = d.near.filter((h) => DANGER.has(h.r.kind)).slice(0, 3);
  if (dz.length) L.push(`Uwaga, w pobliżu: ${dz.map((h) => `${h.r.name || h.r.kindLabel}, ${m(h.m)}, kierunek ${dir8pl(h.brg)}`).join("; ")}.`);
  const pp = d.near.filter((h) => !DANGER.has(h.r.kind)).slice(0, 2);
  if (pp.length) L.push(`Ludzie w pobliżu: ${pp.map((h) => `${h.r.name || h.r.kindLabel}, ${m(h.m)}`).join("; ")}.`);
  const w: string[] = [];
  if (d.water.hydrantM != null) w.push(`hydrant ${m(d.water.hydrantM)}`);
  if (d.water.point) w.push(`zbiornik przeciwpożarowy ${m(d.water.point.m)}`);
  if (d.water.surface) w.push(`${d.water.surface.name || d.water.surface.kind} ${m(d.water.surface.m)}, kierunek ${dir8pl(d.water.surface.brg)}`);
  L.push(w.length ? `Woda: ${w.join("; ")}.` : "Woda: brak w źródłach.");
  if (d.wind) L.push(`Wiatr ${Math.round(d.wind.kmh)} kilometrów na godzinę z kierunku ${dir8pl(d.wind.from)}. Dym idzie na ${dir8pl((d.wind.from + 180) % 360)}.`);
  const r = d.route;
  if (r?.time_s != null && r.length_m != null) L.push(`Trasa z ${shortUnit(r.from)}: ${m(r.length_m)}, około ${Math.round(r.time_s / 60)} minut.${r.warnings.length ? ` Uwaga na trasie: ${r.warnings.join("; ")}.` : ""}`);
  const hz = d.hazards.filter((h) => h.level >= 2).slice(0, 2);
  if (hz.length) L.push(`Zagrożenia: ${hz.map((h) => `${h.name}, stopień ${h.level}`).join("; ")}.`);
  return L.join("\n");
}
