/** Warstwa mapy gotowego planu: strefa (komórki z poziomem, luki pokrycia, brak dojazdu), obiekty PSP w strefie (kolor
 *  kategorii), infrastruktura, jednostki i przesunięcia — dla planu z prognozy; dla zdarzenia: strefy, rozprzestrzenianie,
 *  hazmat, woda, obiekty, trasy dojazdu, ewakuacja, SD/PPS. */
import { GeoJsonLayer, PathLayer, ScatterplotLayer } from "@deck.gl/layers";
import { H3HexagonLayer } from "@deck.gl/geo-layers";
import { RISK_COLORS } from "../api";
import type { Tip } from "../map/types";

const rgb = (h: string): [number, number, number] => {
  const x = h.replace("#", "");
  return [parseInt(x.slice(0, 2), 16), parseInt(x.slice(2, 4), 16), parseInt(x.slice(4, 6), 16)];
};
const LV_ALPHA = [0, 0, 60, 110, 150];
const esc = (s: any) => String(s ?? "").replace(/[<>&]/g, (c) => ({ "<": "&lt;", ">": "&gt;", "&": "&amp;" }[c]!));

/** Kolory elementów planu zdarzenia (t = rodzaj elementu z incident_plan._map). */
export const PLAN_RGB: Record<string, [number, number, number]> = {
  incident: [215, 38, 61], zone: [239, 125, 22], spread: [215, 38, 61], hazmat: [124, 58, 237], water: [31, 119, 180],
  obj: [90, 98, 110], route: [31, 79, 191], evac_zone: [214, 69, 69], evac_route: [46, 139, 87], sd: [20, 20, 20], pps: [46, 139, 87],
  unit: [31, 79, 191], move: [124, 58, 237], infra: [55, 65, 81], gap: [124, 58, 237], cut: [30, 30, 30],
};
const T_LABEL: Record<string, string> = { incident: "miejsce zdarzenia", zone: "strefa", spread: "rozprzestrzenianie (poglądowo)",
  hazmat: "strefa hazmat", water: "woda", obj: "obiekt PSP", route: "trasa dojazdu", evac_zone: "strefa ewakuacji",
  evac_route: "trasa ewakuacji", sd: "miejsce SD (stanowisko dowodzenia)", pps: "punkt przyjęcia sił", unit: "jednostka", move: "przesunięcie" };

export function buildPlan(plan: any | null, o: { tip: Tip }): any[] {
  if (!plan?.map) return [];
  const m = plan.map;
  const L: any[] = [];
  if (plan.kind === "delta") {
    const cats: Record<string, string> = Object.fromEntries((plan.impact?.objects?.categories || []).map((c: any) => [c.id, c.kolor || "#5a626e"]));
    L.push(new H3HexagonLayer({
      id: "plan-cells", data: m.cells || [], getHexagon: (c: any) => c.h3, extruded: false, stroked: true, filled: true,
      getFillColor: (c: any) => [...rgb(RISK_COLORS[c.level] || "#c9ccd1"), LV_ALPHA[c.level] ?? 60],
      getLineColor: (c: any) => (c.cut ? [...PLAN_RGB.cut, 255] : c.gap ? [...PLAN_RGB.gap, 255] : [255, 255, 255, 140]),
      getLineWidth: (c: any) => (c.cut || c.gap ? 3 : 1), lineWidthUnits: "pixels", pickable: true,
      onHover: (x: any) => o.tip(x.object ? `<b>Plan: strefa — poziom ${["brak", "niskie", "umiarkowane", "wysokie", "bardzo wysokie"][x.object.level]}</b>`
        + `<br/>od ${x.object.date}` + (x.object.gap ? "<br/>luka pokrycia (> 20 min PSP i > 15 min OSP)" : "")
        + (x.object.cut ? "<br/>brak dojazdu PSP przy zalanych drogach" : "") + (x.object.no_water ? "<br/>brak hydrantu w komórce (OSM)" : "") : null, x),
    }));
    const moves = (m.features?.features || []).filter((f: any) => f.properties.t === "move");
    if (moves.length) L.push(new PathLayer({
      id: "plan-moves", data: moves, getPath: (f: any) => f.geometry.coordinates, getColor: [...PLAN_RGB.move, 220], widthUnits: "pixels",
      getWidth: 3, pickable: true,
      onHover: (x: any) => o.tip(x.object ? `<b>Plan: przesunięcie</b><br/>${esc(x.object.properties.name)} · ${esc(x.object.properties.type)} · ${x.object.properties.minutes} min` : null, x),
    }));
    const units = (m.features?.features || []).filter((f: any) => f.properties.t === "unit");
    L.push(new ScatterplotLayer({
      id: "plan-units", data: units, getPosition: (f: any) => f.geometry.coordinates, radiusUnits: "pixels",
      getRadius: (f: any) => (f.properties.kind === "PSP" ? 6 : 4), getFillColor: (f: any) => (f.properties.kind === "PSP" ? [...PLAN_RGB.unit, 230] : [255, 255, 255, 230]),
      getLineColor: [...PLAN_RGB.unit, 255], stroked: true, lineWidthUnits: "pixels", getLineWidth: 1.5, pickable: true,
      onHover: (x: any) => o.tip(x.object ? `<b>${esc(x.object.properties.name)}</b><br/>${x.object.properties.kind}` +
        (x.object.properties.minutes != null ? ` · dojazd do strefy ${x.object.properties.minutes} min` : " KSRG (w strefie lub obok)") +
        ` · gotowe zastępy: ${x.object.properties.ready ?? 0}` + (x.object.properties.sample ? "<br/>dane przykładowe" : "") : null, x),
    }));
    L.push(new ScatterplotLayer({
      id: "plan-objects", data: plan.impact?.objects?.items || [], getPosition: (d: any) => [d.lon, d.lat], radiusUnits: "pixels",
      getRadius: (d: any) => (d.q1 ? 6 : 4.5), getFillColor: (d: any) => [...rgb(cats[d.kategoria] || "#5a626e"), plan.hazard === "flood" && !d.q1 ? 90 : 235], stroked: true,
      getLineColor: (d: any) => (d.q1 ? [31, 119, 180, 255] : [255, 255, 255, 255]), lineWidthUnits: "pixels", getLineWidth: (d: any) => (d.q1 ? 2.5 : 1.2),
      pickable: true,
      onHover: (x: any) => o.tip(x.object ? `<b>${esc(x.object.name || x.object.rodzaj)}</b><br/>${esc(x.object.rodzaj)}` +
        (x.object.atrybuty?.uczniowie ? ` · ${x.object.atrybuty.uczniowie} uczniów` : "") + (x.object.q1 ? "<br/>strefa zalewowa Q 1%" : "") +
        `<br/><span class="muted">źródło: ${esc(x.object.zrodlo)}</span>` : null, x),
    }));
    L.push(new ScatterplotLayer({
      id: "plan-infra", data: (plan.impact?.infra?.items || []).filter((i: any) => i.lat != null), getPosition: (d: any) => [d.lon, d.lat],
      radiusUnits: "pixels", getRadius: 4, getFillColor: [...PLAN_RGB.infra, 230], stroked: true, getLineColor: [255, 255, 255, 255],
      lineWidthUnits: "pixels", getLineWidth: 1, pickable: true,
      onHover: (x: any) => o.tip(x.object ? `<b>${esc(x.object.name || x.object.label)}</b><br/>${esc(x.object.label)} · infrastruktura krytyczna` : null, x),
    }));
    return L;
  }
  const feats = m.features?.features || [];
  const order = ["evac_zone", "zone", "hazmat", "spread", "route", "evac_route", "water", "obj", "sd", "pps", "incident"];
  const sorted = [...feats].sort((a: any, b: any) => order.indexOf(a.properties.t) - order.indexOf(b.properties.t));
  L.push(new GeoJsonLayer({
    id: "plan-incident", data: { type: "FeatureCollection", features: sorted } as any, pickable: true, stroked: true, filled: true,
    pointType: "circle", pointRadiusUnits: "pixels", lineWidthUnits: "pixels",
    getFillColor: (f: any) => { const c = PLAN_RGB[f.properties.t] || [90, 98, 110]; return f.geometry.type === "Point" ? [...c, 235] : [...c, f.properties.t === "spread" ? 50 : 35]; },
    getLineColor: (f: any) => { const c = PLAN_RGB[f.properties.t] || [90, 98, 110]; return f.geometry.type === "Point" ? [255, 255, 255, 255] : [...c, 230]; },
    getLineWidth: (f: any) => (f.properties.t === "route" || f.properties.t === "evac_route" ? 3.5 : 2),
    getPointRadius: (f: any) => (f.properties.t === "incident" ? 9 : f.properties.t === "sd" || f.properties.t === "pps" ? 7 : 4.5),
    onHover: (x: any) => {
      const p = x.object?.properties;
      o.tip(p ? `<b>Plan: ${T_LABEL[p.t] || p.t}</b>` + (p.name ? `<br/>${esc(p.name)}` : "") + (p.rodzaj ? `<br/>${esc(p.rodzaj)}` : "")
        + (p.kind && p.t === "water" ? `<br/>${esc(p.kind)} · ${p.m} m` : "") + (p.eta ? `<br/>ok. ${Math.round(p.eta)} min` : "")
        + (p.hours ? `<br/>w ciągu ${p.hours} h` : "") + (p.rank ? ` · miejsce nr ${p.rank}` : "") : null, x);
    },
  }));
  return L;
}
