import React, { useEffect, useMemo, useRef, useState } from "react";
import maplibregl from "maplibre-gl";
import { MapboxOverlay } from "@deck.gl/mapbox";
import { GeoJsonLayer, ScatterplotLayer, TextLayer } from "@deck.gl/layers";
import { H3HexagonLayer } from "@deck.gl/geo-layers";
import { latLngToCell } from "h3-js";
import { get, post, send, STATIC, fmt, hexToRgb, RISK_COLORS } from "./api";

/** Delta — wspólny obraz sytuacji (wszystkie zagrożenia, siły, ostrzeżenia) i rekomendacje wyprzedzające. */

const STYLE = "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json";
const LEVEL_NAMES = ["brak", "niskie", "umiarkowane", "wysokie", "bardzo wysokie"];
// poziom zagrożenia = jedna rampa sekwencyjna (ta sama, zwalidowana, co ryzyko pożaru); typ zagrożenia = etykieta
const levelColor = (l: number, a = 255) => hexToRgb(RISK_COLORS[Math.max(0, Math.min(4, l))], a);
const HZ_ICON: Record<string, string> = { wildfire: "🔥", flood: "🌊", wind: "🌪", heat: "☀", cold: "❄" };
const STATUS_CLASS: Record<string, string> = { "gotowa": "good", "w akcji": "critical", "ograniczona": "warning", "wyłączona": "off" };
const STATUS_RGB: Record<string, [number, number, number]> = {
  "gotowa": [10, 172, 35], "w akcji": [220, 60, 61], "ograniczona": [251, 179, 21], "wyłączona": [120, 120, 120] };
const KIND_LABEL: Record<string, string> = { "gotowość": "gotowość", "sprzęt": "sprzęt / przesunięcie", "luka pokrycia": "luka pokrycia", "woda": "zaopatrzenie wodne" };

type Unit = [string, string, string, boolean, string, number, number, Record<string, number>];
type Sel = { type: "cell"; id: string } | { type: "unit"; id: string } | { type: "rec"; id: string } | null;

function q(path: string, params: Record<string, string | number | undefined>) {
  const s = Object.entries(params).filter(([, v]) => v !== undefined && v !== "").map(([k, v]) => `${k}=${v}`).join("&");
  return s ? `${path}?${s}` : path;
}

export default function Delta() {
  const [meta, setMeta] = useState<any>(null);
  const [scenario, setScenario] = useState("");
  const [k, setK] = useState(0);
  const [hazard, setHazard] = useState<string>("all");
  const [summary, setSummary] = useState<any>(null);
  const [cells, setCells] = useState<any[]>([]);
  const [recs, setRecs] = useState<any[]>([]);
  const [warn, setWarn] = useState<any>(null);
  const [hydro, setHydro] = useState<any[]>([]);
  const [units, setUnits] = useState<Unit[]>([]);
  const [points, setPoints] = useState<any[]>([]);
  const [brief, setBrief] = useState<any>(null);
  const [sel, setSel] = useState<Sel>(null);
  const [tab, setTab] = useState<"recs" | "brief">("recs");
  const [registry, setRegistry] = useState(false);
  const [zoom, setZoom] = useState(5.6);
  const [layers, setLayers] = useState({ hazards: true, warnings: true, hydro: true, psp: true, osp: false, water: false, recs: true });
  const [err, setErr] = useState<string | null>(null);

  const reloadUnits = () => get("/api/delta/units").then(setUnits).catch(() => setUnits([]));
  useEffect(() => {
    get("/api/delta/meta").then(setMeta).catch((e) => setErr(String(e.message || e)));
    reloadUnits();
    get("/api/delta/points").then(setPoints).catch(() => setPoints([]));
  }, []);
  useEffect(() => {
    const p = { scenario };
    setSel(null);
    get(q("/api/delta/summary", p)).then(setSummary).catch(() => setSummary(null));
    get(q("/api/delta/recommendations", p)).then(setRecs).catch(() => setRecs([]));
    get(q("/api/delta/warnings", p)).then(setWarn).catch(() => setWarn(null));
    get(q("/api/delta/hydro", p)).then(setHydro).catch(() => setHydro([]));
    setBrief(null);
    get(q("/api/delta/briefing", p)).then(setBrief).catch(() => setBrief(null));
    const sc = meta?.scenarios?.find((s: any) => s.id === scenario);
    if (sc?.focus) setFocus(sc.focus);
  }, [scenario, meta]);
  useEffect(() => { get(q("/api/delta/hazards", { k, scenario })).then(setCells).catch(() => setCells([])); }, [k, scenario]);

  const [focus, setFocus] = useState<{ lat: number; lon: number; zoom?: number } | null>(null);
  const shownRecs = useMemo(() => recs.filter((r) => hazard === "all" || r.hazard === hazard), [recs, hazard]);
  const selRec = sel?.type === "rec" ? recs.find((r) => r.id === sel.id) : null;
  const selUnit = sel?.type === "unit" ? units.find((u) => u[0] === sel.id) : null;
  const exercise = scenario ? meta?.scenarios?.find((s: any) => s.id === scenario) : null;

  if (err) return <div className="delta-empty">Widok Delta niedostępny: {err}</div>;

  return (
    <div className="delta">
      <aside className="panel left delta-left">
        <section>
          <h3>Tryb</h3>
          <div className="seg">
            <button className={scenario === "" ? "on" : ""} onClick={() => setScenario("")}>Stan rzeczywisty</button>
            {(meta?.scenarios || []).map((s: any) => (
              <button key={s.id} className={scenario === s.id ? "on exercise" : ""} onClick={() => setScenario(s.id)} title={s.description}>
                Ćwiczenie: {s.name.split(" — ")[0]}
              </button>
            ))}
          </div>
          {exercise && <p className="exercise-note"><b>ĆWICZENIE — {exercise.name}.</b> {exercise.description} Dane syntetyczne nałożone na bieżące 72 h.</p>}
        </section>
        <section>
          <h3>Horyzont</h3>
          <div className="seg">
            {(meta?.days || []).map((d: string, i: number) => (
              <button key={d} className={k === i ? "on" : ""} onClick={() => setK(i)}>{i === 0 ? "dziś" : `+${i * 24} h`}<small> {d.slice(5)}</small></button>
            ))}
          </div>
        </section>
        <section>
          <h3>Zagrożenia (72 h)</h3>
          <div className="hz-tiles">
            <button className={`hz-tile ${hazard === "all" ? "on" : ""}`} onClick={() => setHazard("all")}>
              <span className="hz-name">Wszystkie</span><span className="muted small">najwyższy poziom w komórce</span>
            </button>
            {(summary?.hazards || []).map((h: any) => (
              <button key={h.hazard} className={`hz-tile ${hazard === h.hazard ? "on" : ""}`} onClick={() => setHazard(h.hazard)}>
                <span className="hz-name">{HZ_ICON[h.hazard]} {h.name}</span>
                <span className="lvl"><i style={{ background: RISK_COLORS[h.max_level] }} />{h.level_name}</span>
                <span className="muted small">{h.cells_2plus ? `${fmt(h.cells_2plus)} kom. ≥ umiarkowane · szczyt ${h.peak_date?.slice(5)}` : "brak zagrożenia ≥ umiarkowane"}</span>
              </button>
            ))}
          </div>
        </section>
        <section>
          <h3>Warstwy</h3>
          {([["hazards", "Poziom zagrożenia (siatka)"], ["warnings", "Ostrzeżenia IMGW"], ["hydro", "Wodowskazy IMGW"],
            ["psp", "Jednostki PSP"], ["osp", "OSP (od przybliżenia)"], ["water", "Punkty wody i lądowiska (OSM)"], ["recs", "Rekomendacje"]] as const).map(([key, label]) => (
            <label key={key} className="toggle"><input type="checkbox" checked={(layers as any)[key]} onChange={() => setLayers((l) => ({ ...l, [key]: !(l as any)[key] }))} /><span>{label}</span></label>
          ))}
          <div className="eyebrow" style={{ marginTop: 10 }}>poziom zagrożenia</div>
          <div className="ramp">{[1, 2, 3, 4].map((l) => <span key={l} style={{ background: RISK_COLORS[l] }} title={LEVEL_NAMES[l]} />)}</div>
          <div className="ramp-labels"><span>niskie</span><span>bardzo wysokie</span></div>
          <div className="eyebrow" style={{ marginTop: 8 }}>gotowość jednostek</div>
          {Object.keys(STATUS_RGB).map((s) => <div key={s} className="lg"><i className={`st st-${STATUS_CLASS[s]}`} />{s}</div>)}
        </section>
        <Forces summary={summary?.resources} sample={meta?.sample_resources} onOpen={() => setRegistry(true)} />
        <section>
          <h3>Ostrzeżenia ({warn?.warnings?.length ?? 0})</h3>
          <ul className="warn-list">
            {(warn?.warnings || []).slice(0, 14).map((w: any) => (
              <li key={w.id + w.event}>
                <span className={`chip lvl-chip lvl-${w.level > 0 ? Math.min(4, w.level + 1) : 1}`}>{w.level > 0 ? `st. ${w.level}` : "info"}</span>
                <b>{w.event}</b>
                <div className="small muted">{w.source === "hydro" ? "hydro" : "meteo"} · {w.n_areas} obsz. · do {String(w.valid_to).slice(0, 16).replace("T", " ").replace("2100-01-01 00:00", "odwołania")}</div>
              </li>
            ))}
          </ul>
        </section>
      </aside>

      <DeltaMap cells={cells} hazard={hazard} warn={warn} hydro={hydro} units={units} points={points} recs={shownRecs}
        layers={layers} sel={sel} selRec={selRec} focus={focus} onZoom={setZoom} zoom={zoom}
        onSelect={(s: Sel) => { setSel(s); if (s?.type === "rec") setTab("recs"); }} />

      <aside className="panel right delta-right">
        {exercise && <div className="exercise-banner">ĆWICZENIE · {exercise.name}</div>}
        {sel?.type === "cell" && <CellView h3={sel.id} scenario={scenario} onClose={() => setSel(null)} onUnit={(id) => setSel({ type: "unit", id })} />}
        {sel?.type === "unit" && selUnit && <UnitView unit={selUnit} meta={meta} onClose={() => setSel(null)} onSaved={reloadUnits} />}
        {(!sel || sel.type === "rec") && (
          <>
            <div className="seg" style={{ marginTop: 10 }}>
              <button className={tab === "recs" ? "on" : ""} onClick={() => setTab("recs")}>Rekomendacje ({shownRecs.length})</button>
              <button className={tab === "brief" ? "on" : ""} onClick={() => setTab("brief")}>Briefing</button>
            </div>
            {tab === "brief" ? (
              <div className="briefing">
                <pre>{brief?.text ?? "…"}</pre>
                <p className="small muted">
                  Redakcja: {brief?.provider === "template" ? "szablon (silnik własny)" : `model językowy (${brief?.provider})`}
                  {brief?.fallback ? " — dostawca LLM niedostępny, użyto szablonu" : ""}.
                  Priorytety i działania wylicza deterministyczny silnik Delta; model językowy (jeśli włączony) tylko redaguje tekst.
                </p>
              </div>
            ) : (
              <div className="recs">
                {shownRecs.length === 0 && <p className="muted small">Brak rekomendacji dla wybranych zagrożeń w horyzoncie 72 h.</p>}
                {shownRecs.slice(0, 120).map((r) => (
                  <RecCard key={r.id} r={r} open={selRec?.id === r.id}
                    onClick={() => { setSel(selRec?.id === r.id ? null : { type: "rec", id: r.id }); setFocus({ lat: r.lat, lon: r.lon, zoom: r.regional ? 7 : 9 }); }} />
                ))}
              </div>
            )}
          </>
        )}
      </aside>

      {registry && <Registry meta={meta} units={units} onClose={() => setRegistry(false)} onChanged={reloadUnits} />}
    </div>
  );
}

// ------------------------------------------------------------------ mapa
function DeltaMap({ cells, hazard, warn, hydro, units, points, recs, layers, sel, selRec, focus, onSelect, onZoom, zoom }: any) {
  const ref = useRef<HTMLDivElement>(null);
  const map = useRef<maplibregl.Map | null>(null);
  const overlay = useRef<MapboxOverlay | null>(null);
  const [hover, setHover] = useState<{ x: number; y: number; html: string } | null>(null);

  useEffect(() => {
    const m = new maplibregl.Map({ container: ref.current!, style: STYLE, center: [19.3, 52.0], zoom: 5.6, attributionControl: { compact: true } });
    m.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    m.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "top-left");
    const ov = new MapboxOverlay({ interleaved: false, layers: [] });
    m.addControl(ov as any);
    m.on("zoomend", () => onZoom(m.getZoom()));
    map.current = m; overlay.current = ov;
    return () => m.remove();
  }, []);
  useEffect(() => { if (focus && map.current) map.current.flyTo({ center: [focus.lon, focus.lat], zoom: focus.zoom ?? 8, speed: 1.6 }); }, [focus]);

  const data = useMemo(() => cells.map((c: any) => ({ ...c, l: hazard === "all" ? c.mx : (c.lv[hazard] ?? 0) })).filter((c: any) => c.l > 0), [cells, hazard]);
  const tip = (html: string | null, i: any) => setHover(html ? { x: i.x, y: i.y, html } : null);

  const deckLayers = useMemo(() => {
    const L: any[] = [];
    if (layers.hazards && data.length) {
      L.push(new H3HexagonLayer({
        id: "hz", data, getHexagon: (d: any) => d.h3, extruded: false, stroked: false, pickable: true,
        getFillColor: (d: any) => levelColor(d.l, 30 + d.l * 30), updateTriggers: { getFillColor: [hazard] },
        onClick: (i: any) => i.object && onSelect({ type: "cell", id: i.object.h3 }),
        onHover: (i: any) => tip(i.object ? `<b>${LEVEL_NAMES[i.object.l]}</b>${hazard === "all" ? "" : ""}<br/>` +
          Object.entries(i.object.lv).sort((a: any, b: any) => b[1] - a[1]).map(([h, l]: any) => `${HZ_ICON[h]} ${LEVEL_NAMES[l]}`).join("<br/>") +
          `<br/><span class="muted">kliknij: powody i najbliższe siły</span>` : null, i),
      }));
    }
    if (selRec?.cells?.length) {
      L.push(new H3HexagonLayer({ id: "selcells", data: selRec.cells.map((h: string) => ({ h3: h })), getHexagon: (d: any) => d.h3,
        filled: false, stroked: true, extruded: false, getLineColor: [255, 255, 255, 230], lineWidthMinPixels: 1.5 }));
    }
    if (layers.warnings && warn?.areas?.features?.length) {
      L.push(new GeoJsonLayer({
        id: "warn", data: warn.areas, filled: true, stroked: true, pickable: true,
        getFillColor: (f: any) => levelColor(f.properties.level, 18), getLineColor: (f: any) => levelColor(f.properties.level, 220),
        lineWidthMinPixels: 1.2, getDashArray: [3, 2],
        onHover: (i: any) => tip(i.object ? `<b>${i.object.properties.name}</b><br/>${i.object.properties.events.join("<br/>")}` : null, i),
        // klik w obszar ostrzeżenia (pod nim brak heksa ≥ niskie) → komórka siatki pod kursorem
        onClick: (i: any) => i.coordinate && onSelect({ type: "cell", id: latLngToCell(i.coordinate[1], i.coordinate[0], 6) }),
      }));
    }
    if (layers.water && points.length) {
      L.push(new ScatterplotLayer({
        id: "pts", data: points, getPosition: (d: any) => [d.lon, d.lat], radiusUnits: "pixels",
        getRadius: (d: any) => (d.kind === "woda" ? 2.5 : 4), pickable: true,
        getFillColor: (d: any) => (d.kind === "woda" ? [51, 140, 237, 200] : [239, 239, 239, 220]),
        onHover: (i: any) => tip(i.object ? `<b>${i.object.kind === "woda" ? "Punkt wody" : "Lądowisko"}</b><br/>${i.object.subkind}${i.object.name ? " · " + i.object.name : ""}` : null, i),
      }));
    }
    if (layers.hydro && hydro.length) {
      L.push(new ScatterplotLayer({
        id: "hydro", data: hydro, getPosition: (d: any) => [d.lon, d.lat], radiusUnits: "pixels",
        getRadius: (d: any) => (d.status ? 4 + d.status * 1.5 : 2.5), stroked: true, lineWidthMinPixels: 1,
        getFillColor: (d: any) => (d.status ? levelColor(d.status) : [110, 120, 135, 160]), getLineColor: [17, 19, 23, 255], pickable: true,
        onHover: (i: any) => tip(i.object ? `<b>Wodowskaz ${i.object.name}</b> (${i.object.river ?? "—"})<br/>stan ${fmt(i.object.level_cm)} cm · ostrz. ${fmt(i.object.warn_cm)} · alarm. ${fmt(i.object.alarm_cm)}` +
          (i.object.why ? `<br/>${i.object.why}` : "") : null, i),
      }));
    }
    const vis = units.filter((u: Unit) => (u[2] === "PSP" ? layers.psp : layers.osp && u[3] && zoom >= 8));
    if (vis.length) {
      L.push(new ScatterplotLayer({
        id: "units", data: vis, getPosition: (u: Unit) => [u[6], u[5]], radiusUnits: "pixels",
        getRadius: (u: Unit) => (u[2] === "PSP" ? 5 : 3), stroked: true, lineWidthMinPixels: 1.5, pickable: true,
        getFillColor: (u: Unit) => (u[4] === "wyłączona" ? [90, 90, 90, 220] : u[2] === "PSP" ? [51, 140, 237, 255] : [51, 140, 237, 150]),
        getLineColor: (u: Unit) => (u[4] === "gotowa" ? [17, 19, 23, 255] : [...STATUS_RGB[u[4]], 255]),
        getLineWidth: (u: Unit) => (u[4] === "gotowa" ? 1 : 2.5), lineWidthUnits: "pixels",
        updateTriggers: { getFillColor: [vis], getLineColor: [vis] },
        onClick: (i: any) => i.object && onSelect({ type: "unit", id: i.object[0] }),
        onHover: (i: any) => tip(i.object ? `<b>${i.object[1]}</b><br/>${i.object[2]}${i.object[2] === "OSP" && i.object[3] ? " (KSRG)" : ""} · ${i.object[4]}<br/>` +
          Object.entries(i.object[7]).map(([t, n]) => `${t}×${n}`).join(" ") : null, i),
      }));
    }
    if (layers.recs && recs.length) {
      const top = recs.slice(0, 40);
      L.push(new ScatterplotLayer({
        id: "recs", data: top, getPosition: (r: any) => [r.lon, r.lat], radiusUnits: "pixels", getRadius: 9,
        stroked: true, lineWidthMinPixels: 2, filled: true, pickable: true,
        getFillColor: (r: any) => (selRec?.id === r.id ? [255, 255, 255, 255] : [17, 19, 23, 230]), getLineColor: (r: any) => levelColor(r.level),
        updateTriggers: { getFillColor: [selRec?.id] },
        onClick: (i: any) => i.object && onSelect({ type: "rec", id: i.object.id }),
        onHover: (i: any) => tip(i.object ? `<b>#${i.object.rank} ${i.object.title}</b><br/>${i.object.area_name}` : null, i),
      }));
      L.push(new TextLayer({
        id: "recs-t", data: top, getPosition: (r: any) => [r.lon, r.lat], getText: (r: any) => String(r.rank), getSize: 11,
        getColor: (r: any) => (selRec?.id === r.id ? [17, 19, 23, 255] : [239, 239, 239, 255]), fontWeight: 700,
        updateTriggers: { getColor: [selRec?.id] }, getTextAnchor: "middle", getAlignmentBaseline: "center",
      }));
    }
    return L;
  }, [data, hazard, warn, hydro, units, points, recs, layers, selRec, zoom]);
  useEffect(() => { overlay.current?.setProps({ layers: deckLayers }); }, [deckLayers]);

  return (
    <div className="map-wrap">
      <div ref={ref} className="map" />
      {hover && <div className="map-tip" style={{ left: hover.x + 12, top: hover.y + 12 }} dangerouslySetInnerHTML={{ __html: hover.html }} />}
    </div>
  );
}

// ------------------------------------------------------------------ panele
function RecCard({ r, open, onClick }: { r: any; open: boolean; onClick: () => void }) {
  return (
    <div className={`rec ${open ? "open" : ""}`} onClick={onClick}>
      <div className="rec-head">
        <span className="rank">{r.rank}</span>
        <span className={`chip lvl-chip lvl-${r.level}`}>{HZ_ICON[r.hazard]} {r.level_name}</span>
        <span className="chip">{KIND_LABEL[r.kind] ?? r.kind}</span>
        <span className="small muted">{r.date.slice(5)}</span>
      </div>
      <div className="rec-title">{r.title}</div>
      <div className="small muted">{r.area_name}{r.woj && !r.regional ? ` · ${r.woj}` : ""}</div>
      {open && (
        <div className="rec-body" onClick={(e) => e.stopPropagation()}>
          <h4>Działania</h4>
          <ul>{r.actions.map((a: string) => <li key={a}>{a}</li>)}</ul>
          {r.units?.length > 0 && (
            <>
              <h4>Proponowane przesunięcia</h4>
              <table className="table small"><tbody>
                {r.units.map((u: any) => <tr key={u.unit_id + u.type}><td>{u.unit}</td><td>{u.type}</td><td>{fmt(u.minutes)} min</td></tr>)}
              </tbody></table>
            </>
          )}
          <h4>Uzasadnienie</h4>
          <ul className="reasons">{r.reasons.map((a: string) => <li key={a}>{a}</li>)}</ul>
          <h4>Dowody</h4>
          <table className="table small"><tbody>
            {Object.entries(r.evidence).map(([key, v]) => (
              <tr key={key}><td>{key.replace(/_/g, " ")}</td><td>{typeof v === "object" ? Object.entries(v as any).map(([a, b]) => `${a}: ${b}`).join(", ") : typeof v === "number" ? fmt(v) : String(v)}</td></tr>
            ))}
          </tbody></table>
        </div>
      )}
    </div>
  );
}

function CellView({ h3, scenario, onClose, onUnit }: { h3: string; scenario: string; onClose: () => void; onUnit: (id: string) => void }) {
  const [d, setD] = useState<any>(null);
  const [e, setE] = useState<string | null>(null);
  useEffect(() => { setD(null); setE(null); get(q(`/api/delta/cell/${h3}`, { scenario })).then(setD).catch((x) => setE(String(x.message || x))); }, [h3, scenario]);
  const byDay: Record<string, any[]> = {};
  (d?.hazards || []).forEach((h: any) => { (byDay[h.date] ||= []).push(h); });
  return (
    <div>
      <div className="panel-head"><div><div className="eyebrow">komórka siatki · {h3}</div><h2>{d?.cell?.pow ?? "…"}</h2></div><button className="icon" onClick={onClose}>×</button></div>
      {e && <p className="muted small">{STATIC ? "Szczegóły tej komórki są poza zakresem wersji demonstracyjnej (dostępne dla komórek objętych rekomendacjami lub z zagrożeniem wysokim i bardzo wysokim)." : e}</p>}
      {d && (
        <>
          <table className="table small"><tbody>
            <tr><td>dojazd PSP / OSP</td><td>{fmt(d.cell.t_psp)} / {fmt(d.cell.t_osp)} min</td></tr>
            <tr><td>PSP w 20 min</td><td>{fmt(d.cell.n_psp_20)}</td></tr>
            <tr><td>hydranty (OSM)</td><td>{fmt(d.cell.hydrants)}</td></tr>
            <tr><td>budynki · las</td><td>{fmt(d.cell.buildings)} · {fmt((d.cell.lc_forest || 0) * 100)}%</td></tr>
            <tr><td>komenda</td><td>{d.cell.kppsp}</td></tr>
          </tbody></table>
          <h4>Zagrożenia i powody</h4>
          {Object.keys(byDay).length === 0 && <p className="muted small">Brak zagrożeń w horyzoncie 72 h.</p>}
          {Object.entries(byDay).map(([day, hs]) => (
            <div key={day} className="cell-day">
              <div className="eyebrow">{day}</div>
              {hs.map((h: any) => (
                <div key={h.hazard} className="small"><span className={`chip lvl-chip lvl-${h.level}`}>{HZ_ICON[h.hazard]} {LEVEL_NAMES[h.level]}</span> {h.reasons.join("; ")}</div>
              ))}
            </div>
          ))}
          <h4>Najbliższe jednostki PSP</h4>
          <table className="table small"><tbody>
            {d.nearest_psp.map((u: any) => (
              <tr key={u.id} className="clickable" onClick={() => onUnit(u.id)}>
                <td>{u.name}</td><td>{fmt(u.minutes)} min</td><td><i className={`st st-${STATUS_CLASS[u.status]}`} /> {u.status}</td>
                <td className="muted">{Object.entries(u.equipment).map(([t, n]) => `${t}×${n}`).join(" ")}</td>
              </tr>
            ))}
          </tbody></table>
        </>
      )}
    </div>
  );
}

function UnitView({ unit, meta, onClose, onSaved }: { unit: Unit; meta: any; onClose: () => void; onSaved: () => void }) {
  const [status, setStatus] = useState(unit[4]);
  const [note, setNote] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  useEffect(() => { setStatus(unit[4]); setMsg(null); }, [unit]);
  const save = () => post(`/api/delta/units/${encodeURIComponent(unit[0])}/status`, { status, note: note || null })
    .then(() => { setMsg("Zapisano."); onSaved(); }).catch((e) => setMsg(e.message));
  return (
    <div>
      <div className="panel-head"><div><div className="eyebrow">{unit[2]}{unit[2] === "OSP" ? (unit[3] ? " · KSRG" : " · poza KSRG") : ""}</div><h2>{unit[1]}</h2></div><button className="icon" onClick={onClose}>×</button></div>
      {meta?.sample_resources && <p className="sample-note">Dane przykładowe — wyposażenie i gotowość wygenerowane do demonstracji.</p>}
      <h4>Sprzęt</h4>
      <table className="table small"><tbody>
        {Object.entries(unit[7]).map(([t, n]) => <tr key={t}><td>{t}</td><td>{meta?.equipment?.[t]}</td><td>{n}</td></tr>)}
      </tbody></table>
      <h4>Gotowość</h4>
      <div className="form-row">
        <select value={status} onChange={(e) => setStatus(e.target.value)} disabled={STATIC}>
          {(meta?.unit_status || []).map((s: string) => <option key={s}>{s}</option>)}
        </select>
        <input placeholder="uwaga (np. zastęp w akcji do 18:00)" value={note} onChange={(e) => setNote(e.target.value)} disabled={STATIC} />
        <button className="btn" onClick={save} disabled={STATIC}>Zapisz</button>
      </div>
      {STATIC && <p className="muted small">Wersja demonstracyjna jest tylko do odczytu.</p>}
      {msg && <p className="small">{msg}</p>}
    </div>
  );
}

function Forces({ summary, sample, onOpen }: { summary: any; sample: boolean; onOpen: () => void }) {
  if (!summary) return null;
  return (
    <section>
      <h3>Siły i środki</h3>
      {sample && <p className="sample-note">Rejestr zawiera <b>dane przykładowe</b> — bilans sprzętu i przesunięcia są poglądowe do czasu zasilenia danymi KW/KM PSP.</p>}
      <table className="table small"><tbody>
        {summary.units.map((u: any) => <tr key={u.kind}><td>{u.kind}</td><td>{fmt(u.ready)} / {fmt(u.units)} gotowe</td></tr>)}
      </tbody></table>
      <table className="table small"><thead><tr><th>sprzęt</th><th>gotowy</th><th>razem</th></tr></thead><tbody>
        {summary.equipment.map((e: any) => <tr key={e.type} title={summary.labels[e.type]}><td>{e.type}</td><td>{fmt(e.ready)}</td><td>{fmt(e.n)}</td></tr>)}
      </tbody></table>
      <button className="btn" style={{ marginTop: 8 }} onClick={onOpen}>Rejestr sił i środków…</button>
    </section>
  );
}

// ------------------------------------------------------------------ rejestr
function Registry({ meta, units, onClose, onChanged }: { meta: any; units: Unit[]; onClose: () => void; onChanged: () => void }) {
  const [filter, setFilter] = useState("");
  const [kind, setKind] = useState("PSP");
  const [edit, setEdit] = useState<any>(null);
  const [csv, setCsv] = useState("");
  const [res, setRes] = useState<any>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const rows = useMemo(() => units.filter((u) => (!kind || u[2] === kind) && (!filter || u[1].toLowerCase().includes(filter.toLowerCase()))), [units, filter, kind]);
  const eqTypes = Object.keys(meta?.equipment || {});

  const save = () => send("PUT", `/api/delta/units/${encodeURIComponent(edit.id)}`, edit)
    .then(() => { setMsg("Zapisano jednostkę."); setEdit(null); onChanged(); }).catch((e) => setMsg(e.message));
  const remove = (id: string) => send("DELETE", `/api/delta/units/${encodeURIComponent(id)}`)
    .then(() => { setMsg("Usunięto."); onChanged(); }).catch((e) => setMsg(e.message));
  const importCsv = () => fetch("/api/delta/units/import", { method: "POST", headers: { "Content-Type": "text/csv" }, body: csv })
    .then(async (r) => { const j = await r.json(); if (!r.ok) throw new Error(j.detail || r.status); setRes(j); onChanged(); })
    .catch((e) => setRes({ imported: 0, errors: [{ line: "-", error: String(e.message || e) }] }));

  return (
    <div className="modal-bg" onClick={onClose}>
      <div className="modal" onClick={(e) => e.stopPropagation()}>
        <div className="panel-head"><div><div className="eyebrow">Delta</div><h2>Rejestr sił i środków</h2></div><button className="icon" onClick={onClose}>×</button></div>
        {meta?.sample_resources && <p className="sample-note">Rejestr zawiera dane przykładowe (oznaczone w bazie jako <code>sample</code>). Import CSV lub edycja zastępuje je danymi rzeczywistymi.</p>}
        {STATIC && <p className="muted small">Wersja demonstracyjna jest tylko do odczytu — edycja i import działają w instalacji z bazą danych.</p>}
        <div className="modal-cols">
          <div>
            <div className="form-row">
              <input placeholder="Szukaj jednostki…" value={filter} onChange={(e) => setFilter(e.target.value)} />
              <select value={kind} onChange={(e) => setKind(e.target.value)}><option value="PSP">PSP</option><option value="OSP">OSP</option><option value="">wszystkie</option></select>
              <button className="btn" disabled={STATIC} onClick={() => setEdit({ id: "", name: "", kind: "PSP", lat: 52, lon: 19, ksrg: true, staff_ready: null, status: "gotowa", equipment: {} })}>+ Nowa</button>
            </div>
            <div className="small muted">{fmt(rows.length)} jednostek{rows.length > 200 ? " (pokazano 200)" : ""}</div>
            <div className="reg-table">
              <table className="table small"><thead><tr><th>nazwa</th><th>status</th><th>sprzęt</th><th /></tr></thead><tbody>
                {rows.slice(0, 200).map((u) => (
                  <tr key={u[0]}>
                    <td>{u[1]}<div className="muted">{u[2]}{u[3] ? " · KSRG" : ""}</div></td>
                    <td><i className={`st st-${STATUS_CLASS[u[4]]}`} /> {u[4]}</td>
                    <td className="muted">{Object.entries(u[7]).map(([t, n]) => `${t}×${n}`).join(" ")}</td>
                    <td><button className="link" disabled={STATIC} onClick={() => setEdit({ id: u[0], name: u[1], kind: u[2], ksrg: u[3], status: u[4], lat: u[5], lon: u[6], staff_ready: null, equipment: { ...u[7] } })}>edytuj</button>
                      <button className="link" disabled={STATIC} onClick={() => remove(u[0])}>usuń</button></td>
                  </tr>
                ))}
              </tbody></table>
            </div>
          </div>
          <div>
            {edit ? (
              <div className="unit-form">
                <h4>{edit.id ? "Edycja jednostki" : "Nowa jednostka"}</h4>
                <label>Identyfikator<input value={edit.id} onChange={(e) => setEdit({ ...edit, id: e.target.value })} /></label>
                <label>Nazwa<input value={edit.name} onChange={(e) => setEdit({ ...edit, name: e.target.value })} /></label>
                <div className="form-row">
                  <label>Rodzaj<select value={edit.kind} onChange={(e) => setEdit({ ...edit, kind: e.target.value })}><option>PSP</option><option>OSP</option><option>inna</option></select></label>
                  <label>Status<select value={edit.status} onChange={(e) => setEdit({ ...edit, status: e.target.value })}>{(meta?.unit_status || []).map((s: string) => <option key={s}>{s}</option>)}</select></label>
                  <label className="toggle"><input type="checkbox" checked={edit.ksrg} onChange={() => setEdit({ ...edit, ksrg: !edit.ksrg })} /><span>KSRG</span></label>
                </div>
                <div className="form-row">
                  <label>Szer.<input type="number" step="0.0001" value={edit.lat} onChange={(e) => setEdit({ ...edit, lat: +e.target.value })} /></label>
                  <label>Dł.<input type="number" step="0.0001" value={edit.lon} onChange={(e) => setEdit({ ...edit, lon: +e.target.value })} /></label>
                </div>
                <div className="eq-grid">
                  {eqTypes.map((t) => (
                    <label key={t} title={meta.equipment[t]}>{t}<input type="number" min={0} value={edit.equipment[t] ?? 0}
                      onChange={(e) => setEdit({ ...edit, equipment: { ...edit.equipment, [t]: +e.target.value } })} /></label>
                  ))}
                </div>
                <div className="form-row"><button className="btn primary" onClick={save} disabled={STATIC || !edit.id || !edit.name}>Zapisz</button><button className="btn" onClick={() => setEdit(null)}>Anuluj</button></div>
              </div>
            ) : (
              <div>
                <h4>Import CSV</h4>
                <p className="small muted">Kolumny: <code>{(meta?.csv_columns || ["id", "name", "kind", "lat", "lon", "ksrg", "staff_ready", "status", ...eqTypes]).join(",")}</code>. Separator „,” lub „;”, przecinek dziesiętny dozwolony.</p>
                <input type="file" accept=".csv,text/csv" disabled={STATIC} onChange={(e) => e.target.files?.[0]?.text().then(setCsv)} />
                <textarea rows={8} placeholder={"id;name;kind;lat;lon;ksrg;status;GBA;GCBA\njrg-1-wawa;JRG 1 Warszawa;PSP;52,2297;21,0122;1;gotowa;2;1"} value={csv} onChange={(e) => setCsv(e.target.value)} disabled={STATIC} />
                <button className="btn primary" disabled={STATIC || !csv.trim()} onClick={importCsv}>Importuj</button>
                {res && (
                  <div className="small" style={{ marginTop: 8 }}>
                    Zaimportowano: <b>{res.imported}</b>{res.errors.length ? `, błędy: ${res.errors.length}` : ""}
                    <ul>{res.errors.map((er: any, i: number) => <li key={i}>wiersz {er.line}: {er.error}</li>)}</ul>
                  </div>
                )}
              </div>
            )}
            {msg && <p className="small">{msg}</p>}
          </div>
        </div>
      </div>
    </div>
  );
}
