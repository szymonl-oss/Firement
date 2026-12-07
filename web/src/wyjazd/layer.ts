/** Warstwa mapy karty wyjazdowej: miejsce, okrąg sąsiedztwa (300 m, założenie), obrys obiektu w miejscu, obiekty
 *  niebezpieczne i z ludźmi z numerami jak w karcie, zbiornik ppoż. i najbliższa woda powierzchniowa. */
import { PathLayer, PolygonLayer, ScatterplotLayer, TextLayer } from "@deck.gl/layers";
import type { Tip } from "../map/types";
import { DANGER_KINDS, NEAR_M, fmtM, dir8 } from "./core";
import type { Departure } from "./card";

const esc = (s: any) => String(s ?? "").replace(/[<>&]/g, (c) => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;" }[c]!));

/** Punkt w odległości m i azymucie brg od (lat, lon) — rzut lokalny. */
export function offset(lat: number, lon: number, m: number, brg: number): [number, number] {
  const b = (brg * Math.PI) / 180;
  return [lon + (m * Math.sin(b)) / (111320 * Math.cos((lat * Math.PI) / 180)), lat + (m * Math.cos(b)) / 110540];
}
const circle = (lat: number, lon: number, m: number) => Array.from({ length: 73 }, (_, i) => offset(lat, lon, m, i * 5));

export function buildDepartureLayer(d: Departure | null, o: { tip: Tip }): any[] {
  if (!d) return [];
  const L: any[] = [];
  if (d.route?.coords?.length) L.push(new PathLayer({ id: "dep-route", data: [d.route], getPath: (r: any) => r.coords, widthUnits: "pixels",
    getWidth: 5, getColor: [31, 111, 235, 220], getDashArray: [8, 5], capRounded: true, jointRounded: true, pickable: true,
    onHover: (i: any) => o.tip(i.object ? `<b>Trasa z ${esc(i.object.from)}</b><br/>${((i.object.length_m || 0) / 1000).toFixed(1)} km, ok. ${Math.round((i.object.time_s || 0) / 60)} min (wóz ciężki)` : null, i) } as any));
  const polys = d.here.flatMap((h, k) => (h.r.shape?.polys || []).map((p) => ({ p, k, h })));
  if (polys.length) L.push(new PolygonLayer({
    id: "dep-here", data: polys, getPolygon: (x: any) => x.p, stroked: true, filled: true, lineWidthUnits: "pixels",
    getFillColor: (x: any) => (x.k === 0 ? [255, 196, 0, 70] : [255, 196, 0, 30]), getLineColor: [255, 170, 0, 255], getLineWidth: (x: any) => (x.k === 0 ? 3 : 1.5),
    pickable: true, onHover: (i: any) => o.tip(i.object ? `<b>W miejscu: ${esc(i.object.h.r.name || i.object.h.r.kindLabel)}</b><br/>${esc(i.object.h.r.kindLabel)}` : null, i),
  }));
  L.push(new PathLayer({ id: "dep-ring", data: [circle(d.lat, d.lon, NEAR_M)], getPath: (p: any) => p, widthUnits: "pixels", getWidth: 2,
    getColor: [215, 38, 61, 200], getDashArray: [6, 4] } as any));
  const near = d.near.map((h, k) => ({ h, n: k + 1, pos: [h.r.lon, h.r.lat] as [number, number] }));
  if (near.length) {
    L.push(new ScatterplotLayer({ id: "dep-near", data: near, getPosition: (x: any) => x.pos, radiusUnits: "pixels", getRadius: 10,
      stroked: true, lineWidthUnits: "pixels", getLineWidth: 2, getLineColor: [255, 255, 255, 255],
      getFillColor: (x: any) => (DANGER_KINDS.has(x.h.r.kind) ? [124, 58, 237, 240] : [214, 69, 69, 240]), pickable: true,
      onHover: (i: any) => o.tip(i.object ? `<b>${i.object.n}. ${esc(i.object.h.r.name || i.object.h.r.kindLabel)}</b><br/>${esc(i.object.h.r.kindLabel)} · ${fmtM(i.object.h.m)} ${dir8(i.object.h.brg)}` : null, i) }));
    L.push(new TextLayer({ id: "dep-near-n", data: near, getPosition: (x: any) => x.pos, getText: (x: any) => String(x.n), getSize: 12,
      getColor: [255, 255, 255, 255], fontWeight: 700, sizeUnits: "pixels", fontFamily: "Inter, system-ui, sans-serif" } as any));
  }
  const water: { pos: [number, number]; label: string }[] = [];
  if (d.water.point) water.push({ pos: [d.water.point.r.lon, d.water.point.r.lat], label: `zbiornik ppoż. ${fmtM(d.water.point.m)}` });
  const s = d.water.surface;
  if (s && !s.inside && s.m <= 3000) water.push({ pos: offset(d.lat, d.lon, s.m, s.brg), label: `${s.name || s.kind} ${fmtM(s.m)}` });
  if (water.length) L.push(new ScatterplotLayer({ id: "dep-water", data: water, getPosition: (x: any) => x.pos, radiusUnits: "pixels",
    getRadius: 8, stroked: true, lineWidthUnits: "pixels", getLineWidth: 2, getLineColor: [255, 255, 255, 255], getFillColor: [31, 119, 180, 240],
    pickable: true, onHover: (i: any) => o.tip(i.object ? `<b>Woda</b><br/>${esc(i.object.label)}` : null, i) }));
  L.push(new ScatterplotLayer({ id: "dep-pt", data: [[d.lon, d.lat]], getPosition: (p: any) => p, radiusUnits: "pixels", getRadius: 9,
    stroked: true, lineWidthUnits: "pixels", getLineWidth: 3, getFillColor: [215, 38, 61, 255], getLineColor: [255, 255, 255, 255] }));
  return L;
}
