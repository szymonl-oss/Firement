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
import type { Detail, Tactical, BasisRec, IncObject } from "../live/store";
import { pickHere, pickNear, pickWaterPoint, decodeMvt, tileOf, nearestSurface, distM, radioText, NEAR_M, HERE_M, WATER_POINT_M,
  type Hit, type Surface, type MvtLayer } from "./core";

export type DepHazard = { date: string; hazard: string; level: number; reasons: string[]; name: string };
export type DepWind = { kmh: number; from: number; gust: number | null; src: string; at: string | null; t60?: { kmh: number; from: number; gust: number | null } | null };
export type Departure = {
  lat: number; lon: number; made: string; title: string; incidentId?: number; exercise?: boolean;
  where: { address: string | null; gmina: string | null; powiat: string | null; kppsp: string | null; woj: string | null; x92: number; y92: number;
    parcel?: string | null; adminFrom?: "uldk" | "h3" | null };
  here: Hit[]; opCard: IncObject | null;
  near: Hit[]; nearCount: number;
  water: { hydrantM: number | null; hydrants200: number | null; hydrantFrom: string | null; cellHydrants: number | null;
    point: Hit | null; tac: { kind: string; name: string | null; m: number }[]; surface: Surface | null; surfaceAny: Surface | null; tilesOk: boolean };
  reach: { dispatches: { name: string; status: string; minutes: number | null; onscene: boolean }[];
    psp: { name: string; minutes: number; status: string; equipment: Record<string, number> }[];
    tPsp: number | null; tOsp: number | null; n20: number | null; objTPsp: number | null };
  wind: DepWind | null; windNote: string | null;
  hazards: DepHazard[];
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
    nearest_psp: (c[4] || []).map(([u, m]: [number, number]) => ({ name: sh.u[u], minutes: m, status: "", equipment: {} })) };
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
  if (!area.length) failed.push("obszar administracyjny (gmina, komenda)");
  if (!cellD) failed.push("komórka Delty (dojazd z modelu, zagrożenia 72 h)");
  const wojId = (area.find((a) => a.level === "woj")?.id || "").split(":")[1] || (inc?.woj_id || "").split(":")[1] || null;
  let rows: ObjRow[] = [], objDate: string | null = null;
  if (wojId) { try { ({ rows, date: objDate } = await objectsAround(wojId, lat, lon)); } catch { failed.push("obiekty PSP województwa"); } }
  else failed.push("obiekty PSP (nie ustalono województwa)");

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
      psp: pspList.map((u: any) => ({ name: u.name, minutes: u.minutes, status: u.status, equipment: u.equipment || {} })),
      tPsp: c.t_psp ?? null, tOsp: c.t_osp ?? null, n20: c.n_psp_20 ?? null, objTPsp: h0?.tPsp ?? null },
    wind, windNote, hazards,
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
    },
    failed,
    radio: "",
  };
  dep.radio = radioText({ title: inc ? `#${inc.id} ${inc.kind_label}` : "Karta wyjazdowa", address, lat, lon, here, near,
    hydrantM: dep.water.hydrantM, waterPoint: wp, surface: dep.water.surface, wind, hazards, reach: reachTxt });
  return dep;
}

export { NEAR_M, HERE_M, WATER_POINT_M };
