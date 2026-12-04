/** Infrastruktura (OSM, 9 sektorów): linie pod punktami, drogi najniżej, obiekty gęste od przybliżenia 8,
 *  filtry „tylko w strefie Q 1%” i „tylko zagrożone”. Przeniesione z dawnej mapy widoku Infrastruktura. */
import { getTheme } from "../../theme";
import { useEffect, useMemo, useState } from "react";
import { GeoJsonLayer, ScatterplotLayer, TextLayer } from "@deck.gl/layers";
import { CollisionFilterExtension } from "@deck.gl/extensions";
import { get, hexToRgb } from "../../api";
import { SECTOR_COLOR, LINE_WIDTH, DENSE, type Kind } from "../../Infra";
import { LEVEL_NAMES } from "../../Delta";
import type { Tip, Pick } from "../types";

export const infraKinds = (on: Set<string>) => [...on].filter((x) => x.startsWith("infra:")).map((x) => x.slice(6));

export function useInfraData(on: Set<string>, kinds: Record<string, Kind>) {
  const [data, setData] = useState<Record<string, any>>({});
  const ids = infraKinds(on);
  useEffect(() => {
    ids.filter((id) => kinds[id]?.count && !data[id]).forEach((id) => {
      const k = kinds[id];
      setData((x) => ({ ...x, [id]: x[id] || { loading: true, rows: [], features: [] } }));
      const url = k.geom === "line" ? `/api/infra/lines?kind=${id}` : `/api/infra/points?kind=${id}`;
      Promise.all([get(url), k.geom === "point" && k.shapes ? get(`/api/infra/areas?kind=${id}`).catch(() => null) : Promise.resolve(null)])
        .then(([d, a]) => setData((x) => ({ ...x, [id]: { ...d, areas: a?.features || [] } })))
        .catch(() => setData((x) => ({ ...x, [id]: { rows: [], features: [], areas: [] } })));
    });
  }, [ids.join(","), kinds]);
  return data;
}

export function useInfraLayers(o: { on: Set<string>; kinds: Record<string, Kind>; data: Record<string, any>; onlyQ1: boolean; onlyHot: boolean;
  hotIds: Set<string>; zoom: number; selId?: string; tip: Tip; pick: Pick }) {
  const { on, kinds, data, onlyQ1, onlyHot, hotIds, zoom, tip, pick } = o;
  const ids = infraKinds(on).filter((k) => kinds[k] && data[k]);
  const key = ids.join(",");
  const dense = zoom >= 8;
  const zq = Math.floor(zoom * 2) / 2;          // obrys vs punkt: próg co pół poziomu przybliżenia
  // dane warstw niezależne od powiększenia i zaznaczenia — inaczej deck.gl przelicza geometrię przy każdym ruchu
  const lineData = useMemo(() => {
    const out: Record<string, any> = {};
    for (const k of ids) {
      if (kinds[k].geom !== "line") continue;
      let feats = data[k].features || [];
      if (onlyQ1) feats = feats.filter((f: any) => f.properties.q);
      if (onlyHot) feats = [];                       // zagrożenia liczone dla obiektów punktowych
      out[k] = { type: "FeatureCollection", features: feats };
    }
    return out;
  }, [key, kinds, data, onlyQ1, onlyHot]);
  const ptsData = useMemo(() => {
    const pts: any[] = [];
    for (const k of ids) {
      if (kinds[k].geom !== "point" || (DENSE.has(k) && !dense)) continue;
      for (const r of data[k].rows || []) {
        if (onlyQ1 && !(r[5] >= 2)) continue;
        if (onlyHot && !hotIds.has(r[0])) continue;
        if (r[6] != null && zq >= r[6]) continue;   // rysowany obrysem
        pts.push({ id: r[0], kind: k, lon: r[1], lat: r[2], name: r[3], crit: r[4], isok: r[5] });
      }
    }
    return pts;
  }, [key, kinds, data, onlyQ1, onlyHot, hotIds, dense, zq]);
  const areaData = useMemo(() => {
    const feats: any[] = [];
    for (const k of ids) {
      for (const f of data[k].areas || []) {
        if (zq < f.properties.z) continue;
        if (onlyQ1 && !(f.properties.i >= 2)) continue;
        if (onlyHot && !hotIds.has(f.properties.id)) continue;
        feats.push({ ...f, properties: { ...f.properties, kind: k } });
      }
    }
    return feats;
  }, [key, data, onlyQ1, onlyHot, hotIds, zq]);
  const zb = zoom < 6.5 ? 0 : zoom < 7 ? 1 : zoom < 8 ? 2 : zoom < 10 ? 3 : 4;
  return useMemo(() => {
    const lines: any[] = [];
    const sid = o.selId;
    const lineIds = Object.keys(lineData).sort((a, b) => (kinds[a].sector === "drogi" ? -1 : 0) - (kinds[b].sector === "drogi" ? -1 : 0));
    for (const k of lineIds) {
      if (k === "droga_glowna" && zoom < 7) continue;
      const kd = kinds[k];
      const rgb = hexToRgb(SECTOR_COLOR[kd.sector], k === "droga_glowna" ? 140 : 220);
      lines.push(new GeoJsonLayer({
        id: `l-${k}`, data: lineData[k], stroked: true, filled: false, pickable: true, lineWidthUnits: "pixels",
        getLineWidth: (f: any) => (LINE_WIDTH[k] ?? 1.2) * (k === "linia_wn" && f.properties.c >= 3 ? 1.7 : 1) * (zoom >= 10 ? 1.5 : 1),
        getLineColor: (f: any) => (sid === f.properties.id ? [255, 255, 255, 255] : rgb),
        updateTriggers: { getLineColor: [sid], getLineWidth: [zoom >= 10] },
        onClick: (i: any) => i.object && pick({ type: "infra", id: i.object.properties.id, kind: k, props: i.object.properties, at: i.coordinate }),
        onHover: (i: any) => tip(i.object ? `<b>${i.object.properties.n || kd.label}</b><br/>${kd.label}` +
          (i.object.properties.v ? ` · ${i.object.properties.v.split(";").map((x: string) => Math.round(+x / 1000) + " kV").join("/")}` : "") +
          `<br/>odcinek ${i.object.properties.km} km` + (i.object.properties.q ? " · przecina strefę zalewową ISOK Q 1%" : "") : null, i),
      }));
    }
    const pts: any[] = [];
    if (ptsData.length) {
      pts.push(new ScatterplotLayer({
        id: "infra-pts", data: ptsData, getPosition: (p: any) => [p.lon, p.lat], radiusUnits: "pixels", pickable: true,
        getRadius: (p: any) => (p.crit >= 3 ? 5 : p.crit === 2 ? 3.5 : 2.3) * (zoom < 6.5 ? 0.55 : zoom < 8 ? 0.8 : zoom >= 10 ? 1.4 : 1),
        stroked: zoom >= 6.5 || !!sid, lineWidthUnits: "pixels", getLineWidth: (p: any) => (sid === p.id ? 3 : 1),
        getFillColor: (p: any) => hexToRgb(SECTOR_COLOR[kinds[p.kind].sector], 235),
        getLineColor: (p: any) => (sid === p.id ? [255, 255, 255, 255] : [17, 19, 23, 255]),
        updateTriggers: { getLineColor: [sid], getLineWidth: [sid], getRadius: [zb] },
        onClick: (i: any) => i.object && pick({ type: "infra", id: i.object.id, kind: i.object.kind, name: i.object.name }),
        onHover: (i: any) => tip(i.object ? `<b>${i.object.name || kinds[i.object.kind].label}</b><br/>${kinds[i.object.kind].label}` +
          `<br/>krytyczność ${i.object.crit}` + (i.object.isok >= 2 ? " · w strefie zalewowej ISOK" : "") : null, i),
      }));
    }
    const areas = areaData.length ? areaLayers("infra-areas", areaData, kinds, { sid, tip, pick, labels: zoom >= 8 }) : [];
    return { lines, pts, areas };
  }, [kinds, lineData, ptsData, areaData, o.selId, zb, zoom >= 7, zoom >= 8, zoom >= 10]);
}

/** Zagrożona infrastruktura (lekka warstwa scalonej mapy): tylko obiekty z listy ekspozycji — białe punkty z ciemną
 *  obwódką, czytelne na każdym poziomie zagrożenia (poziom pokazuje komórka pod spodem, sektor — dymek).
 *  Pełne sektory z OSM — osobno, na żądanie. */
export function buildHotInfra(o: { on: Set<string>; hot: any[]; kinds: Record<string, Kind>; zoom: number; selId?: string; tip: Tip; pick: Pick }) {
  if (!o.on.has("hotinfra") || !o.hot.length) return [];
  const sid = o.selId;
  return [new ScatterplotLayer({
    id: "hot-infra", data: o.hot, getPosition: (r: any) => [r.lon, r.lat], radiusUnits: "pixels", pickable: true,
    getRadius: (r: any) => (r.crit >= 3 ? 4.5 : 3.2) * (o.zoom < 6.5 ? 0.8 : o.zoom >= 10 ? 1.4 : 1),
    stroked: true, lineWidthUnits: "pixels", getLineWidth: (r: any) => (sid === r.id ? 3 : 1.5),
    getFillColor: [245, 246, 248, 245],
    getLineColor: (r: any) => (sid === r.id ? [76, 141, 255, 255] : [17, 19, 23, 255]),
    updateTriggers: { getLineColor: [sid], getLineWidth: [sid], getRadius: [o.zoom < 6.5, o.zoom >= 10] },
    onClick: (i: any) => i.object && o.pick({ type: "infra", id: i.object.id, kind: i.object.kind, name: i.object.name }),
    onHover: (i: any) => o.tip(i.object ? `<b>${i.object.name || i.object.label}</b><br/>${i.object.label} (${o.kinds[i.object.kind]?.sector ?? ""}) · krytyczność ${i.object.crit}` +
      `<br/>${i.object.hazard_name}: ${LEVEL_NAMES[i.object.level]} (${String(i.object.date).slice(5)})` + (i.object.isok >= 2 ? "<br/>w strefie zalewowej ISOK" : "") : null, i),
  })];
}

const fmtKm2 = (a: number) => (a >= 10 ? Math.round(a) : a).toString().replace(".", ",");

/** Obrysy dużych obiektów: wypełnienie w kolorze sektora (~25%), obwódka; nazwa bez nakładania (kolizje). */
export function areaLayers(id: string, feats: any[], kinds: Record<string, Kind>, o: { sid?: string; tip: Tip; pick: Pick; labels: boolean; dim?: boolean }) {
  const col = (f: any) => SECTOR_COLOR[kinds[f.properties.kind]?.sector] || "#9aa4b2";
  const a = o.dim ? 0.5 : 1;
  const out: any[] = [new GeoJsonLayer({
    id, data: feats, stroked: true, filled: true, pickable: true, lineWidthUnits: "pixels",
    getFillColor: (f: any) => hexToRgb(col(f), Math.round((o.sid === f.properties.id ? 110 : 60) * a)),
    getLineColor: (f: any) => (o.sid === f.properties.id ? [255, 255, 255, 255] : hexToRgb(col(f), Math.round(230 * a))),
    getLineWidth: (f: any) => (o.sid === f.properties.id ? 2.5 : f.properties.c >= 3 ? 1.6 : 1.1),
    updateTriggers: { getFillColor: [o.sid, a], getLineColor: [o.sid, a], getLineWidth: [o.sid] },
    onClick: (i: any) => i.object && o.pick({ type: "infra", id: i.object.properties.id, kind: i.object.properties.kind, name: i.object.properties.n }),
    onHover: (i: any) => {
      const p = i.object?.properties;
      o.tip(p ? `<b>${p.n || kinds[p.kind]?.label}</b><br/>${kinds[p.kind]?.label} · ${fmtKm2(p.a)} km²` +
        (p.s ? ` · ${p.s}` : "") + (p.q ? `<br/>${Math.round(p.q * 100)}% obrysu w strefie zalewowej ISOK Q 1%` : "") +
        (p.o ? "<br/>obrys terenu zakładu z OSM — przybliżony" : "") : null, i);
    },
  })];
  if (o.labels) {
    const named = feats.filter((f) => f.properties.n);
    const dark = getTheme() === "dark";
    if (named.length) out.push(new TextLayer({
      id: id + "-lbl", data: named, getText: (f: any) => f.properties.n, getPosition: (f: any) => labelAt(f),
      getSize: 11.5, getColor: dark ? [235, 238, 243, 235] : [38, 42, 50, 235], outlineWidth: 4,
      outlineColor: dark ? [17, 19, 23, 220] : [255, 255, 255, 235], fontSettings: { sdf: true, fontSize: 64, buffer: 6 }, fontWeight: 600,
      fontFamily: "Inter, system-ui, sans-serif", characterSet: "auto", billboard: true, sizeUnits: "pixels",
      extensions: [new CollisionFilterExtension()], getCollisionPriority: (f: any) => f.properties.a, collisionGroup: "labels",
    } as any));
  }
  return out;
}

/** Punkt etykiety: środek ramki największego pierścienia (wystarczy dla jezior i lotnisk; liczone raz na obiekt). */
const _lbl = new WeakMap<object, [number, number]>();
function labelAt(f: any): [number, number] {
  const c = _lbl.get(f);
  if (c) return c;
  const polys = f.geometry.type === "MultiPolygon" ? f.geometry.coordinates : [f.geometry.coordinates];
  let best: number[][] = polys[0][0], n = 0;
  for (const p of polys) if (p[0].length > n) { n = p[0].length; best = p[0]; }
  let x0 = 180, x1 = -180, y0 = 90, y1 = -90;
  for (const [x, y] of best) { x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y); }
  const r: [number, number] = [(x0 + x1) / 2, (y0 + y1) / 2];
  _lbl.set(f, r);
  return r;
}

/** Warstwa „Duże obiekty (obrysy)”: jeziora i zbiorniki ≥ 1 km², lotniska, elektrownie (konwencjonalne; farmy PV
 *  i wiatrowe ≥ 1 km²), kopalnie ≥ 50 ha, rafinerie i bazy paliw, porty, zakłady Seveso — od skali kraju obrysem,
 *  poniżej progu czytelności małym punktem. */
export const BIG_KINDS: Record<string, (p: any) => boolean> = {
  jezioro: (p) => p.a >= 1, zbiornik: (p) => p.a >= 1, lotnisko: () => true, port: () => true, baza_paliw: () => true,
  elektrownia: (p) => (p.s === "solar" || p.s === "wind" ? p.a >= 1 : true), kopalnia: (p) => p.a >= 0.5,
  seveso_zdr: () => true, seveso_zzr: () => true,
};

export function useBigAreas(on: boolean) {
  const [feats, setFeats] = useState<any[] | null>(null);
  useEffect(() => {
    if (!on || feats) return;
    Promise.all(Object.keys(BIG_KINDS).map((k) => get(`/api/infra/areas?kind=${k}`)
      .then((d: any) => (d.features || []).filter((f: any) => BIG_KINDS[k](f.properties)).map((f: any) => ({ ...f, properties: { ...f.properties, kind: k } })))
      .catch(() => [])))
      .then((xs) => setFeats(xs.flat()));
  }, [on]);
  return feats || [];
}

/** Wody poniżej progu obrysu bez kropki: jeziora i zbiorniki rysuje już podkład mapy. */
const WATER = new Set(["jezioro", "zbiornik"]);

/** Podział dużych obiektów wg przybliżenia: obrys / punkt / ukryty (te same liczby pokazuje legenda „Co widzisz”). */
export function splitBig(feats: any[], on: Set<string>, zoom: number) {
  const zq = Math.floor(zoom * 2) / 2;
  // pełny sektor włączony → jego obrysy rysuje warstwa sektora (bez dublowania)
  const own = new Set(infraKinds(on));
  const shown = feats.filter((f) => !own.has(f.properties.kind));
  const big = shown.filter((f) => zq >= f.properties.z);
  // poniżej progu czytelności obrysu: punkt tylko dla obiektów krytycznych (c = 3) albo tuż przed progiem —
  // na skali kraju setki kropek jezior i odkrywek to szum; wody rysuje podkład mapy
  const small = shown.filter((f) => zq < f.properties.z && !WATER.has(f.properties.kind) && (f.properties.c >= 3 || zq >= f.properties.z - 1))
    .map((f) => ({ ...f.properties, at: labelAt(f) }));
  return { big, small, hidden: shown.length - big.length - small.length, other: feats.length - shown.length };
}

export function buildBigAreas(o: { on: Set<string>; feats: any[]; kinds: Record<string, Kind>; zoom: number; selId?: string; tip: Tip; pick: Pick; dim?: boolean }) {
  if (!o.on.has("bigareas") || !o.feats.length) return [];
  const { big, small } = splitBig(o.feats, o.on, o.zoom);
  const out = areaLayers("big-areas", big, o.kinds, { sid: o.selId, tip: o.tip, pick: o.pick, labels: o.zoom >= 6.5, dim: o.dim });
  if (small.length) out.push(new ScatterplotLayer({
    id: "big-areas-pts", data: small, getPosition: (p: any) => p.at, radiusUnits: "pixels", getRadius: 2.6, pickable: true,
    getFillColor: (p: any) => hexToRgb(SECTOR_COLOR[o.kinds[p.kind]?.sector] || "#9aa4b2", o.dim ? 110 : 200),
    onClick: (i: any) => i.object && o.pick({ type: "infra", id: i.object.id, kind: i.object.kind, name: i.object.n }),
    onHover: (i: any) => o.tip(i.object ? `<b>${i.object.n || o.kinds[i.object.kind]?.label}</b><br/>${o.kinds[i.object.kind]?.label} · ${fmtKm2(i.object.a)} km²<br/><span class="muted">obrys od przybliżenia ${String(i.object.z).replace(".", ",")}</span>` : null, i),
  }));
  return out;
}
