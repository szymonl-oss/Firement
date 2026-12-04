/** Warstwa „Akcje”: otwarte zdarzenia dziennika akcji (kolor = status, większy znacznik = pilne, obwódka = zaznaczone). */
import { PathLayer, ScatterplotLayer, TextLayer } from "@deck.gl/layers";
import { latLngToCell } from "h3-js";
import { CALL_PRIORITY, CALL_RGB, STATUS_RGB, type Call, type Incident, type Proposal } from "./store";
import type { Tip, Pick } from "../map/types";

export function buildLive(incidents: Incident[], o: { on: boolean; selId?: string; tip: Tip; pick: Pick }) {
  if (!o.on || !incidents.length) return [];
  const vis = incidents.filter((i) => i.status !== "zakończone");
  return [
    new ScatterplotLayer({
      id: "live-incidents", data: vis, getPosition: (i: Incident) => [i.lon, i.lat], radiusUnits: "pixels",
      getRadius: (i: Incident) => (i.priority === 1 ? 10 : 8), stroked: true, lineWidthUnits: "pixels",
      getLineWidth: (i: Incident) => (String(i.id) === o.selId ? 3.5 : 2),
      getFillColor: (i: Incident) => [...STATUS_RGB[i.status] || [120, 128, 138], 235],
      getLineColor: (i: Incident) => (String(i.id) === o.selId ? [31, 79, 191, 255] : [255, 255, 255, 255]),
      updateTriggers: { getLineWidth: [o.selId], getLineColor: [o.selId] }, pickable: true,
      onClick: (x: any) => x.object && o.pick({ type: "op", id: String(x.object.id), lat: x.object.lat, lon: x.object.lon }),
      onHover: (x: any) => o.tip(x.object ? `<b>#${x.object.id} ${x.object.title}</b><br/>${x.object.status} · ${x.object.units_active ?? 0} zast.` +
        (x.object.mode === "exercise" ? "<br/>ĆWICZENIE" : "") : null, x),
    }),
    new TextLayer({
      id: "live-incidents-label", data: vis, getPosition: (i: Incident) => [i.lon, i.lat], getText: (i: Incident) => `#${i.id}`,
      getSize: 11, getColor: [26, 30, 35, 255], getPixelOffset: [0, -17], fontWeight: 600, outlineWidth: 3,
      outlineColor: [255, 255, 255, 230], fontSettings: { sdf: true }, characterSet: "auto",
    }),
  ];
}

/** Warstwa kolejki zgłoszeń: punkty (kolor = priorytet, obwódka = stan), trasy zastępów (przyjęte — ciągłe, proponowane
 *  przez AI — półprzezroczyste) i liczniki skupisk przy małym przybliżeniu. */
export function buildCalls(calls: Call[], proposals: Proposal[], o: { on: boolean; selId?: string; zoom: number; tip: Tip; pick: Pick }) {
  const open = calls.filter((c) => c.status === "nowe" || c.status === "przydzielone" || c.status === "w realizacji");
  if (!o.on || !open.length) return [];
  const byId = new Map(open.map((c) => [c.id, c]));
  type Path = { path: [number, number][]; kind: "route" | "proposal"; label: string };
  const paths: Path[] = [];
  const units = new Map<string, Call[]>();
  for (const c of open) if (c.unit_id && c.unit_lat != null && c.unit_lon != null) {
    if (!units.has(c.unit_id)) units.set(c.unit_id, []);
    units.get(c.unit_id)!.push(c);
  }
  for (const cs of units.values()) {
    cs.sort((a, b) => (a.route_seq ?? 0) - (b.route_seq ?? 0));
    paths.push({ path: [[cs[0].unit_lon!, cs[0].unit_lat!], ...cs.map((c) => [c.lon, c.lat] as [number, number])], kind: "route",
      label: `${cs[0].unit_name}: ${cs.map((c) => "#" + c.id).join(" → ")}` });
  }
  for (const p of proposals) if (p.status === "oczekuje" && p.kind === "przydzial" && p.params?.start) {
    const pts = (p.params.calls as number[]).map((id) => byId.get(id)).filter(Boolean) as Call[];
    if (pts.length) paths.push({ path: [[p.params.start[1], p.params.start[0]], ...pts.map((c) => [c.lon, c.lat] as [number, number])],
      kind: "proposal", label: `Propozycja AI: ${p.title}` });
  }
  const layers: any[] = [
    new PathLayer({
      id: "calls-routes", data: paths, getPath: (d: Path) => d.path, widthUnits: "pixels",
      getWidth: (d: Path) => (d.kind === "route" ? 2.5 : 2),
      getColor: (d: Path) => (d.kind === "route" ? [31, 79, 191, 220] : [124, 58, 237, 150]), pickable: true,
      onHover: (x: any) => o.tip(x.object ? x.object.label : null, x),
    }),
    new ScatterplotLayer({
      id: "calls", data: open, getPosition: (c: Call) => [c.lon, c.lat], radiusUnits: "pixels",
      getRadius: (c: Call) => (c.priority === 1 ? 7 : c.priority === 2 ? 6 : 5), stroked: true, lineWidthUnits: "pixels",
      getLineWidth: (c: Call) => (String(c.id) === o.selId ? 3 : c.status === "nowe" ? 1.5 : 2.5),
      getFillColor: (c: Call) => [...(CALL_RGB[c.priority] || CALL_RGB[3]), c.status === "nowe" ? 235 : 150] as any,
      getLineColor: (c: Call) => (String(c.id) === o.selId ? [26, 30, 35, 255] : c.status === "nowe" ? [255, 255, 255, 255] : [31, 79, 191, 255]),
      updateTriggers: { getLineWidth: [o.selId], getLineColor: [o.selId] }, pickable: true,
      onClick: (x: any) => x.object && o.pick({ type: "call", id: String(x.object.id), lat: x.object.lat, lon: x.object.lon }),
      onHover: (x: any) => o.tip(x.object ? `<b>#${x.object.id} ${CALL_PRIORITY[x.object.priority]} ${x.object.category_label}</b><br/>${x.object.status}` +
        `${x.object.unit_name ? " · " + x.object.unit_name : ""}<br/>${x.object.reason || ""}` : null, x),
    }),
  ];
  if (o.zoom < 10.5) {             // skupiska: liczba otwartych zgłoszeń w komórce H3 r6 (≥ 3)
    const cells = new Map<string, { n: number; p1: number; lat: number; lon: number }>();
    for (const c of open) {
      const h = latLngToCell(c.lat, c.lon, 6);
      const x = cells.get(h) || { n: 0, p1: 0, lat: 0, lon: 0 };
      x.n++; x.p1 += c.priority === 1 ? 1 : 0; x.lat += c.lat; x.lon += c.lon;
      cells.set(h, x);
    }
    const cl = [...cells.values()].filter((x) => x.n >= 3).map((x) => ({ ...x, lat: x.lat / x.n, lon: x.lon / x.n }));
    layers.push(new TextLayer({
      id: "calls-clusters", data: cl, getPosition: (x: any) => [x.lon, x.lat], getText: (x: any) => `${x.n}`, getSize: 13,
      getColor: (x: any) => (x.p1 ? [200, 32, 47, 255] : [26, 30, 35, 255]), getPixelOffset: [0, -16], fontWeight: 700, outlineWidth: 4,
      outlineColor: [255, 255, 255, 240], fontSettings: { sdf: true }, characterSet: "auto",
    }));
  }
  return layers;
}
