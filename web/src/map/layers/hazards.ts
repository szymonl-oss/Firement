/** Warstwy Delty: siatka zagrożeń (dzień horyzontu lub godzina nowcastu), ostrzeżenia IMGW, wodowskazy, strefy ISOK,
 *  rekomendacje i zaznaczone komórki. Przeniesione z dawnej mapy widoku Zagrożenia. */
import { useEffect, useMemo, useState } from "react";
import { GeoJsonLayer, ScatterplotLayer, TextLayer } from "@deck.gl/layers";
import { H3HexagonLayer } from "@deck.gl/geo-layers";
import { latLngToCell } from "h3-js";
import { get, fmt, hexToRgb, LEVEL_ALPHA, PROB_COLORS, probBin } from "../../api";

import { LEVEL_NAMES, levelColor, q } from "../../Delta";
import { HZ_SHORT, shortUnit } from "../../ui";
import { getTheme, INK } from "../../theme";
import type { Time } from "../../context";
import type { Tip, Pick } from "../types";

export type HazardData = { cells: any[]; warn: any; hydro: any[]; zones: any[]; summary: any;
  archive: { id: string; issued_at: string } | null | undefined };   // dzień historyczny: wydanie z archiwum (null = brak)

/** Dane zależne od trybu i momentu na osi czasu; pobierane tylko dla włączonych warstw. */
export function useHazardData(on: Set<string>, time: Time, scenario: string, ready: boolean, need: { summary: boolean; warn: boolean }): HazardData {
  const [cells, setCells] = useState<any[]>([]);
  const [warn, setWarn] = useState<any>(null);
  const [hydro, setHydro] = useState<any[]>([]);
  const [zones, setZones] = useState<any[]>([]);
  const [summary, setSummary] = useState<any>(null);
  const [archive, setArchive] = useState<HazardData["archive"]>(undefined);
  const hz = on.has("hz") || on.has("prob");
  useEffect(() => {
    if (!ready || !hz) return;
    let live = true;
    if (!time.delta) {
      setArchive(undefined);
      // dzień historyczny: siatka z archiwum wydań (ostatnie wydanie z tego dnia), tylko stan rzeczywisty
      if (time.kind !== "hist" || scenario) { setCells([]); setArchive(null); return; }
      get(`/api/delta/archive/hazards?date=${time.t}`)
        .then((d) => { if (live) { setCells(d.cells || []); setArchive(d.issue || null); } })
        .catch(() => { if (live) { setCells([]); setArchive(null); } });
      return () => { live = false; };
    }
    const url = time.kind === "h" ? `/api/delta/nowcast?h=${time.h}` : q("/api/delta/hazards", { k: time.k, scenario });
    get(url).then((d) => live && setCells(d)).catch(() => live && setCells([]));
    return () => { live = false; };
  }, [hz, ready, time.kind, time.h, time.k, time.t, time.delta, scenario]);
  const wantWarn = on.has("warn") || need.warn;
  useEffect(() => {
    if (!ready || !wantWarn) return;
    let live = true;
    get(q("/api/delta/warnings", { scenario })).then((d) => live && setWarn(d)).catch(() => live && setWarn(null));
    return () => { live = false; };
  }, [wantWarn, ready, scenario]);
  const wantHydro = on.has("hydro");
  useEffect(() => {
    if (!ready || !wantHydro) return;
    let live = true;
    get(q("/api/delta/hydro", { scenario })).then((d) => live && setHydro(d)).catch(() => live && setHydro([]));
    return () => { live = false; };
  }, [wantHydro, ready, scenario]);
  useEffect(() => {
    if (!on.has("isok") || zones.length) return;
    get("/api/delta/floodzones").then(setZones).catch(() => setZones([]));
  }, [on.has("isok")]);
  useEffect(() => {
    if (!ready || !need.summary) return;
    let live = true;
    get(q("/api/delta/summary", { scenario })).then((d) => live && setSummary(d)).catch(() => live && setSummary(null));
    return () => { live = false; };
  }, [need.summary, ready, scenario]);
  return { cells, warn, hydro, zones, summary, archive };
}

export function buildHazards(d: HazardData, o: { on: Set<string>; hazard: string; dim: boolean; zoom: number; recs: any[]; selRec: any;
  tip: Tip; pick: Pick; minLevel?: number }) {
  const { on, hazard, tip, pick } = o;
  const L: any[] = [];
  if (on.has("hz")) {
    const data = d.cells.map((c: any) => ({ ...c, l: hazard === "all" ? c.mx : (c.lv[hazard] ?? 0) })).filter((c: any) => c.l >= (o.minLevel ?? 2));   // niskie nigdy; umiarkowane na życzenie — mapa pokazuje to, co wymaga decyzji
    if (data.length) L.push(new H3HexagonLayer({
      id: "hz", data, getHexagon: (c: any) => c.h3, extruded: false, stroked: false, pickable: true,
      getFillColor: (c: any) => levelColor(c.l, Math.round(LEVEL_ALPHA[c.l] * (o.dim ? 0.5 : 1))), updateTriggers: { getFillColor: [hazard, o.dim] },
      onClick: (i: any) => i.object && pick({ type: "cell", id: i.object.h3 }),
      onHover: (i: any) => tip(i.object ? `<b>Zagrożenie: ${LEVEL_NAMES[i.object.l]}</b><br/>` +
        Object.entries(i.object.lv).sort((a: any, b: any) => b[1] - a[1]).map(([h, l]: any) => `${HZ_SHORT[h]}: ${LEVEL_NAMES[l]}`).join("<br/>") +
        `<br/><span class="muted">kliknij: powody i najbliższe siły</span>` : null, i),
    }));
  }
  if (on.has("prob")) {
    // P(≥ umiarkowane): jedna barwa (niebieski), im wyższe prawdopodobieństwo, tym jaśniej (na ciemnym tle — mocniej)
    const data = d.cells.filter((c: any) => c.p != null && c.p >= 0.1);
    if (data.length) L.push(new H3HexagonLayer({
      id: "prob", data, getHexagon: (c: any) => c.h3, extruded: false, stroked: false, pickable: true,
      getFillColor: (c: any) => hexToRgb(PROB_COLORS[probBin(c.p)], 190),
      onClick: (i: any) => i.object && pick({ type: "cell", id: i.object.h3 }),
      onHover: (i: any) => tip(i.object ? `<b>Szansa zagrożenia ≥ umiarkowane: ${Math.round(i.object.p * 100)}%</b><br/>`
        + `<span class="muted">prognoza zespołowa ECMWF (51 członków) lub model skutków</span>` : null, i),
    }));
  }
  if (o.selRec?.cells?.length) {
    L.push(new H3HexagonLayer({ id: "selcells", data: o.selRec.cells.map((h: string) => ({ h3: h })), getHexagon: (c: any) => c.h3,
      filled: false, stroked: true, extruded: false, getLineColor: [...INK[getTheme()], 230], lineWidthMinPixels: 1.5 }));
  }
  // ostrzeżenia: `properties.level` to już poziom Delty (API: engine.warning_level, stopień 1 → umiarkowane), ten sam próg co
  // siatka; susza (poziom 1) nigdy. Bez obrysów w skali kraju — sąsiednie powiaty zlewają się w jedną plamę zamiast siatki granic.
  const warnF = (d.warn?.areas?.features || []).filter((f: any) => f.properties.level >= Math.max(2, o.minLevel ?? 2));
  if (on.has("warn") && warnF.length) {
    L.push(new GeoJsonLayer({
      id: "warn", data: { type: "FeatureCollection", features: warnF } as any, filled: true, stroked: o.zoom >= 7, pickable: true,
      getFillColor: (f: any) => levelColor(f.properties.level, 30), getLineColor: (f: any) => levelColor(f.properties.level, 140),
      lineWidthMinPixels: 1,
      onHover: (i: any) => tip(i.object ? `<b>${i.object.properties.name}</b><br/>${i.object.properties.events.join("<br/>")}` : null, i),
      // klik w obszar ostrzeżenia (pod nim brak heksa ≥ niskie) → komórka siatki pod kursorem
      onClick: (i: any) => i.coordinate && pick({ type: "cell", id: latLngToCell(i.coordinate[1], i.coordinate[0], 6) }),
    }));
  }
  if (on.has("isok") && d.zones.length) {
    L.push(new H3HexagonLayer({
      id: "isok-hex", data: d.zones, getHexagon: (z: any) => z[0], extruded: false, filled: true, stroked: true, pickable: true,
      getFillColor: (z: any) => [51, 140, 237, Math.min(150, 25 + z[1] * 12)], getLineColor: [51, 140, 237, 200], lineWidthMinPixels: 1,
      visible: o.zoom < 12,
      onHover: (i: any) => tip(i.object ? `<b>Strefa zalewowa ISOK</b><br/>Q 1%: ${fmt(i.object[1])} km² w komórce<br/>budynki w strefie: Q 10% ~${fmt(i.object[2])} · Q 1% ~${fmt(i.object[3])} · Q 0,2% ~${fmt(i.object[4])}` : null, i),
      onClick: (i: any) => i.object && pick({ type: "cell", id: i.object[0] }),
    }));
  }
  if (on.has("hydro") && d.hydro.length) {
    // stany w normie dopiero po przybliżeniu — w skali kraju widać tylko wodowskazy ponad ostrzegawczym
    const hydro = o.zoom >= 8 ? d.hydro : d.hydro.filter((s: any) => s.status >= 2);
    L.push(new ScatterplotLayer({
      id: "hydro", data: hydro, getPosition: (s: any) => [s.lon, s.lat], radiusUnits: "pixels",
      getRadius: (s: any) => (s.status >= 2 ? 4 + s.status * 1.5 : 2.5), stroked: true, lineWidthMinPixels: 1,
      getFillColor: (s: any) => (s.status >= 2 ? levelColor(s.status) : [110, 120, 135, 140]),
      getLineColor: (s: any) => (s.status >= 2 ? [245, 246, 248, 235] : [17, 19, 23, 255]), getLineWidth: (s: any) => (s.status >= 2 ? 1.5 : 1), lineWidthUnits: "pixels", pickable: true,
      onHover: (i: any) => tip(i.object ? `<b>Wodowskaz ${i.object.name}</b> (${i.object.river ?? "—"})<br/>stan ${fmt(i.object.level_cm)} cm · ostrz. ${fmt(i.object.warn_cm)} · alarm. ${fmt(i.object.alarm_cm)}` +
        (i.object.why ? `<br/>${i.object.why}` : "") : null, i),
      onClick: (i: any) => i.object && pick({ type: "cell", id: latLngToCell(i.object.lat, i.object.lon, 6) }),
    }));
  }
  return L;
}

export type RecGroup = { lat: number; lon: number; top: any; recs: any[]; level: number };

/** Zachłanne grupowanie znaczników zadań bliższych niż `px` pikseli przy danym przybliżeniu (Web Mercator, kafel 512 px).
 *  Kolejność wejścia = priorytet, więc grupę reprezentuje zadanie o najwyższym priorytecie. */
export function clusterRecs(recs: any[], zoom: number, px = 26): RecGroup[] {
  const deg = (px * 360) / (512 * 2 ** zoom);
  const out: RecGroup[] = [];
  for (const r of recs) {
    const k = Math.cos((r.lat * Math.PI) / 180);
    const g = out.find((g) => Math.hypot((g.lon - r.lon) * k, (g.lat - r.lat) * 1.35) < deg);   // 1,35 ≈ rozciągnięcie Merkatora w PL
    if (g) { g.recs.push(r); g.level = Math.max(g.level, r.level); }
    else out.push({ lat: r.lat, lon: r.lon, top: r, recs: [r], level: r.level });
  }
  return out;
}

/** Rekomendacje na wierzch (nad siłami): tylko od progu poziomu (zaznaczona zawsze), bliskie znaczniki zgrupowane. */
export function buildRecs(o: { on: Set<string>; recs: any[]; selRec: any; tip: Tip; pick: Pick; minLevel?: number; zoom?: number;
  zoomTo?: (lat: number, lon: number, zoom: number) => void; listAll?: () => void }) {
  if (!o.on.has("recs") || !o.recs.length) return [];
  const sid = o.selRec?.id;
  const vis = o.recs.filter((r: any) => r.level >= (o.minLevel ?? 2) || r.id === sid).slice(0, 60);
  const zoom = o.zoom ?? 6;
  const groups = clusterRecs(vis, zoom);
  if (typeof window !== "undefined" && /[?&]debug=1/.test(location.hash)) (window as any).__recGroups = groups.map((g) => ({ lat: g.lat, lon: g.lon, n: g.recs.length, level: g.level }));
  const isSel = (g: RecGroup) => g.recs.some((r) => r.id === sid);
  const multi = groups.filter((g) => g.recs.length > 1);
  return [
    new ScatterplotLayer({
      id: "recs", data: groups, getPosition: (g: RecGroup) => [g.lon, g.lat], radiusUnits: "pixels", getRadius: (g: RecGroup) => (g.recs.length > 1 ? 11 : 9),
      stroked: true, lineWidthMinPixels: 2, filled: true, pickable: true,
      getFillColor: (g: RecGroup) => (isSel(g) ? [255, 255, 255, 255] : [17, 19, 23, 230]), getLineColor: (g: RecGroup) => levelColor(g.level),
      updateTriggers: { getFillColor: [sid] },
      onClick: (i: any) => {
        const g: RecGroup | undefined = i.object; if (!g) return;
        if (g.recs.length === 1) o.pick({ type: "rec", id: g.top.id });
        else if (zoom < 10 && o.zoomTo) o.zoomTo(g.lat, g.lon, Math.min(12, zoom + 2));
        else { o.pick({ type: "rec", id: g.top.id }); o.listAll?.(); }
      },
      onHover: (i: any) => {
        const g: RecGroup | undefined = i.object;
        o.tip(!g ? null : g.recs.length === 1 ? `<b>#${g.top.rank} ${g.top.title}</b><br/>${shortUnit(g.top.area_name)}`
          : `<b>${g.recs.length} zadania w tym miejscu</b><br/>` + g.recs.slice(0, 4).map((r) => `#${r.rank} ${r.title}`).join("<br/>")
            + (g.recs.length > 4 ? `<br/>… i ${g.recs.length - 4} więcej` : "") + `<br/><span class="muted">kliknij: przybliż</span>`, i);
      },
    }),
    new TextLayer({
      id: "recs-t", data: groups, getPosition: (g: RecGroup) => [g.lon, g.lat], getText: (g: RecGroup) => String(g.top.rank), getSize: 11,
      getColor: (g: RecGroup) => (isSel(g) ? [17, 19, 23, 255] : [239, 239, 239, 255]), fontWeight: 700,
      updateTriggers: { getColor: [sid] }, getTextAnchor: "middle", getAlignmentBaseline: "center",
    }),
    new TextLayer({   // „+2”: ile zadań jeszcze w grupie
      id: "recs-more", data: multi, getPosition: (g: RecGroup) => [g.lon, g.lat], getText: (g: RecGroup) => `+${g.recs.length - 1}`, getSize: 10,
      getPixelOffset: [14, -11], getColor: [17, 19, 23, 255], background: true, getBackgroundColor: [255, 255, 255, 235],
      backgroundPadding: [3, 1], fontWeight: 700, getTextAnchor: "start", getAlignmentBaseline: "center",
    }),
  ];
}

export function useMemoHazards(d: HazardData, o: Parameters<typeof buildHazards>[1]) {
  return useMemo(() => buildHazards(d, o), [d.cells, d.warn, d.hydro, d.zones, o.on, o.hazard, o.dim, o.zoom >= 12, o.zoom >= 8, o.selRec, o.minLevel]);
}
