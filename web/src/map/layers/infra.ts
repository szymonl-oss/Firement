/** Infrastruktura (OSM, 9 sektorów): linie pod punktami, drogi najniżej, obiekty gęste od przybliżenia 8,
 *  filtry „tylko w strefie Q 1%” i „tylko zagrożone”. Przeniesione z dawnej mapy widoku Infrastruktura. */
import { useEffect, useMemo, useState } from "react";
import { GeoJsonLayer, ScatterplotLayer } from "@deck.gl/layers";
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
      get(url).then((d) => setData((x) => ({ ...x, [id]: d }))).catch(() => setData((x) => ({ ...x, [id]: { rows: [], features: [] } })));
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
        pts.push({ id: r[0], kind: k, lon: r[1], lat: r[2], name: r[3], crit: r[4], isok: r[5] });
      }
    }
    return pts;
  }, [key, kinds, data, onlyQ1, onlyHot, hotIds, dense]);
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
    return { lines, pts };
  }, [kinds, lineData, ptsData, o.selId, zb, zoom >= 7, zoom >= 10]);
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
