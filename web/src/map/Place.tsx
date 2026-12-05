import React, { useEffect, useMemo, useState } from "react";
import type maplibregl from "maplibre-gl";
import { GeoJsonLayer, PathLayer, ScatterplotLayer } from "@deck.gl/layers";
import { BASES, setBase, useBasemap } from "./basemap";
import { dms, elevationAt, inPoland, lineLength, profile, ringArea, toPuwg92 } from "./terrain";
import { fmt } from "../api";
import { Close } from "../icons";
import { routeEnds } from "./RouteCard";

/** „Co tu jest?” (prawy klik / przytrzymanie na mapie): współrzędne WGS84 i PUWG 1992, wysokość i nachylenie z NMT,
 *  działka z ULDK (GUGiK, bez danych właściciela), najbliższy adres z OSM w widoku. Oraz pomiar: długość z profilem
 *  wysokości albo powierzchnia. Wszystko liczone w przeglądarce z usług publicznych — działa też w demo. */

export type Overlay = { type: "place" | "measure" | "route"; point?: [number, number]; point2?: [number, number]; geom?: any;
  paths?: { path: [number, number][]; main: boolean }[] } | null;

const ULDK = "https://uldk.gugik.gov.pl/?request=GetParcelByXY&result=teryt,voivodeship,county,commune,region,parcel,geom_wkt&srid=4326&xy=";

type Parcel = { teryt: string; woj: string; powiat: string; gmina: string; obreb: string; nr: string; geom: any | null };

/** WKT POLYGON / MULTIPOLYGON (bez dziur poza pierwszym pierścieniem — wystarczy do obrysu) → GeoJSON. */
export function wktToGeo(wkt: string): any | null {
  const body = wkt.replace(/^SRID=\d+;/, "").trim();
  const rings = (s: string) => s.split(/\)\s*,\s*\(/).map((r) => r.replace(/[()]/g, "").split(",").map((p) => p.trim().split(/\s+/).map(Number) as [number, number]));
  if (body.startsWith("POLYGON")) return { type: "Polygon", coordinates: rings(body.slice(7).trim().replace(/^\(|\)$/g, "")) };
  if (body.startsWith("MULTIPOLYGON")) {
    const inner = body.slice(12).trim().replace(/^\(|\)$/g, "");
    return { type: "MultiPolygon", coordinates: inner.split(/\)\)\s*,\s*\(\(/).map((p) => rings(p.replace(/^\(+|\)+$/g, ""))) };
  }
  return null;
}

async function parcelAt(lon: number, lat: number): Promise<Parcel | null> {
  const r = await fetch(ULDK + `${lon.toFixed(7)},${lat.toFixed(7)},4326`, { signal: AbortSignal.timeout(15000) });
  if (!r.ok) throw new Error(`ULDK ${r.status}`);
  const t = (await r.text()).trim().split("\n");
  if (t[0].trim() !== "0" || !t[1]) return null;           // −1: brak działki (np. poza Polską, woda)
  const [teryt, woj, powiat, gmina, obreb, nr, wkt] = t[1].split("|");
  return { teryt, woj, powiat, gmina, obreb, nr, geom: wkt ? wktToGeo(wkt) : null };
}

function nearestAddress(m: maplibregl.Map | null, lon: number, lat: number): string | null {
  if (!m) return null;
  const p = m.project([lon, lat]);
  const fs = m.queryRenderedFeatures([[p.x - 30, p.y - 30], [p.x + 30, p.y + 30]]).filter((f: any) => f.sourceLayer === "housenumber" && f.properties?.housenumber);
  if (!fs.length) return null;
  const d = (f: any) => { const c = f.geometry.type === "Point" ? f.geometry.coordinates : null; return c ? (c[0] - lon) ** 2 + (c[1] - lat) ** 2 : 1; };
  const f = fs.sort((a, b) => d(a) - d(b))[0];
  const street = m.queryRenderedFeatures([[p.x - 60, p.y - 60], [p.x + 60, p.y + 60]])
    .find((x: any) => x.sourceLayer === "transportation_name" && x.properties?.name)?.properties?.name;
  return `${street ? street + " " : ""}${f.properties!.housenumber}`;
}

const copy = (t: string) => { try { navigator.clipboard?.writeText(t); } catch { /* */ } };

export function PlaceCard({ lon, lat, getMap, setOverlay, onClose, onReport, onRoute }: {
  lon: number; lat: number; getMap: () => maplibregl.Map | null; setOverlay: (o: Overlay) => void; onClose: () => void;
  onReport?: (lon: number, lat: number) => void; onRoute?: (a: [number, number], b: [number, number]) => void;
}) {
  const [hint, setHint] = useState<string | null>(null);
  const routeEnd = (role: "a" | "b") => {
    routeEnds[role] = [lon, lat];
    const other = role === "a" ? routeEnds.b : routeEnds.a;
    if (other && onRoute && (other[0] !== lon || other[1] !== lat)) {
      const a = routeEnds.a!, b = routeEnds.b!;
      routeEnds.a = routeEnds.b = null;          // następna „Trasa stąd / tutaj” zaczyna nową parę
      onRoute(a, b);
    } else setHint(role === "a" ? "Początek zapamiętany — prawy klik w miejscu docelowym i „Trasa tutaj”." : "Cel zapamiętany — prawy klik w miejscu startu i „Trasa stąd”.");
  };
  const [el, setEl] = useState<Awaited<ReturnType<typeof elevationAt>> | "err" | undefined>(undefined);
  const [parcel, setParcel] = useState<Parcel | null | "err" | undefined>(undefined);
  const [addr, setAddr] = useState<string | null>(null);
  const [x92, y92] = toPuwg92(lon, lat);
  useEffect(() => {
    let on = true;
    setEl(undefined); setParcel(undefined);
    setOverlay({ type: "place", point: [lon, lat] });
    elevationAt(lon, lat).then((r) => on && setEl(r)).catch(() => on && setEl("err"));
    parcelAt(lon, lat).then((p) => { if (!on) return; setParcel(p); if (p?.geom) setOverlay({ type: "place", point: [lon, lat], geom: p.geom }); })
      .catch(() => on && setParcel("err"));
    setAddr(nearestAddress(getMap(), lon, lat));
    return () => { on = false; };
  }, [lon, lat]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => () => setOverlay(null), []);   // eslint-disable-line react-hooks/exhaustive-deps
  const pl = inPoland(lon, lat);
  const bbox = `${(lon - 0.002).toFixed(5)},${(lat - 0.0012).toFixed(5)},${(lon + 0.002).toFixed(5)},${(lat + 0.0012).toFixed(5)}`;
  const area = parcel && parcel !== "err" && parcel.geom
    ? (parcel.geom.type === "Polygon" ? ringArea(parcel.geom.coordinates[0]) : parcel.geom.coordinates.reduce((s: number, p: any) => s + ringArea(p[0]), 0)) : null;
  return (
    <div className="card place">
      <div className="card-head"><h2>Co tu jest?</h2><button className="icon-btn" onClick={onClose} aria-label="Zamknij"><Close /></button></div>
      <table className="kv small"><tbody>
        <tr><th>WGS84</th><td>{lat.toFixed(6)}, {lon.toFixed(6)} <button className="link" onClick={() => copy(`${lat.toFixed(6)}, ${lon.toFixed(6)}`)}>kopiuj</button>
          <div className="muted">{dms(lat, "N", "S")} {dms(lon, "E", "W")}</div></td></tr>
        <tr><th>PUWG 1992</th><td>x {x92.toFixed(1)} · y {y92.toFixed(1)} <button className="link" onClick={() => copy(`${x92.toFixed(2)} ${y92.toFixed(2)}`)}>kopiuj</button></td></tr>
        <tr><th>Wysokość</th><td>{el === undefined ? "…" : el === "err" || el === null ? <span className="muted">usługa niedostępna</span> : <>
          <b>{el.elev.toFixed(1)} m n.p.m.</b>{el.slope != null && <> · nachylenie {el.slope.toFixed(0)}° ({Math.round(Math.tan((el.slope * Math.PI) / 180) * 100)}%)</>}
          <div className="muted">{pl && el.res < 2.5 ? `NMT 1 m GUGiK (przez Mapterhorn), piksel ${el.res.toFixed(1)} m, ±0,5–1 m`
            : `model globalny GLO-30 / niższe przybliżenie, piksel ${el.res.toFixed(0)} m, ±5 m`}</div></>}</td></tr>
        <tr><th>Działka</th><td>{parcel === undefined ? "…" : parcel === "err" ? <span className="muted">usługa ULDK niedostępna</span>
          : parcel === null ? <span className="muted">brak działki w ewidencji w tym punkcie</span> : <>
            <b>nr {parcel.nr}</b>, obręb {parcel.obreb}{area != null && <> · {area >= 10000 ? `${fmt(area / 10000, 2)} ha` : `${fmt(Math.round(area))} m²`}</>}
            <div className="muted">gm. {parcel.gmina}, {parcel.powiat}, woj. {parcel.woj}</div>
            <div className="muted">TERYT {parcel.teryt} <button className="link" onClick={() => copy(parcel.teryt)}>kopiuj</button></div></>}</td></tr>
        <tr><th>Adres</th><td>{addr ?? <span className="muted">brak numeru w widoku (podkład „Szczegółowa” lub „Ortofoto”, przybliżenie ≥ 17, albo warstwa „Punkty adresowe”)</span>}</td></tr>
      </tbody></table>
      {hint && <p className="small" role="status">{hint}</p>}
      <p className="small muted">Działka: Usługa Lokalizacji Działek Katastralnych (GUGiK) — dane ewidencji, bez danych właściciela.
        Adres: OpenStreetMap. Wysokość liczona w przeglądarce z kafli rzeźby terenu.</p>
      <div className="btn-row">
        {onRoute && <button className="btn small" onClick={() => routeEnd("a")} title="Trasa dla wozu z tego miejsca">Trasa stąd</button>}
        {onRoute && <button className="btn small" onClick={() => routeEnd("b")} title="Trasa dla wozu do tego miejsca">Trasa tutaj</button>}
        {onReport && <button className="btn small" onClick={() => onReport(lon, lat)}>Zgłoszenie w tym miejscu</button>}
        <a className="btn small" href={`https://mapy.geoportal.gov.pl/imap/Imgp_2.html?gpmap=gp0&bbox=${bbox}&crs=EPSG:4326`} target="_blank" rel="noreferrer">Geoportal</a>
        <button className="btn small" onClick={() => setBase({ base: "orto" })}>Ortofoto</button>
        <button className="btn small" onClick={() => setBase({ t3d: true })}>Widok 3D</button>
      </div>
    </div>
  );
}

/** Wynik pomiaru: długość + profil wysokości (linia) albo powierzchnia i obwód (wielokąt). */
export function MeasureCard({ geom, setOverlay, onClose, onAgain }: { geom: any; setOverlay: (o: Overlay) => void; onClose: () => void;
  onAgain: (t: "LineString" | "Polygon") => void }) {
  const line = geom.type === "LineString";
  const pts: [number, number][] = line ? geom.coordinates : geom.coordinates[0];
  const len = lineLength(pts);
  const area = line ? 0 : ringArea(pts);
  const [prof, setProf] = useState<{ d: number; e: number | null }[] | null>(null);
  const [hover, setHover] = useState<number | null>(null);
  useEffect(() => { setOverlay({ type: "measure", geom }); return () => setOverlay(null); }, [geom]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!line) return;
    let on = true; setProf(null);
    profile(pts).then((p) => on && setProf(p)).catch(() => on && setProf([]));
    return () => { on = false; };
  }, [geom]);   // eslint-disable-line react-hooks/exhaustive-deps
  const st = useMemo(() => {
    const v = (prof || []).filter((x) => x.e != null) as { d: number; e: number }[];
    if (v.length < 2) return null;
    let up = 0, down = 0, maxGrade = 0;
    for (let i = 1; i < v.length; i++) {
      const dz = v[i].e - v[i - 1].e;
      if (dz > 0) up += dz; else down -= dz;
    }
    // spadek na odcinkach ≥ 10 m — krótsze dają szum modelu (krawędzie skarp, mosty)
    const win = Math.max(10, len / 40);
    for (let i = 0, j = 0; i < v.length; i++) {
      while (j < v.length - 1 && v[j].d - v[i].d < win) j++;
      if (v[j].d - v[i].d >= win * 0.99) maxGrade = Math.max(maxGrade, Math.abs(v[j].e - v[i].e) / (v[j].d - v[i].d));
    }
    return { v, up, down, maxGrade, win, min: Math.min(...v.map((x) => x.e)), max: Math.max(...v.map((x) => x.e)) };
  }, [prof]);
  const km = (m: number) => m >= 1000 ? `${fmt(m / 1000, 2)} km` : `${fmt(Math.round(m))} m`;
  const W = 300, H = 110, P = 26;
  return (
    <div className="card measure">
      <div className="card-head"><h2>Pomiar</h2><button className="icon-btn" onClick={onClose} aria-label="Zamknij"><Close /></button></div>
      {line ? <p><b>Długość: {km(len)}</b> <span className="small muted">· {pts.length} punktów</span></p>
        : <p><b>Powierzchnia: {area >= 10000 ? `${fmt(area / 10000, 2)} ha` : `${fmt(Math.round(area))} m²`}</b>
          <span className="small muted"> · {fmt(Math.round(area))} m² · obwód {km(lineLength([...pts, pts[0]]))}</span></p>}
      {line && (prof === null ? <p className="small muted">Liczę profil wysokości…</p> : !st ? <p className="small muted">Profil niedostępny (usługa rzeźby terenu).</p> : (
        <>
          <svg className="profile" viewBox={`0 0 ${W} ${H}`} role="img" aria-label="Profil wysokości"
            onMouseMove={(e) => { const r = (e.currentTarget as SVGSVGElement).getBoundingClientRect(); const fx = ((e.clientX - r.left) / r.width * W - P) / (W - P - 4);
              setHover(Math.max(0, Math.min(st.v.length - 1, Math.round(fx * (st.v.length - 1))))); }} onMouseLeave={() => setHover(null)}>
            {(() => {
              const X = (d: number) => P + (d / len) * (W - P - 4), span = Math.max(1, st.max - st.min);
              const Y = (e: number) => 6 + (1 - (e - st.min) / span) * (H - 22);
              const path = st.v.map((x, i) => `${i ? "L" : "M"}${X(x.d).toFixed(1)},${Y(x.e).toFixed(1)}`).join("");
              const hv = hover != null ? st.v[hover] : null;
              return <>
                <line x1={P} x2={W - 4} y1={H - 16} y2={H - 16} className="ax" />
                <path d={`${path}L${X(st.v[st.v.length - 1].d)},${H - 16}L${X(0)},${H - 16}Z`} className="area" />
                <path d={path} className="ln" />
                <text x={2} y={12} className="lb">{Math.round(st.max)}</text>
                <text x={2} y={H - 18} className="lb">{Math.round(st.min)}</text>
                <text x={W - 4} y={H - 3} className="lb" textAnchor="end">{km(len)}</text>
                {hv && <><line x1={X(hv.d)} x2={X(hv.d)} y1={4} y2={H - 16} className="hv" /><circle cx={X(hv.d)} cy={Y(hv.e)} r={3} className="dot" />
                  <text x={Math.min(W - 70, X(hv.d) + 4)} y={14} className="lb">{km(hv.d)} · {hv.e.toFixed(0)} m</text></>}
              </>;
            })()}
          </svg>
          <p className="small">Wysokość {Math.round(st.min)}–{Math.round(st.max)} m n.p.m. · podejścia {Math.round(st.up)} m · zejścia {Math.round(st.down)} m
            · największy spadek {Math.round(st.maxGrade * 100)}% <span className="muted">(na odcinku {km(st.win)})</span></p>
        </>))}
      <div className="btn-row">
        <button className="btn small" onClick={() => onAgain("LineString")}>Nowa linia</button>
        <button className="btn small" onClick={() => onAgain("Polygon")}>Nowa powierzchnia</button>
      </div>
      <p className="small muted">Odległości i powierzchnie liczone na kuli (błąd &lt; 0,5% w Polsce). Profil z rzeźby terenu — w Polsce NMT 1 m GUGiK.</p>
    </div>
  );
}

/** Warstwy deck.gl dla karty miejsca (punkt + obrys działki) i pomiaru. */
export function buildOverlay(o: Overlay) {
  if (!o) return [];
  const out: any[] = [];
  if (o.geom) out.push(new GeoJsonLayer({ id: `ov-${o.type}`, data: { type: "Feature", geometry: o.geom, properties: {} } as any,
    stroked: true, filled: o.geom.type !== "LineString", getFillColor: [255, 196, 0, 50], getLineColor: [255, 170, 0, 255],
    lineWidthUnits: "pixels", getLineWidth: 3 }));
  if (o.paths?.length) {
    const ps = [...o.paths].sort((x, y) => Number(x.main) - Number(y.main));      // główna na wierzchu
    out.push(new PathLayer({ id: "ov-route", data: ps, getPath: (x: any) => x.path, widthUnits: "pixels", capRounded: true, jointRounded: true,
      getWidth: (x: any) => (x.main ? 5 : 3.5), getColor: (x: any) => (x.main ? [31, 79, 191, 235] : [90, 98, 110, 150]) }));
  }
  if (o.point) out.push(new ScatterplotLayer({ id: "ov-pt", data: [o.point], getPosition: (p: any) => p, radiusUnits: "pixels", getRadius: 7,
    stroked: true, lineWidthUnits: "pixels", getLineWidth: 3, getFillColor: o.type === "route" ? [22, 130, 60, 255] : [255, 196, 0, 255],
    getLineColor: [20, 20, 20, 255] }));
  if (o.point2) out.push(new ScatterplotLayer({ id: "ov-pt2", data: [o.point2], getPosition: (p: any) => p, radiusUnits: "pixels", getRadius: 7,
    stroked: true, lineWidthUnits: "pixels", getLineWidth: 3, getFillColor: [200, 32, 47, 255], getLineColor: [20, 20, 20, 255] }));
  return out;
}

/** Pasek podkładu na mapie: Mapa · Szczegółowa · Ortofoto · Teren, 3D, warstwice, pomiar. Na telefonie zwinięty. */
export function BaseBar({ onMeasure }: { onMeasure: (t: "LineString" | "Polygon") => void }) {
  const b = useBasemap();
  const [open, setOpen] = useState(false);
  return (
    <div className={`base-bar${open ? " open" : ""}`} role="toolbar" aria-label="Podkład i teren">
      <button className="base-toggle btn small" onClick={() => setOpen(!open)} aria-expanded={open}
        title="Podkład, 3D, warstwice, pomiar odległości i pola">Mapa: {BASES.find((x) => x.id === b.base)?.label}{b.t3d ? " · 3D" : ""}{b.contours ? " · warstwice" : ""} {open ? "▴" : "▾"}</button>
      <div className="base-body">
        <div className="seg small" role="radiogroup" aria-label="Podkład">
          {BASES.map((x) => <button key={x.id} role="radio" aria-checked={b.base === x.id} className={b.base === x.id ? "on" : ""}
            title={x.hint} onClick={() => setBase({ base: x.id })}>{x.label}</button>)}
        </div>
        <div className="seg small">
          <button className={b.t3d ? "on" : ""} aria-pressed={b.t3d} onClick={() => setBase({ t3d: !b.t3d })}
            title="Rzeźba terenu w 3D (NMT 1 m). Obrót: prawy przycisk albo Ctrl + przeciąganie; dwa palce na telefonie.">3D</button>
          <button className={b.contours ? "on" : ""} aria-pressed={b.contours} onClick={() => setBase({ contours: !b.contours })}
            title="Warstwice z NMT: co 10 m przy małym przybliżeniu, do 1 m przy dużym">Warstwice</button>
          <button onClick={() => onMeasure("LineString")} title="Odległość i profil wysokości wzdłuż linii">Zmierz</button>
          <button onClick={() => onMeasure("Polygon")} title="Powierzchnia i obwód">Pole</button>
        </div>
        <span className="small muted base-tip">Prawy klik na mapie: co tu jest</span>
      </div>
    </div>
  );
}
