/** Statki powietrzne z ADS-B (etap Y3): wokół środka kadru, odświeżanie co 60 s tylko przy włączonej warstwie.
 *  Źródło ADSB.lol (ODbL) przez pośrednika (/api/osint/aircraft: serwer albo funkcja Vercel w demo).
 *  Klasy: LPR (rejestracja SP-HX… — flota EC135 LPR), śmigłowiec (kategoria ADS-B A7), typ używany do gaszenia
 *  (założenie: lista typów poniżej), pozostałe. Nisko lecące śmigłowce bywają poza zasięgiem odbiorników — brak ≠ nie ma. */
import { useEffect, useState } from "react";
import { TextLayer } from "@deck.gl/layers";
import type { Tip } from "../types";

export type Ac = { hex: string; flight?: string; r?: string; t?: string; lat: number; lon: number; alt_baro?: number | "ground";
  gs?: number; track?: number; category?: string; squawk?: string; emergency?: string; seen_pos?: number };
export type AcData = { zrodlo: string; t: string; lat: number; lon: number; r: number; ac: Ac[] };
export type AcKind = "lpr" | "heli" | "fire" | "other";

/** Typy ICAO używane w Polsce i u sąsiadów do gaszenia z powietrza (M-18 Dromader, Air Tractor, Canadair) — założenie:
 *  ten sam typ lata też rolniczo i szkoleniowo. */
const FIRE_TYPES = new Set(["M18", "M18T", "AT8T", "AT5T", "AT6T", "AT3T", "CL2T", "CL4T", "CL215"]);
export const AC_KINDS: Record<AcKind, { label: string; color: [number, number, number, number] }> = {
  lpr: { label: "LPR (rejestracja SP-HX…)", color: [229, 57, 53, 255] },
  heli: { label: "śmigłowiec", color: [255, 193, 7, 255] },
  fire: { label: "typ używany do gaszenia (założenie)", color: [255, 112, 67, 255] },
  other: { label: "samolot", color: [96, 125, 139, 235] },
};
export const acKind = (a: Ac): AcKind => {
  const reg = (a.r || "").toUpperCase(), cs = (a.flight || "").trim().toUpperCase();
  if (reg.startsWith("SP-HX") || cs.startsWith("LPR")) return "lpr";
  if (FIRE_TYPES.has((a.t || "").toUpperCase())) return "fire";
  if (a.category === "A7") return "heli";
  return "other";
};
const KT = 1.852, FT = 0.3048;
export const acAlt = (a: Ac) => (a.alt_baro === "ground" ? "na ziemi" : a.alt_baro != null ? `${Math.round((a.alt_baro as number) * FT / 10) * 10} m` : "wysokość nieznana");
export const acName = (a: Ac) => [(a.flight || "").trim(), a.r, a.t].filter(Boolean).join(" · ") || a.hex;
const NM = 1.852;

/** Pobranie statków w promieniu r mil morskich (≤ 40) — ten sam adres w trybie serwera i demo (funkcja Vercel). */
export async function fetchAircraft(lat: number, lon: number, rNm: number): Promise<AcData> {
  const r = await fetch(`/api/osint/aircraft?lat=${lat.toFixed(2)}&lon=${lon.toFixed(2)}&r=${Math.round(Math.min(40, Math.max(1, rNm)))}`);
  if (!r.ok) throw new Error(`ADS-B: ${r.status}`);
  return r.json();
}

/** Odległość w km (równoodległościowo, wystarcza do 100 km). */
export const kmTo = (lat: number, lon: number, a: { lat: number; lon: number }) => {
  const dy = (a.lat - lat) * 111.2, dx = (a.lon - lon) * 111.2 * Math.cos((lat * Math.PI) / 180);
  return Math.hypot(dx, dy);
};

export const AC_MIN_ZOOM = 7;
export function useAircraft(on: boolean, getMap: () => any) {
  const [d, setD] = useState<AcData | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (!on) { setD(null); setErr(null); return; }
    let alive = true, last = "", timer: any = null;
    const load = (force = false) => {
      const m = getMap();
      if (!m || m.getZoom() < AC_MIN_ZOOM) { if (alive) setD(null); return; }
      const c = m.getCenter(), b = m.getBounds();
      const halfKm = Math.min(74, kmTo(c.lat, c.lng, { lat: b.getNorth(), lon: b.getEast() }));
      const key = `${c.lat.toFixed(2)},${c.lng.toFixed(2)},${Math.round(halfKm / NM)}`;
      if (!force && key === last) return;
      last = key;
      fetchAircraft(c.lat, c.lng, halfKm / NM).then((x) => { if (alive) { setD(x); setErr(null); } })
        .catch((e) => alive && setErr(String(e?.message || e)));
    };
    const iv = setInterval(() => load(true), 60_000);
    const mv = () => { clearTimeout(timer); timer = setTimeout(() => load(), 800); };
    // mapa bywa jeszcze niegotowa przy włączeniu warstwy z zapisanych ustawień — podpinamy się, gdy już jest
    let m: any = null, wait: any = null;
    const attach = () => {
      m = getMap();
      if (!m) { if (alive) wait = setTimeout(attach, 500); return; }
      m.on("moveend", mv);
      load(true);
    };
    attach();
    return () => { alive = false; clearInterval(iv); clearTimeout(timer); clearTimeout(wait); m?.off("moveend", mv); };
  }, [on]);
  return { data: on ? d : null, err: on ? err : null };
}

export function buildAircraft(d: AcData | null, o: { on: boolean; tip: Tip; zoom: number }) {
  if (!o.on || !d?.ac.length) return [];
  const data = d.ac.map((a) => ({ ...a, k: acKind(a) })).sort((a, b) => (a.k === "other" ? 0 : 1) - (b.k === "other" ? 0 : 1));
  const tipOf = (a: Ac & { k: AcKind }) => `<b>${AC_KINDS[a.k].label}</b><br/>${acName(a)}<br/>`
    + `${acAlt(a)}${a.gs != null ? ` · ${Math.round(a.gs * KT)} km/h` : ""}${a.squawk ? ` · squawk ${a.squawk}` : ""}`
    + `${a.emergency && a.emergency !== "none" ? `<br/><b>sygnał alarmowy: ${a.emergency}</b>` : ""}`
    + `<br/>ADS-B ${new Date(d.t).toLocaleTimeString("pl-PL")} · ${d.zrodlo}`;
  return [
    new TextLayer({ id: "aircraft", data, getPosition: (a: any) => [a.lon, a.lat], getText: () => "▲", characterSet: ["▲"],
      getAngle: (a: any) => -(a.track ?? 0), getSize: (a: any) => (a.k === "other" ? 13 : 19), getColor: (a: any) => AC_KINDS[a.k as AcKind].color,
      outlineWidth: 3, outlineColor: [17, 19, 23, 255], fontSettings: { sdf: true }, pickable: true,
      onHover: (i: any) => o.tip(i.object ? tipOf(i.object) : null, i) }),
    ...(o.zoom >= 9 ? [new TextLayer({ id: "aircraft-lbl", data: data.filter((a) => a.k !== "other" || o.zoom >= 10.5),
      getPosition: (a: any) => [a.lon, a.lat], getText: (a: any) => (a.flight || a.r || "").trim(), getSize: 11,
      getColor: [245, 246, 248, 230], getPixelOffset: [0, 16], outlineWidth: 2, outlineColor: [17, 19, 23, 255], fontSettings: { sdf: true } })] : []),
  ];
}
