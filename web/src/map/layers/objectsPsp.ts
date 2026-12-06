/** Obiekty ważne dla PSP — cała Polska (backend: objects_merge → psp_object; demo: objects/pl/…).
 *  Widok kraju (przybliżenie < 8): heksagony H3 r5 z liczbą obiektów wybranych kategorii.
 *  Od przybliżenia 8: punkty, dociągane per województwo w kadrze × kategoria (pamięć podręczna w karcie przeglądarki).
 *  Kolor = kategoria PSP; obwódka biała = potwierdzony w ≥ 2 niezależnych źródłach. */
import { useEffect, useMemo, useRef, useState } from "react";
import { PolygonLayer, ScatterplotLayer, TextLayer } from "@deck.gl/layers";
import { H3HexagonLayer } from "@deck.gl/geo-layers";
import { CollisionFilterExtension } from "@deck.gl/extensions";
import type maplibregl from "maplibre-gl";
import { get, hexToRgb } from "../../api";
import { getTheme } from "../../theme";
import type { Tip, Pick } from "../types";

export const OBJ_CATS: { id: string; label: string; color: string }[] = [
  { id: "ludzie", label: "Ludzie — ewakuacja i ratowanie", color: "#d64545" },
  { id: "materialy", label: "Materiały niebezpieczne", color: "#8e44ad" },
  { id: "pozar", label: "Pożar i wybuch", color: "#e67e22" },
  { id: "dziedzictwo", label: "Zabytki", color: "#a0782c" },
  { id: "krytyczna", label: "Infrastruktura krytyczna", color: "#2c7fb8" },
  { id: "dostep", label: "Woda i dostęp", color: "#16a085" },
];
export const OBJ_MIN_ZOOM = 8;
export const SHAPE_SMALL_ZOOM = 12.5;   // obrysy budynków (tier „small”) dociągane od tego przybliżenia
export const SRC_NAMES: [number, string][] = [[1, "OSM"], [2, "BDOT10k"], [4, "NID"], [8, "RSPO/SIO"], [16, "GIOŚ"]];
const catColor = Object.fromEntries(OBJ_CATS.map((c) => [c.id, c.color]));

export const objCats = (on: Set<string>) => OBJ_CATS.map((c) => c.id).filter((c) => on.has(`obj:${c}`));

/** Obrys obiektu: z = przybliżenie, od którego obrys ma ≥ 6 px średnicy; src: b = budynek BDOT10k, o = teren OSM,
 *  a = teren przybliżony (zakład Seveso w terenie przemysłowym OSM). */
export type ObjShape = { z: number; src: "b" | "o" | "a"; areaM2: number; polys: [number, number][][] };
export const SHAPE_SRC: Record<string, string> = { b: "obrys budynku (BDOT10k)", o: "obrys z OSM (budynek lub teren)", a: "obrys terenu zakładu (OSM) — przybliżony" };

export type ObjRow = {
  key: string; cat: string; kind: string; kindLabel: string; lat: number; lon: number; name: string | null; crit: number | null;
  srcBits: number; sources: string[]; confirmed: boolean; ids: string | null; date: string | null; katWys: string | null;
  floors: number | null; areaM2: number | null; pupils: number | null; wood: boolean; dating: string | null; isok: number;
  tPsp: number | null; hydrantM: number | null; hydrants200: number | null; waterM: number | null; func: string | null; pow: string | null;
  shape?: ObjShape;
};

function decodeRing(a: number[]): [number, number][] {
  const out: [number, number][] = [];
  let x = 0, y = 0;
  for (let i = 0; i + 1 < a.length; i += 2) { x += a[i]; y += a[i + 1]; out.push([x / 1e5, y / 1e5]); }
  if (out.length) out.push(out[0]);
  return out;
}

function attachShapes(rows: ObjRow[], d: any) {
  for (const [i, z, src, area, rings] of d?.rows || []) {
    const r = rows[i];
    if (r) r.shape = { z, src, areaM2: area, polys: rings.map(decodeRing) };
  }
}

const bitsCount = (b: number) => SRC_NAMES.filter(([m]) => b & m).length;

function toRows(d: any, meta: any, woj: string, cat: string): ObjRow[] {
  const names: Record<string, string> = {};
  for (const c of meta?.kategorie || []) for (const r of c.rodzaje) names[r.kind] = r.nazwa || r.kind;
  return (d?.rows || []).map((r: any[], i: number) => {
    const kind = meta?.rodzaje?.[r[0]] ?? "?";
    return {
      key: `${woj}:${cat}:${i}`, cat, kind, kindLabel: names[kind] || kind, lat: r[1], lon: r[2], name: r[3], crit: r[4],
      srcBits: r[5], sources: SRC_NAMES.filter(([m]) => r[5] & m).map(([, n]) => n), confirmed: bitsCount(r[5]) >= 2,
      ids: r[6], date: r[7], katWys: r[8], floors: r[9], areaM2: r[10], pupils: r[11], wood: !!r[12], dating: r[13], isok: r[14] || 0,
      tPsp: r[15], hydrantM: r[16], hydrants200: r[17], waterM: r[18], func: r[19], pow: r[20],
    } as ObjRow;
  });
}

type View = { w: number; s: number; e: number; n: number };

/** Dane warstwy: meta (zawsze, gdy warstwa włączona), gęstość (widok kraju), punkty województw w kadrze. */
export function useObjectsPsp(on: Set<string>, zoom: number, getMap: () => maplibregl.Map | null) {
  const cats = objCats(on);
  const active = cats.length > 0;
  const [meta, setMeta] = useState<any>(null);
  const [density, setDensity] = useState<any>(null);
  const [view, setView] = useState<View | null>(null);
  const [tick, setTick] = useState(0);
  const store = useRef(new Map<string, ObjRow[] | "loading" | "error">());
  const dense = zoom >= OBJ_MIN_ZOOM;

  useEffect(() => {
    if (!active || meta) return;
    get("/api/objects/pl/meta").then(setMeta).catch(() => setMeta({ error: true }));
  }, [active, meta]);
  useEffect(() => {
    if (!active || dense || density) return;
    get("/api/objects/pl/density").then(setDensity).catch(() => setDensity({ cells: [], error: true }));
  }, [active, dense, density]);
  useEffect(() => {      // kadr mapy: aktualizowany po zakończeniu ruchu
    if (!active) return;
    let m: maplibregl.Map | null = null, alive = true;
    const upd = () => { const b = m?.getBounds(); if (b) setView({ w: b.getWest(), s: b.getSouth(), e: b.getEast(), n: b.getNorth() }); };
    const attach = () => { m = getMap(); if (!m) { if (alive) setTimeout(attach, 300); return; } m.on("moveend", upd); upd(); };
    attach();
    return () => { alive = false; m?.off("moveend", upd); };
  }, [active, getMap]);

  const wojs: string[] = useMemo(() => {
    if (!dense || !view || !meta?.woj) return [];
    return meta.woj.filter((w: any) => !(w.bbox[0] > view.e || w.bbox[2] < view.w || w.bbox[1] > view.n || w.bbox[3] < view.s)).map((w: any) => w.woj);
  }, [dense, view, meta]);

  const small = zoom >= SHAPE_SMALL_ZOOM;
  const shapeState = useRef(new Map<string, "loading" | "done">());
  useEffect(() => {
    if (!meta || meta.error) return;
    const loadShapes = (w: string, c: string, tier: "big" | "small") => {
      const sk = `${w}:${c}:${tier}`, v = store.current.get(`${w}:${c}`);
      if (shapeState.current.has(sk) || !Array.isArray(v)) return;
      shapeState.current.set(sk, "loading");
      get(`/api/objects/pl/shapes/${w}?cat=${c}&tier=${tier}`)
        .then((d) => { attachShapes(v, d); shapeState.current.set(sk, "done"); setTick((t) => t + 1); })
        .catch(() => shapeState.current.set(sk, "done"));     // brak obrysów = zostają punkty
    };
    for (const w of wojs) for (const c of cats) {
      const k = `${w}:${c}`;
      if (store.current.has(k)) {
        loadShapes(w, c, "big");
        if (small) loadShapes(w, c, "small");
        continue;
      }
      store.current.set(k, "loading");
      get(`/api/objects/pl/woj/${w}?cat=${c}`)
        .then((d) => {
          store.current.set(k, toRows(d, meta, w, c)); setTick((t) => t + 1);
          loadShapes(w, c, "big");
          if (small) loadShapes(w, c, "small");
        })
        .catch(() => { store.current.set(k, "error"); setTick((t) => t + 1); });
    }
  }, [wojs.join(","), cats.join(","), meta, small]);   // eslint-disable-line react-hooks/exhaustive-deps

  const loading = wojs.some((w) => cats.some((c) => store.current.get(`${w}:${c}`) === "loading"));
  const rows: ObjRow[] = [];
  if (dense) for (const w of wojs) for (const c of cats) { const v = store.current.get(`${w}:${c}`); if (Array.isArray(v)) rows.push(...v); }
  return { cats, meta, density, rows, view, loading, dense, wojs, ver: tick };
}

export function filterRows(rows: ObjRow[], on: Set<string>): ObjRow[] {
  const onlyConf = on.has("objf:potw"), onlyCrit = on.has("objf:kryt3");
  if (!onlyConf && !onlyCrit) return rows;
  return rows.filter((r) => (!onlyConf || r.confirmed) && (!onlyCrit || (r.crit ?? 0) >= 3));
}

export const inView = (r: ObjRow, v: View | null) => !v || (r.lon >= v.w && r.lon <= v.e && r.lat >= v.s && r.lat <= v.n);

const fmtArea = (m2: number) => (m2 >= 1e6 ? `${(m2 / 1e6).toFixed(1).replace(".", ",")} km²` : m2 >= 1e4 ? `${(m2 / 1e4).toFixed(1).replace(".", ",")} ha` : `${Math.round(m2)} m²`);
const esc = (s: string) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]!));

export function buildObjectsPsp(o: { data: ReturnType<typeof useObjectsPsp>; on: Set<string>; zoom: number; selKey?: string; tip: Tip; pick: Pick }) {
  const { data, zoom } = o;
  if (!data.cats.length) return [];
  if (!data.dense) {
    const cells = (data.density?.cells || []).map((c: any) => ({ h: c.h, n: data.cats.reduce((s, k) => s + (c.c[k] || 0), 0), c: c.c }))
      .filter((c: any) => c.n > 0);
    if (!cells.length) return [];
    const max = Math.max(...cells.map((c: any) => c.n));
    const rgb = hexToRgb(data.cats.length === 1 ? catColor[data.cats[0]] : "#e0662c", 255);
    return [new H3HexagonLayer({
      id: "obj-density", data: cells, getHexagon: (c: any) => c.h, extruded: false, pickable: true, stroked: true,
      getFillColor: (c: any) => [rgb[0], rgb[1], rgb[2], Math.round(40 + 170 * Math.sqrt(c.n / max))],
      getLineColor: [255, 255, 255, 60], lineWidthUnits: "pixels", getLineWidth: 0.5,
      updateTriggers: { getFillColor: [data.cats.join(","), max] },
      onHover: (i: any) => o.tip(i.object ? `<b>${i.object.n} obiektów PSP</b> w heksagonie (~250 km²)<br/>` +
        data.cats.filter((k) => i.object.c[k]).map((k) => `${OBJ_CATS.find((x) => x.id === k)!.label}: ${i.object.c[k]}`).join("<br/>") +
        `<br/><i>przybliż (≥ ${OBJ_MIN_ZOOM}), żeby zobaczyć obiekty</i>` : null, i),
    } as any)];
  }
  const all = filterRows(data.rows, o.on);
  const sk = o.selKey;
  const zr = zoom >= 13 ? 1.6 : zoom >= 11 ? 1.25 : 1;
  // obrys zamiast punktu, gdy na tym przybliżeniu jest czytelny (≥ 6 px średnicy) — jak „Duże obiekty (obrysy)”
  const zq = Math.floor(zoom * 2) / 2 + 0.25;   // krok 0,5 (jak przebudowa warstwy w MapWorkspace)
  const polys: { r: ObjRow; p: [number, number][] }[] = [];
  const rows: ObjRow[] = [];
  // obrysy tylko w kadrze z zapasem (pół szerokości na stronę) — województwo z bliska to dziesiątki tysięcy budynków
  const v = data.view, mx = v ? (v.e - v.w) / 2 : 0, my = v ? (v.n - v.s) / 2 : 0;
  const near = (r: ObjRow) => !v || (r.lon >= v.w - mx && r.lon <= v.e + mx && r.lat >= v.s - my && r.lat <= v.n + my);
  for (const r of all) {
    if (r.shape && zq >= r.shape.z) { if (near(r)) for (const p of r.shape.polys) polys.push({ r, p }); }
    else rows.push(r);
  }
  polys.sort((a, b) => (b.r.shape?.areaM2 ?? 0) - (a.r.shape?.areaM2 ?? 0));   // małe obrysy na wierzchu
  const tipHtml = (r: ObjRow) => `<b>${esc(r.name || r.kindLabel)}</b><br/>${esc(r.kindLabel)}` + (r.katWys ? ` · ${r.katWys}` : "") +
    (r.floors ? ` · ${r.floors} kond.` : "") + (r.pupils ? ` · ${r.pupils} uczniów` : "") + (r.wood ? " · drewniany" : "") +
    `<br/>źródła: ${r.sources.join(" + ")}${r.confirmed ? " (potwierdzony)" : ""}` +
    (r.hydrantM != null ? `<br/>hydrant ${r.hydrantM} m` : "") +
    (r.shape ? `<br/><span class="muted">${SHAPE_SRC[r.shape.src]} · ${fmtArea(r.shape.areaM2)}</span>` : "");
  const out: any[] = [];
  if (polys.length) out.push(new PolygonLayer({
    id: "obj-shapes", data: polys, getPolygon: (d: any) => d.p, pickable: true, stroked: true, filled: true,
    lineWidthUnits: "pixels",
    // obszar > 10 ha (zespół zabytkowy, kampus, teren zakładu) — lekkie wypełnienie, żeby nie zalewał budynków w środku
    getFillColor: (d: any) => hexToRgb(catColor[d.r.cat], sk === d.r.key ? 110 : (d.r.shape?.areaM2 ?? 0) > 1e5 ? 22 : 60),
    getLineColor: (d: any) => (sk === d.r.key ? [255, 255, 255, 255] : hexToRgb(catColor[d.r.cat], 230)),
    getLineWidth: (d: any) => (sk === d.r.key ? 2.5 : d.r.confirmed ? 1.6 : 1.1),
    updateTriggers: { getFillColor: [sk], getLineColor: [sk], getLineWidth: [sk] },
    onClick: (i: any) => i.object && o.pick({ type: "psp", id: i.object.r.key, lat: i.object.r.lat, lon: i.object.r.lon, props: i.object.r }),
    onHover: (i: any) => o.tip(i.object ? tipHtml(i.object.r) : null, i),
  } as any));
  out.push(new ScatterplotLayer({
    id: "obj-pts", data: rows, getPosition: (r: ObjRow) => [r.lon, r.lat], radiusUnits: "pixels", pickable: true,
    getRadius: (r: ObjRow) => ((r.crit ?? 1) >= 3 ? 5 : (r.crit ?? 1) === 2 ? 3.8 : 2.8) * zr,
    stroked: true, lineWidthUnits: "pixels",
    getLineWidth: (r: ObjRow) => (sk === r.key ? 3 : r.confirmed ? 1.8 : 0.8),
    getFillColor: (r: ObjRow) => hexToRgb(catColor[r.cat], r.confirmed ? 245 : 190),
    getLineColor: (r: ObjRow) => (sk === r.key ? [76, 141, 255, 255] : r.confirmed ? [255, 255, 255, 255] : [17, 19, 23, 200]),
    updateTriggers: { getLineColor: [sk], getLineWidth: [sk], getRadius: [zr] },
    onClick: (i: any) => i.object && o.pick({ type: "psp", id: i.object.key, lat: i.object.lat, lon: i.object.lon, props: i.object }),
    onHover: (i: any) => o.tip(i.object ? tipHtml(i.object) : null, i),
  }));
  if (zoom >= 13) {
    const named = all.filter((r) => r.name);
    const dark = getTheme() === "dark";
    if (named.length) out.push(new TextLayer({
      id: "obj-lbl", data: named, getText: (r: ObjRow) => r.name!, getPosition: (r: ObjRow) => [r.lon, r.lat], getPixelOffset: [0, -12],
      getSize: 11, getColor: dark ? [235, 238, 243, 235] : [38, 42, 50, 235], outlineWidth: 4,
      outlineColor: dark ? [17, 19, 23, 220] : [255, 255, 255, 235], fontSettings: { sdf: true, fontSize: 64, buffer: 6 }, fontWeight: 600,
      fontFamily: "Inter, system-ui, sans-serif", characterSet: "auto", billboard: true, sizeUnits: "pixels",
      extensions: [new CollisionFilterExtension()], getCollisionPriority: (r: ObjRow) => r.crit ?? 0, collisionGroup: "labels",
    } as any));
  }
  return out;
}
