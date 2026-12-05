/** Warstwa „Akcje”: otwarte zdarzenia dziennika akcji (kolor = status, większy znacznik = pilne, obwódka = zaznaczone). */
import { PathLayer, PolygonLayer, ScatterplotLayer, TextLayer } from "@deck.gl/layers";
import { latLngToCell } from "h3-js";
import { H3HexagonLayer } from "@deck.gl/geo-layers";
import { PathStyleExtension } from "@deck.gl/extensions";
import { CALL_PRIORITY, CALL_RGB, STATUS_RGB, type Call, type Incident, type Proposal, type Coverage, type TacFeature, type Tactical,
  type TerrainPlan, type AnyGeom } from "./store";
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

const TAC_RGB: Record<string, [number, number, number]> = { strefa: [200, 32, 47], sektor: [31, 79, 191], linia: [140, 20, 30],
  ewakuacja: [22, 130, 60], pps: [31, 79, 191], sd: [26, 30, 35], woda: [0, 150, 199], lkp: [124, 58, 237], sektor_p: [90, 98, 110],
  zamkniecie: [200, 32, 47], zbiorka: [22, 130, 60], trasa: [31, 79, 191], przetlaczanie: [0, 150, 199] };
const TAC_TXT: Record<string, string> = { pps: "PPS", sd: "SD", woda: "W", lkp: "LKP", zamkniecie: "×", zbiorka: "Z" };
const SECTOR_RGB: Record<string, [number, number, number]> = { nieprzeszukany: [90, 98, 110], "w trakcie": [217, 119, 6], przeszukany: [22, 130, 60] };
const HZ_RGB: Record<string, [number, number, number]> = { hz_zone: [200, 32, 47], hz_evac: [234, 88, 12] };
const AI_RGB: [number, number, number, number] = [124, 58, 237, 255];      // kolor czynności AI (jak znacznik „AI”)

/** Warstwa mapy taktycznej otwartego zdarzenia: rozprzestrzenianie 1/3/6 h, strefy i sektory, linie, PPS/SD/woda,
 *  punkty wody z OSM i zakłady Seveso w pobliżu. */
export function buildTactical(t: Tactical | null, o: { tip: Tip }) {
  if (!t) return [];
  const spread = [...t.spread].reverse();
  const feats = t.features;
  const secs = feats.filter((f) => f.kind === "sektor_p");
  const polys = feats.filter((f) => f.geom.type === "Polygon" && f.kind !== "sektor_p");
  const zones = [...(t.hazmat?.zones ?? [])].reverse();
  const secRgb = (f: TacFeature) => SECTOR_RGB[f.props?.status || "nieprzeszukany"] ?? SECTOR_RGB.nieprzeszukany;
  const lines = feats.filter((f) => f.geom.type === "LineString");
  const pts = feats.filter((f) => f.geom.type === "Point");
  const labelOf = (f: TacFeature) => (f.kind === "sektor" || f.kind === "strefa" ? f.label || "" : TAC_TXT[f.kind] || "");
  // obiekty postawione przez AI, jeszcze niepotwierdzone — przerywany kontur w kolorze AI i dopisek w podpowiedzi
  const aiP = feats.filter((f) => f.ai_pending);
  const aiTip = (f: TacFeature) => (f.ai_pending ? `<br/><i>AI — do potwierdzenia (czynność #${f.ai_pending}): Potwierdź albo Cofnij w karcie zdarzenia</i>` : "")
    + (f.props?.wstepna ? `<br/>strefa wstępna — ${f.props.basis || "założenie, do weryfikacji KDR"}` : "");
  const center = (f: TacFeature): [number, number] => {
    if (f.geom.type === "Point") return f.geom.coordinates;
    const c = f.geom.type === "Polygon" ? f.geom.coordinates[0].slice(0, -1) : f.geom.coordinates;
    return [c.reduce((a: number, p: number[]) => a + p[0], 0) / c.length, c.reduce((a: number, p: number[]) => a + p[1], 0) / c.length];
  };
  const terr = buildTerrain(t.terrain ?? null, o);
  const f60 = t.swarm?.ogien_za_60;
  const layers: any[] = [
    new PolygonLayer({
      // Prognosta: zasięg ognia za 60 min przy wietrze prognozowanym — kontur bez wypełnienia (szacunek, nie granica)
      id: "tac-fire60", data: f60 ? polysOf(f60.geometry).map((poly) => ({ poly })) : [], getPolygon: (x: any) => x.poly,
      stroked: true, filled: true, lineWidthUnits: "pixels", getLineWidth: 2, getFillColor: [200, 32, 47, 18],
      getLineColor: [200, 32, 47, 220], pickable: true,
      onHover: (x: any) => o.tip(x.object && f60 ? `<b>Ogień za 60 min</b> (Prognosta, szacunek)<br/>${f60.text}` : null, x),
    }),
    new PolygonLayer({
      // izochrony z modelu siatkowego bywają MultiPolygonami — po jednym wieloboku na element
      id: "tac-spread", data: spread.flatMap((f: any) => polysOf(f.geometry).map((c) => ({ ...f, poly: c }))),
      getPolygon: (f: any) => f.poly, stroked: true, filled: true, lineWidthUnits: "pixels",
      getLineWidth: 1.5, getFillColor: (f: any) => [239, 125, 22, f.properties.hours <= 1 ? 90 : f.properties.hours <= 3 ? 55 : 30],
      getLineColor: [200, 90, 10, 230], pickable: true,
      onHover: (x: any) => o.tip(x.object ? `<b>Rozprzestrzenianie ${x.object.properties.hours} h</b> (poglądowo)<br/>` +
        `${x.object.properties.exposure.ha} ha · ok. ${x.object.properties.exposure.population} os. · ${x.object.properties.exposure.buildings} bud.` : null, x),
    }),
    new PolygonLayer({
      id: "tac-hazmat", data: zones, getPolygon: (z: any) => z.geom.coordinates, stroked: true, filled: true, lineWidthUnits: "pixels",
      getLineWidth: 2, getFillColor: (z: any) => [...HZ_RGB[z.kind], z.kind === "hz_zone" ? 60 : 30] as any,
      getLineColor: (z: any) => [...HZ_RGB[z.kind], 255] as any, pickable: true,
      onHover: (x: any) => o.tip(x.object ? `<b>${x.object.label}</b>${t.hazmat?.un ? ` · UN ${t.hazmat.un}` : ""}<br/>` +
        `ok. ${x.object.analysis.population} os. · ${x.object.analysis.buildings} bud.` : null, x),
    }),
    new PolygonLayer({
      id: "tac-sectors", data: secs, getPolygon: (f: TacFeature) => f.geom.coordinates, stroked: true, filled: true, lineWidthUnits: "pixels",
      getLineWidth: 1.5, getFillColor: (f: TacFeature) => [...secRgb(f), f.props?.status === "przeszukany" ? 70 : 28] as any,
      getLineColor: (f: TacFeature) => [...secRgb(f), 230] as any, pickable: true, updateTriggers: { getFillColor: secs.map((f) => f.props?.status).join() },
      onHover: (x: any) => o.tip(x.object ? `<b>Sektor ${x.object.label}</b><br/>${x.object.props?.status ?? ""} · ${x.object.props?.pct ?? 0}%` +
        (x.object.props?.team ? `<br/>${x.object.props.team}` : "") : null, x),
    }),
    new TextLayer({
      id: "tac-sector-labels", data: secs, getPosition: (f: TacFeature) => center(f), getText: (f: TacFeature) => f.label || "", getSize: 11,
      getColor: (f: TacFeature) => [...secRgb(f), 255] as any, fontWeight: 700, outlineWidth: 3, outlineColor: [255, 255, 255, 230],
      fontSettings: { sdf: true }, characterSet: "auto", updateTriggers: { getColor: secs.map((f) => f.props?.status).join() },
    }),
    new PolygonLayer({
      id: "tac-polys", data: polys, getPolygon: (f: TacFeature) => f.geom.coordinates, stroked: true, filled: true, lineWidthUnits: "pixels",
      getLineWidth: 2.5, getFillColor: (f: TacFeature) => [...TAC_RGB[f.kind], f.kind === "strefa" ? 45 : 12] as any,
      getLineColor: (f: TacFeature) => [...TAC_RGB[f.kind], 255] as any, pickable: true,
      onHover: (x: any) => o.tip(x.object ? `<b>${x.object.kind_label}${x.object.label ? " „" + x.object.label + "”" : ""}</b>` + aiTip(x.object) +
        (x.object.analysis ? `<br/>ok. ${x.object.analysis.population} os. · ${x.object.analysis.buildings} bud.` : "") : null, x),
    }),
    new PathLayer({
      id: "tac-lines", data: lines, getPath: (f: TacFeature) => f.geom.coordinates, widthUnits: "pixels", getWidth: 4,
      getColor: (f: TacFeature) => [...TAC_RGB[f.kind], 235] as any, capRounded: true, jointRounded: true, pickable: true,
      onHover: (x: any) => o.tip(x.object ? `<b>${x.object.kind_label}${x.object.label ? " „" + x.object.label + "”" : ""}</b>` + aiTip(x.object) : null, x),
    }),
    new ScatterplotLayer({
      id: "tac-water", data: t.water, getPosition: (w: any) => [w.lon, w.lat], radiusUnits: "pixels", getRadius: 4, stroked: true,
      lineWidthUnits: "pixels", getLineWidth: 1, getFillColor: [0, 150, 199, 200], getLineColor: [255, 255, 255, 255], pickable: true,
      onHover: (x: any) => o.tip(x.object ? `<b>${x.object.kind}${x.object.name ? " " + x.object.name : ""}</b><br/>${x.object.m} m od zdarzenia` : null, x),
    }),
    new ScatterplotLayer({
      id: "tac-seveso", data: t.seveso, getPosition: (w: any) => [w.lon, w.lat], radiusUnits: "pixels", getRadius: 7, stroked: true,
      lineWidthUnits: "pixels", getLineWidth: 2, getFillColor: [124, 58, 237, 220], getLineColor: [255, 255, 255, 255], pickable: true,
      onHover: (x: any) => o.tip(x.object ? `<b>Seveso: ${x.object.name || ""}</b><br/>${x.object.label} · ${x.object.m} m` : null, x),
    }),
    new ScatterplotLayer({
      id: "tac-pts", data: pts, getPosition: (f: TacFeature) => f.geom.coordinates, radiusUnits: "pixels", getRadius: 9, stroked: true,
      lineWidthUnits: "pixels", getLineWidth: 2, getFillColor: (f: TacFeature) => [...TAC_RGB[f.kind], 235] as any,
      getLineColor: [255, 255, 255, 255], pickable: true,
      onHover: (x: any) => o.tip(x.object ? `<b>${x.object.kind_label}${x.object.label ? " „" + x.object.label + "”" : ""}</b>` + aiTip(x.object) : null, x),
    }),
    new TextLayer({
      id: "tac-labels-pt", data: pts.filter((f) => labelOf(f)), getPosition: (f: TacFeature) => center(f), getText: labelOf, getSize: 9,
      getColor: [255, 255, 255, 255], fontWeight: 700, fontSettings: { sdf: true }, characterSet: "auto",
    }),
    new TextLayer({
      id: "tac-labels", data: [...polys, ...lines].filter((f) => f.label), getPosition: (f: TacFeature) => center(f), getText: (f: TacFeature) => f.label || "",
      getSize: 12, getColor: (f: TacFeature) => [...TAC_RGB[f.kind], 255] as any, fontWeight: 700, outlineWidth: 3,
      outlineColor: [255, 255, 255, 230], fontSettings: { sdf: true }, characterSet: "auto",
    }),
    // AI — do potwierdzenia: przerywany kontur (wieloboki, linie) i pierścień (punkty) + etykieta „AI?”
    new PathLayer({
      id: "tac-ai-pending", data: aiP.filter((f) => f.geom.type !== "Point").flatMap((f) =>
        (f.geom.type === "Polygon" ? f.geom.coordinates : [f.geom.coordinates]).map((path: any) => ({ f, path }))),
      getPath: (x: any) => x.path, widthUnits: "pixels", getWidth: 3, getColor: AI_RGB, pickable: false,
      getDashArray: [7, 5], dashJustified: true, extensions: [new PathStyleExtension({ dash: true })],
    } as any),
    new ScatterplotLayer({
      id: "tac-ai-pending-pts", data: aiP.filter((f) => f.geom.type === "Point"), getPosition: (f: TacFeature) => f.geom.coordinates,
      radiusUnits: "pixels", getRadius: 15, stroked: true, filled: false, lineWidthUnits: "pixels", getLineWidth: 2.5, getLineColor: AI_RGB,
    }),
    new TextLayer({
      id: "tac-ai-pending-lbl", data: aiP, getPosition: (f: TacFeature) => center(f), getText: () => "AI — do potwierdzenia", getSize: 10,
      getPixelOffset: [0, -22], getColor: AI_RGB, fontWeight: 700, outlineWidth: 3, outlineColor: [255, 255, 255, 230],
      fontSettings: { sdf: true }, characterSet: "auto",
    }),
  ];
  const at = layers.findIndex((l) => l.id === "tac-lines");
  layers.splice(at, 0, ...terr.under);
  return [...layers, ...terr.over];
}

/** Wieloboki z Polygon / MultiPolygon (deck.gl PolygonLayer bierze pojedyncze). */
const polysOf = (g: AnyGeom | null | undefined): number[][][][] =>
  !g ? [] : g.type === "Polygon" ? [g.coordinates] : g.type === "MultiPolygon" ? g.coordinates : [];
const STAGE_RGB: Record<string, [number, number, number]> = { "w drodze": [31, 79, 191], zadysponowany: [124, 58, 237] };

/** Plan terenowy (AI): strefa ewakuacji, korytarze (grubość ~ liczba osób), trasy dojazdu sił (kolor = etap), zamknięcia,
 *  miejsca zbiórki, warianty SD / PPS z numerami, punkty terminów ewakuacji. Pod rysunkiem dowodzącego. */
export function buildTerrain(p: TerrainPlan | null, o: { tip: Tip }) {
  if (!p?.available) return { under: [], over: [] };
  const ev = p.evacuation;
  const routes = (p.approach?.routes || []).filter((r) => r.geometry);
  const corr = ev?.corridors?.features || [];
  const shelters = (ev?.groups || []).map((g) => ({ ...g.shelter, pop: g.pop, over: g.over_capacity, clr: g.clearance_min }));
  const cl = (p.closures || []).filter((c) => c.kind === "zamkniecie" || c.kind === "zgloszenie");
  const zal = (p.closures || []).filter((c) => c.kind === "zalew").flatMap((c) => polysOf(c.geometry).map((poly) => ({ poly, c })));
  const sites = [...(p.sites?.sd || []).map((x) => ({ ...x, k: "SD" })), ...(p.sites?.pps || []).map((x) => ({ ...x, k: "PPS" }))];
  const trig = p.triggers || [];
  const under: any[] = [
    new PolygonLayer({
      id: "tp-zone", data: polysOf(ev?.zone), getPolygon: (x: any) => x, stroked: true, filled: false, lineWidthUnits: "pixels",
      getLineWidth: 1.5, getLineColor: [22, 130, 60, 200], getDashArray: [6, 4],
    }),
    new PolygonLayer({
      id: "tp-flood", data: zal, getPolygon: (x: any) => x.poly, stroked: false, filled: true, getFillColor: [0, 110, 199, 70], pickable: true,
      onHover: (x: any) => o.tip(x.object ? `<b>${x.object.c.label}</b><br/>droga zamknięta w trasowaniu` : null, x),
    }),
    new PathLayer({
      id: "tp-corridors", data: corr, getPath: (f: any) => f.geometry.coordinates, widthUnits: "pixels",
      getWidth: (f: any) => Math.min(9, 2 + Math.log2(1 + f.properties.pop / 10)), getColor: [22, 130, 60, 150], capRounded: true,
      jointRounded: true, pickable: true,
      onHover: (x: any) => o.tip(x.object ? `<b>Korytarz ewakuacji</b> (AI, propozycja)<br/>ok. ${x.object.properties.pop} os. przejeżdża tym odcinkiem` : null, x),
    }),
    new PathLayer({
      id: "tp-routes", data: routes, getPath: (r: any) => r.geometry.coordinates, widthUnits: "pixels", getWidth: 3.5,
      getColor: (r: any) => [...(STAGE_RGB[r.stage] || [90, 98, 110]), 210] as any, capRounded: true, jointRounded: true, pickable: true,
      onHover: (x: any) => o.tip(x.object ? `<b>${x.object.unit_name}</b> · ${x.object.stage}<br/>ETA ok. ${Math.round(x.object.eta_min)} min · ` +
        `${x.object.length_km} km · ${x.object.profile_label}` + (x.object.detour_min ? `<br/>objazd +${Math.round(x.object.detour_min)} min` : "") +
        ((x.object.warnings || []).length ? `<br/>${x.object.warnings.map((w: any) => w.text).join("<br/>")}` : "") : null, x),
    }),
  ];
  const over: any[] = [
    new TextLayer({
      id: "tp-route-eta", data: routes, getPosition: (r: any) => r.geometry.coordinates[0], getText: (r: any) => `${Math.round(r.eta_min)} min`,
      getSize: 11, getColor: (r: any) => [...(STAGE_RGB[r.stage] || [90, 98, 110]), 255] as any, fontWeight: 700, outlineWidth: 3,
      outlineColor: [255, 255, 255, 235], getPixelOffset: [0, -12], fontSettings: { sdf: true }, characterSet: "auto",
    }),
    new ScatterplotLayer({
      id: "tp-closures", data: cl, getPosition: (c: any) => c.geometry.coordinates, radiusUnits: "pixels", getRadius: 8, stroked: true,
      lineWidthUnits: "pixels", getLineWidth: 2, getFillColor: (c: any) => (c.mode === "block" ? [200, 32, 47, 235] : [239, 125, 22, 200]),
      getLineColor: [255, 255, 255, 255], pickable: true,
      onHover: (x: any) => o.tip(x.object ? `<b>${x.object.label}</b><br/>${x.object.mode === "block" ? "zakaz przejazdu w trasowaniu" : "kara czasu (niepotwierdzone)"}` : null, x),
    }),
    new TextLayer({
      id: "tp-closures-x", data: cl, getPosition: (c: any) => c.geometry.coordinates, getText: () => "×", getSize: 14, getColor: [255, 255, 255, 255],
      fontWeight: 700, fontSettings: { sdf: true }, characterSet: "auto",
    }),
    new ScatterplotLayer({
      id: "tp-shelters", data: shelters, getPosition: (s: any) => [s.lon, s.lat], radiusUnits: "pixels", getRadius: 8, stroked: true,
      lineWidthUnits: "pixels", getLineWidth: 2, getFillColor: (s: any) => (s.over ? [239, 125, 22, 230] : [22, 130, 60, 230]),
      getLineColor: [255, 255, 255, 255], pickable: true,
      onHover: (x: any) => o.tip(x.object ? `<b>Miejsce zbiórki: ${x.object.name || x.object.label}</b> (AI, propozycja)<br/>` +
        `${x.object.pop} os. · pojemność ${x.object.capacity_known ? "" : "szac. "}${x.object.capacity}<br/>ewakuacja ok. ${x.object.clr[0]}–${x.object.clr[1]} min` : null, x),
    }),
    new ScatterplotLayer({
      id: "tp-sites", data: sites, getPosition: (s: any) => [s.lon, s.lat], radiusUnits: "pixels", getRadius: 11, stroked: true, filled: true,
      lineWidthUnits: "pixels", getLineWidth: 2, getFillColor: [255, 255, 255, 215],
      getLineColor: (s: any) => (s.k === "SD" ? [26, 30, 35, 255] : [31, 79, 191, 255]), pickable: true,
      onHover: (x: any) => o.tip(x.object ? `<b>${x.object.k} — wariant ${x.object.rank}</b> (AI, propozycja)<br/>${x.object.why.join("<br/>")}` : null, x),
    }),
    new TextLayer({
      id: "tp-sites-n", data: sites, getPosition: (s: any) => [s.lon, s.lat], getText: (s: any) => `${s.k === "SD" ? "S" : "P"}${s.rank}`, getSize: 10,
      getColor: (s: any) => (s.k === "SD" ? [26, 30, 35, 255] : [31, 79, 191, 255]), fontWeight: 700, fontSettings: { sdf: true }, characterSet: "auto",
    }),
    new TextLayer({
      id: "tp-trig", data: trig, getPosition: (x: any) => [x.lon, x.lat],
      getText: (x: any) => `ewakuacja do ${new Date(x.latest).toLocaleTimeString("pl-PL", { hour: "2-digit", minute: "2-digit" })}`, getSize: 11,
      getColor: [200, 32, 47, 255], fontWeight: 700, outlineWidth: 3, outlineColor: [255, 255, 255, 235], getPixelOffset: [0, 14],
      fontSettings: { sdf: true }, characterSet: "auto",
    }),
  ];
  return { under, over };
}

/** Podgląd rysowanego kształtu (wierzchołki + linia, obszar domknięty). */
export function buildDrawing(d: { type: string; pts: [number, number][] } | null) {
  if (!d || !d.pts.length) return [];
  const path = d.type === "Polygon" && d.pts.length > 2 ? [...d.pts, d.pts[0]] : d.pts;
  return [
    new PathLayer({ id: "draw-path", data: [{ path }], getPath: (x: any) => x.path, widthUnits: "pixels", getWidth: 2.5, getColor: [31, 79, 191, 255] }),
    new ScatterplotLayer({ id: "draw-pts", data: d.pts, getPosition: (p: any) => p, radiusUnits: "pixels", getRadius: 5, stroked: true,
      lineWidthUnits: "pixels", getLineWidth: 2, getFillColor: [255, 255, 255, 255], getLineColor: [31, 79, 191, 255] }),
  ];
}

/** Pokrycie rejonu (panel „Siły”): komórki komend z zajętymi zastępami — w zasięgu / luka / poza zasięgiem; przesunięcia. */
export function buildCoverage(cov: Coverage[] | null, moves: { from: [number, number]; to: [number, number]; label: string }[], o: { tip: Tip }) {
  if (!cov?.length) return [];
  const cells = cov.flatMap((c) => c.cells);
  const RGB: Record<string, [number, number, number, number]> = { ok: [22, 130, 60, 60], luka: [200, 32, 47, 120], poza: [120, 128, 138, 50] };
  return [
    new H3HexagonLayer({
      id: "coverage", data: cells, getHexagon: (c: any) => c.h3, filled: true, stroked: true, extruded: false,
      getFillColor: (c: any) => RGB[c.state], getLineColor: [255, 255, 255, 120], lineWidthMinPixels: 0.5, pickable: true,
      onHover: (x: any) => o.tip(x.object ? `<b>${x.object.state === "luka" ? "Luka pokrycia" : x.object.state === "ok" ? "W zasięgu" : "Poza zasięgiem"}</b><br/>` +
        `dojazd teraz: ${x.object.now ?? "—"} min · przed akcją: ${x.object.base ?? "—"} min<br/>ludność ok. ${x.object.pop}` : null, x),
    }),
    new PathLayer({
      id: "moves", data: moves, getPath: (m: any) => [m.from, m.to], widthUnits: "pixels", getWidth: 3, getColor: [124, 58, 237, 220],
      pickable: true, onHover: (x: any) => o.tip(x.object ? x.object.label : null, x),
    }),
  ];
}
