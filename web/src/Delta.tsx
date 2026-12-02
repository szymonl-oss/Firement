import { createPortal } from "react-dom";
import React, { useEffect, useMemo, useRef, useState } from "react";
import maplibregl from "maplibre-gl";
import { MapboxOverlay } from "@deck.gl/mapbox";
import { GeoJsonLayer, ScatterplotLayer, TextLayer } from "@deck.gl/layers";
import { H3HexagonLayer } from "@deck.gl/geo-layers";
import { latLngToCell, cellToLatLng } from "h3-js";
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
const REC_STATUS = ["nowa", "przyjęta", "odrzucona", "zrealizowana"];
const LIST_LIMIT = 60;
const KIND_LABEL: Record<string, string> = { "gotowość": "gotowość", "sprzęt": "sprzęt / przesunięcie", "luka pokrycia": "luka pokrycia", "woda": "zaopatrzenie wodne", "infrastruktura": "ochrona infrastruktury" };

type Unit = [string, string, string, boolean, string, number, number, Record<string, number>];
type Sel = { type: "cell"; id: string } | { type: "unit"; id: string } | { type: "rec"; id: string } | null;

function q(path: string, params: Record<string, string | number | undefined>) {
  const s = Object.entries(params).filter(([, v]) => v !== undefined && v !== "").map(([k, v]) => `${k}=${v}`).join("&");
  return s ? `${path}?${s}` : path;
}

export default function Delta() {
  const [meta, setMeta] = useState<any>(null);
  const [mode, setMode] = useState("");            // "" | id ćwiczenia | id odtworzenia
  const [rday, setRday] = useState("");             // dzień wydania odtworzenia
  const [statusFilter, setStatusFilter] = useState("wszystkie");
  const [showAll, setShowAll] = useState(false);
  const [printing, setPrinting] = useState(false);
  const mapApi = useRef<{ snapshot: () => string | null } | null>(null);
  const [k, setK] = useState(0);
  const [nc, setNc] = useState(false);               // nowcast 0–12 h (tylko stan rzeczywisty)
  const [ncH, setNcH] = useState(0);
  const [ncMeta, setNcMeta] = useState<any>(null);
  const [hazard, setHazard] = useState<string>("all");
  const [summary, setSummary] = useState<any>(null);
  const [cells, setCells] = useState<any[]>([]);
  const [recs, setRecs] = useState<any[]>([]);
  const [warn, setWarn] = useState<any>(null);
  const [hydro, setHydro] = useState<any[]>([]);
  const [units, setUnits] = useState<Unit[]>([]);
  const [points, setPoints] = useState<any[]>([]);
  const [zones, setZones] = useState<any[]>([]);
  const [brief, setBrief] = useState<any>(null);
  const [sel, setSel] = useState<Sel>(null);
  const [tab, setTab] = useState<"recs" | "brief" | "log" | "eval">("recs");
  const [registry, setRegistry] = useState(false);
  const [zoom, setZoom] = useState(5.6);
  const [layers, setLayers] = useState({ hazards: true, warnings: true, hydro: true, isok: false, psp: true, osp: false, water: false, recs: true });
  const [err, setErr] = useState<string | null>(null);

  const reloadUnits = () => get("/api/delta/units").then(setUnits).catch(() => setUnits([]));
  useEffect(() => {
    get("/api/delta/meta").then(setMeta).catch((e) => setErr(String(e.message || e)));
    reloadUnits();
    get("/api/delta/points").then(setPoints).catch(() => setPoints([]));
    get("/api/delta/floodzones").then(setZones).catch(() => setZones([]));
  }, []);
  const replay = mode ? meta?.replays?.find((s: any) => s.id === mode) : null;
  const scenario = replay ? (rday ? `${mode}@${rday}` : "") : mode;
  useEffect(() => { if (replay && !rday) setRday(replay.days[Math.min(4, replay.days.length - 1)]); }, [replay, rday]);
  useEffect(() => {
    if (replay && !rday) return;
    const p = { scenario };
    setSel(null);
    get(q("/api/delta/summary", p)).then(setSummary).catch(() => setSummary(null));
    get(q("/api/delta/recommendations", p)).then(setRecs).catch(() => setRecs([]));
    get(q("/api/delta/warnings", p)).then(setWarn).catch(() => setWarn(null));
    get(q("/api/delta/hydro", p)).then(setHydro).catch(() => setHydro([]));
    setBrief(null);
    get(q("/api/delta/briefing", p)).then(setBrief).catch(() => setBrief(null));
  }, [scenario, meta]);
  useEffect(() => {
    const sc = meta?.scenarios?.find((s: any) => s.id === mode) || meta?.replays?.find((s: any) => s.id === mode);
    if (sc?.focus) setFocus(sc.focus);
    if (!mode) setRday("");
    if (tab === "eval" && !meta?.replays?.some((s: any) => s.id === mode)) setTab("recs");
  }, [mode, meta]);
  // link z alertu: #/delta?rec={id}
  useEffect(() => {
    const m = location.hash.match(/[?&]rec=([^&]+)/);
    if (m && recs.length) {
      const id = decodeURIComponent(m[1]);
      const r = recs.find((x) => x.id === id);
      if (r) { setSel({ type: "rec", id }); setFocus({ lat: r.lat, lon: r.lon, zoom: r.regional ? 7 : 9 }); setShowAll(true); }
    }
  }, [recs]);
  const reloadRecs = () => get(q("/api/delta/recommendations", { scenario })).then(setRecs).catch(() => {});
  useEffect(() => {
    if (replay && !rday) return;
    if (nc && !mode) { get(`/api/delta/nowcast?h=${ncH}`).then(setCells).catch(() => setCells([])); return; }
    get(q("/api/delta/hazards", { k, scenario })).then(setCells).catch(() => setCells([]));
  }, [k, scenario, nc, ncH]);
  useEffect(() => { get("/api/delta/nowcast/meta").then(setNcMeta).catch(() => setNcMeta(null)); }, []);
  useEffect(() => { if (mode) setNc(false); }, [mode]);

  const [focus, setFocus] = useState<{ lat: number; lon: number; zoom?: number } | null>(null);
  const hzRecs = useMemo(() => recs.filter((r) => hazard === "all" || r.hazard === hazard), [recs, hazard]);
  const shownRecs = useMemo(() => hzRecs.filter((r) => statusFilter === "wszystkie" || (r.status || "nowa") === statusFilter), [hzRecs, statusFilter]);
  const openCount = hzRecs.filter((r) => (r.status || "nowa") === "nowa" || r.status === "przyjęta").length;
  const days = replay && rday ? [0, 1, 2, 3].map((i) => new Date(Date.parse(rday) + i * 864e5).toISOString().slice(0, 10)) : meta?.days || [];
  const selRec = sel?.type === "rec" ? recs.find((r) => r.id === sel.id) : null;
  const selUnit = sel?.type === "unit" ? units.find((u) => u[0] === sel.id) : null;
  const exercise = mode && !replay ? meta?.scenarios?.find((s: any) => s.id === mode) : null;

  if (err) return <div className="delta-empty">Widok Delta niedostępny: {err}</div>;

  return (
    <div className="delta">
      <aside className="panel left delta-left">
        <section>
          <h3>Tryb</h3>
          <div className="seg">
            <button className={mode === "" ? "on" : ""} onClick={() => setMode("")}>Stan rzeczywisty</button>
            {(meta?.scenarios || []).map((s: any) => (
              <button key={s.id} className={mode === s.id ? "on exercise" : ""} onClick={() => setMode(s.id)} title={s.description}>
                Ćwiczenie: {s.name.split(" — ")[0]}
              </button>
            ))}
            {(meta?.replays || []).map((s: any) => (
              <button key={s.id} className={mode === s.id ? "on replay" : ""} onClick={() => setMode(s.id)} title={s.description}>
                Odtworzenie: {s.name.split(" — ")[1] || s.name}
              </button>
            ))}
          </div>
          {exercise && <p className="exercise-note"><b>ĆWICZENIE — {exercise.name}.</b> {exercise.description} Dane syntetyczne nałożone na bieżące 72 h.</p>}
          {replay && (
            <>
              <p className="exercise-note replay-note"><b>ODTWORZENIE — {replay.name.split(" — ").pop()}.</b> {replay.description}</p>
              <div className="eyebrow">dzień wydania (rano)</div>
              <input type="range" min={0} max={replay.days.length - 1} value={Math.max(0, replay.days.indexOf(rday))}
                onChange={(e) => { setRday(replay.days[+e.target.value]); setK(0); }} className="day-slider" aria-label="Dzień wydania" />
              <div className="small"><b>{rday}</b> <span className="muted">· {replay.days[0]} … {replay.days[replay.days.length - 1]}</span></div>
            </>
          )}
        </section>
        <section>
          <h3>Horyzont</h3>
          <div className="seg">
            {!mode && ncMeta?.hours?.length > 0 && (
              <button className={nc ? "on" : ""} onClick={() => setNc(true)} title="Nowcast: godzinowa prognoza ICON-D2/ICON-EU na najbliższe 12 h">0–12 h</button>
            )}
            {days.map((d: string, i: number) => (
              <button key={d} className={!nc && k === i ? "on" : ""} onClick={() => { setNc(false); setK(i); }}>{i === 0 ? (replay ? "d0" : "dziś") : `+${i * 24} h`}<small> {d.slice(5)}</small></button>
            ))}
          </div>
          {nc && ncMeta && (
            <>
              <input type="range" min={0} max={ncMeta.hours.length - 1} value={ncH} onChange={(e) => setNcH(+e.target.value)}
                className="day-slider" aria-label="Godzina prognozy" />
              <div className="small"><b>{hourLabel(ncMeta.hours[ncH])}</b> <span className="muted">· +{ncH} h · przebieg {hourLabel(ncMeta.run_at)}</span></div>
              <p className="small muted">Godzinowe porywy, burze (kod pogody, potencjał wyładowań ICON-D2, CAPE) i nawalny opad. Węzły co ~{Math.round(ncMeta.step_deg * 111)} km — wskazanie, gdzie warunki sprzyjają, nie radar.</p>
            </>
          )}
        </section>
        {nc && ncMeta && <NowcastRecs recs={ncMeta.recommendations} onPick={(r: any) => {
          const c = r.cells[0]; if (c) { const [la, lo] = cellToLatLng(c); setFocus({ lat: la, lon: lo, zoom: 8 }); }
        }} />}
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
          {([["hazards", "Poziom zagrożenia (siatka)"], ["warnings", "Ostrzeżenia IMGW"], ["hydro", "Wodowskazy IMGW"], ["isok", "Strefy zalewowe ISOK (Q 1%)"],
            ["psp", "Jednostki PSP"], ["osp", "OSP (od przybliżenia)"], ["water", "Punkty wody i lądowiska (OSM)"], ["recs", "Rekomendacje"]] as const).map(([key, label]) => (
            <label key={key} className="toggle"><input type="checkbox" checked={(layers as any)[key]} onChange={() => setLayers((l) => ({ ...l, [key]: !(l as any)[key] }))} /><span>{label}</span></label>
          ))}
          {layers.isok && <p className="small muted">Heksy: komórki ze strefą zagrożenia powodziowego Q 1% (mapy ISOK). Po dużym przybliżeniu — obrysy stref z WMS Wód Polskich: zielony Q 10%, pomarańczowy Q 1%, czerwony Q 0,2%.</p>}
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

      <DeltaMap apiRef={mapApi} cells={cells} hazard={hazard} warn={warn} hydro={hydro} units={units} points={points} zones={zones} recs={shownRecs}
        layers={layers} sel={sel} selRec={selRec} focus={focus} onZoom={setZoom} zoom={zoom}
        onSelect={(s: Sel) => { setSel(s); if (s?.type === "rec") setTab("recs"); }} />

      <aside className="panel right delta-right">
        {exercise && <div className="exercise-banner">ĆWICZENIE · {exercise.name}</div>}
        {replay && <div className="exercise-banner replay-banner">ODTWORZENIE · {replay.name.split(" — ")[1]} · wydanie {rday} · dane archiwalne, bez ostrzeżeń IMGW</div>}
        {sel?.type === "cell" && <CellView h3={sel.id} scenario={scenario} onClose={() => setSel(null)} onUnit={(id) => setSel({ type: "unit", id })} />}
        {sel?.type === "unit" && selUnit && <UnitView unit={selUnit} meta={meta} onClose={() => setSel(null)} onSaved={reloadUnits} />}
        {(!sel || sel.type === "rec") && (
          <>
            <div className="seg" style={{ marginTop: 10 }}>
              <button className={tab === "recs" ? "on" : ""} onClick={() => setTab("recs")}>Rekomendacje ({hzRecs.length})</button>
              <button className={tab === "brief" ? "on" : ""} onClick={() => setTab("brief")}>Briefing</button>
              <button className={tab === "log" ? "on" : ""} onClick={() => setTab("log")}>Dziennik</button>
              {replay && <button className={tab === "eval" ? "on" : ""} onClick={() => setTab("eval")}>Ocena</button>}
            </div>
            {tab === "eval" && replay ? <Evaluation replay={replay} onPick={(id) => { const d = replay.days; setRday(d[d.length - 1]); setTab("recs"); }} />
            : tab === "log" ? <Journal scenario={scenario} onPick={(id) => { setSel({ type: "rec", id }); setTab("recs"); setShowAll(true); }} />
            : tab === "brief" ? (
              <div className="briefing">
                <pre>{brief?.text ?? "…"}</pre>
                <p className="small muted">
                  Redakcja: {brief?.provider === "template" ? "szablon (silnik własny)" : `model językowy (${brief?.provider})`}
                  {brief?.fallback ? " — dostawca LLM niedostępny, użyto szablonu" : ""}.
                  Priorytety i działania wylicza deterministyczny silnik Delta; model językowy (jeśli włączony) tylko redaguje tekst.
                </p>
                <button className="btn" onClick={() => setPrinting(true)}>Wersja do druku / PDF…</button>
              </div>
            ) : (
              <div className="recs">
                <div className="rec-filter">
                  <select value={statusFilter} onChange={(e) => setStatusFilter(e.target.value)} aria-label="Filtr statusu">
                    {["wszystkie", ...REC_STATUS].map((x) => <option key={x}>{x}</option>)}
                  </select>
                  <span className="small muted">otwarte (nowe + przyjęte): <b>{openCount}</b></span>
                </div>
                {shownRecs.length === 0 && <p className="muted small">Brak rekomendacji dla wybranych filtrów w horyzoncie 72 h.</p>}
                {(showAll ? shownRecs : shownRecs.slice(0, LIST_LIMIT)).map((r) => (
                  <RecCard key={r.id} r={r} open={selRec?.id === r.id} onStatus={reloadRecs}
                    onClick={() => { setSel(selRec?.id === r.id ? null : { type: "rec", id: r.id }); setFocus({ lat: r.lat, lon: r.lon, zoom: r.regional ? 7 : 9 }); }} />
                ))}
                {!showAll && shownRecs.length > LIST_LIMIT && (
                  <button className="btn" onClick={() => setShowAll(true)}>Pokaż wszystkie ({shownRecs.length}) — kolejne {shownRecs.length - LIST_LIMIT} o niższym priorytecie</button>
                )}
              </div>
            )}
          </>
        )}
      </aside>

      {printing && <PrintBriefing brief={brief} recs={hzRecs.slice(0, 15)} summary={summary} label={exercise ? `ĆWICZENIE · ${exercise.name}` : replay ? `ODTWORZENIE · ${replay.name.split(" — ").pop()} · wydanie ${rday}` : null}
        issued={days[0]} map={mapApi.current?.snapshot() ?? null} onClose={() => setPrinting(false)} />}
      {registry && <Registry meta={meta} units={units} onClose={() => setRegistry(false)} onChanged={reloadUnits} />}
    </div>
  );
}

// ------------------------------------------------------------------ mapa
const ISOK_WMS = "https://wody.isok.gov.pl/wss/INSPIRE/INSPIRE_NZ_HY_MZPMRP_WMS";
function DeltaMap({ apiRef, cells, hazard, warn, hydro, units, points, zones, recs, layers, sel, selRec, focus, onSelect, onZoom, zoom }: any) {
  const ref = useRef<HTMLDivElement>(null);
  const map = useRef<maplibregl.Map | null>(null);
  const overlay = useRef<MapboxOverlay | null>(null);
  const [hover, setHover] = useState<{ x: number; y: number; html: string } | null>(null);

  useEffect(() => {
    const m = new maplibregl.Map({ container: ref.current!, style: STYLE, center: [19.3, 52.0], zoom: 5.6, attributionControl: { compact: true },
      canvasContextAttributes: { preserveDrawingBuffer: true } });
    // zrzut mapy do briefingu: podkład MapLibre + kanwa deck.gl (składane w kolejności DOM)
    apiRef.current = {
      snapshot: () => {
        const cs = Array.from(ref.current!.querySelectorAll("canvas")) as HTMLCanvasElement[];
        if (!cs.length) return null;
        const w = cs[0].width, h = cs[0].height, out = document.createElement("canvas");
        out.width = w; out.height = h;
        const ctx = out.getContext("2d")!;
        try { cs.forEach((c) => ctx.drawImage(c, 0, 0, w, h)); return out.toDataURL("image/png"); } catch { return null; }
      },
    };
    m.addControl(new maplibregl.NavigationControl({ showCompass: false }), "top-right");
    m.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "top-left");
    const ov = new MapboxOverlay({ interleaved: false, layers: [] });
    m.addControl(ov as any);
    m.on("zoomend", () => onZoom(m.getZoom()));
    // podgląd stref ISOK na żywo z WMS Wód Polskich (usługa renderuje dopiero od skali ok. 1:50 000)
    m.on("load", () => {
      m.addSource("isok", { type: "raster", tileSize: 256, minzoom: 12, attribution: "Strefy zagrożenia powodziowego: Wody Polskie / ISOK",
        tiles: [ISOK_WMS + "?SERVICE=WMS&VERSION=1.3.0&REQUEST=GetMap&LAYERS=NZ.Fluvial&STYLES=&CRS=EPSG:3857&BBOX={bbox-epsg-3857}&WIDTH=256&HEIGHT=256&FORMAT=image/png&TRANSPARENT=true"] });
      m.addLayer({ id: "isok", type: "raster", source: "isok", minzoom: 12, layout: { visibility: "none" }, paint: { "raster-opacity": 0.9 } });
    });
    map.current = m; overlay.current = ov;
    return () => m.remove();
  }, []);
  useEffect(() => {
    const m = map.current;
    const apply = () => m?.getLayer("isok") && m.setLayoutProperty("isok", "visibility", layers.isok ? "visible" : "none");
    if (m?.isStyleLoaded()) apply(); else m?.once("load", apply);
  }, [layers.isok]);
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
    if (layers.isok && zones.length) {
      L.push(new H3HexagonLayer({
        id: "isok-hex", data: zones, getHexagon: (z: any) => z[0], extruded: false, filled: true, stroked: true, pickable: true,
        getFillColor: (z: any) => [51, 140, 237, Math.min(150, 25 + z[1] * 12)], getLineColor: [51, 140, 237, 200], lineWidthMinPixels: 1,
        visible: zoom < 12,
        onHover: (i: any) => tip(i.object ? `<b>Strefa zalewowa ISOK</b><br/>Q 1%: ${fmt(i.object[1])} km² w komórce<br/>budynki w strefie: Q 10% ~${fmt(i.object[2])} · Q 1% ~${fmt(i.object[3])} · Q 0,2% ~${fmt(i.object[4])}` : null, i),
        onClick: (i: any) => i.object && onSelect({ type: "cell", id: i.object[0] }),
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
  }, [data, hazard, warn, hydro, units, points, zones, recs, layers, selRec, zoom]);
  useEffect(() => { overlay.current?.setProps({ layers: deckLayers }); }, [deckLayers]);

  return (
    <div className="map-wrap">
      <div ref={ref} className="map" />
      {hover && <div className="map-tip" style={{ left: hover.x + 12, top: hover.y + 12 }} dangerouslySetInnerHTML={{ __html: hover.html }} />}
    </div>
  );
}

// ------------------------------------------------------------------ panele
function RecCard({ r, open, onClick, onStatus }: { r: any; open: boolean; onClick: () => void; onStatus: () => void }) {
  const st = r.status || "nowa";
  return (
    <div className={`rec ${open ? "open" : ""} rs-${REC_STATUS.indexOf(st)}`} onClick={onClick}>
      <div className="rec-head">
        <span className="rank">{r.rank}</span>
        <span className={`chip rec-status rs-chip-${REC_STATUS.indexOf(st)}`} title={r.status_info ? `${r.status_info.author || "—"} · ${r.status_info.at?.slice(0, 16).replace("T", " ")}` : "bez decyzji"}>{st}</span>
        <span className={`chip lvl-chip lvl-${r.level}`}>{HZ_ICON[r.hazard]} {r.level_name}</span>
        <span className="chip">{KIND_LABEL[r.kind] ?? r.kind}</span>
        <span className="small muted">{r.date.slice(5)}</span>
      </div>
      <div className="rec-title">{r.title}</div>
      <div className="small muted">{r.area_name}{r.woj && !r.regional ? ` · ${r.woj}` : ""}
        {r.prev_status && <> · <span title="decyzja dla tej samej komendy, zagrożenia i rodzaju w poprzednim wydaniu">poprzednio ({r.prev_status.issued?.slice(5)}): {r.prev_status.status}</span></>}
      </div>
      {open && (
        <div className="rec-body" onClick={(e) => e.stopPropagation()}>
          <StatusEditor r={r} onSaved={onStatus} />
          {r.infra?.length > 0 && (
            <>
              <h4>Obiekty w strefie ({r.infra.length})</h4>
              <ul className="small infra-list">
                {r.infra.map((o: any) => (
                  <li key={o.id}><a href={`#/infra?obj=${encodeURIComponent(o.id)}`}>{o.name || o.label}</a>
                    <span className="muted"> · {o.label}{o.crit >= 3 ? " · krytyczność 3" : ""}</span></li>
                ))}
              </ul>
            </>
          )}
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
            {d.cell.flood_q1_km2 > 0 && <tr><td>strefa zalewowa ISOK</td><td>Q 1%: {fmt(d.cell.flood_q1_km2)} km²; budynki Q 10% ~{fmt(d.cell.bld_q10)} · Q 1% ~{fmt(d.cell.bld_q1)} · Q 0,2% ~{fmt(d.cell.bld_q02)}</td></tr>}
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
          {d.infra && (Object.keys(d.infra.counts).length > 0 || d.infra.lines.length > 0) && (
            <>
              <h4>Infrastruktura w komórce</h4>
              {d.infra.objects.length > 0 && (
                <ul className="small infra-list">
                  {d.infra.objects.map((o: any) => (
                    <li key={o.id}><a href={`#/infra?obj=${encodeURIComponent(o.id)}`}>{o.name || o.label}</a>
                      <span className="muted"> · {o.label}{o.isok >= 2 ? " · strefa ISOK Q 1%" : ""}</span></li>
                  ))}
                </ul>
              )}
              <p className="small muted">
                {Object.entries(d.infra.counts).map(([k, n]) => `${k}: ${n}`).join(" · ")}
                {d.infra.lines.length > 0 && <><br />{d.infra.lines.map((l: any) => `${l.label}: ${fmt(l.km)} km${l.km_q1 ? ` (${fmt(l.km_q1)} km w Q 1%)` : ""}`).join(" · ")}</>}
              </p>
            </>
          )}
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

// ------------------------------------------------------------------ pętla decyzji
function StatusEditor({ r, onSaved }: { r: any; onSaved: () => void }) {
  const [comment, setComment] = useState("");
  const [author, setAuthor] = useState(() => localStorage.getItem("delta.author") || "");
  const [log, setLog] = useState<any[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const load = () => get(`/api/delta/recommendations/${encodeURIComponent(r.id)}/log`).then(setLog).catch(() => setLog([]));
  useEffect(() => { if (!STATIC) load(); }, [r.id]);
  const save = (status: string) => {
    setErr(null);
    localStorage.setItem("delta.author", author);
    post(`/api/delta/recommendations/${encodeURIComponent(r.id)}/status`, { status, comment: comment || null, author: author || null })
      .then(() => { setComment(""); load(); onSaved(); }).catch((e) => setErr(String(e.message || e)));
  };
  return (
    <div className="status-editor">
      <h4>Decyzja</h4>
      {STATIC ? <p className="small muted">Wersja demonstracyjna jest tylko do odczytu — statusy i dziennik decyzji działają w instalacji z bazą danych.</p> : (
        <>
          <div className="status-buttons">
            {REC_STATUS.slice(1).map((x) => (
              <button key={x} className={`btn ${r.status === x ? "primary" : ""}`} onClick={() => save(x)}>{x}</button>
            ))}
          </div>
          <div className="form-row">
            <input placeholder="komentarz (opcjonalnie)" value={comment} maxLength={500} onChange={(e) => setComment(e.target.value)} />
            <input placeholder="kto (np. SK KM PSP)" value={author} maxLength={80} onChange={(e) => setAuthor(e.target.value)} style={{ maxWidth: 150 }} />
          </div>
          {err && <p className="small" style={{ color: "#dc3c3d" }}>{err}</p>}
          {log && log.length > 0 && (
            <ul className="small decision-log">
              {log.map((l, i) => <li key={i}><b>{l.status}</b> · {l.at.slice(0, 16).replace("T", " ")} · {l.author || "—"}{l.comment ? ` — ${l.comment}` : ""}</li>)}
            </ul>
          )}
        </>
      )}
    </div>
  );
}

function Journal({ scenario, onPick }: { scenario: string; onPick: (id: string) => void }) {
  const [rows, setRows] = useState<any[] | null>(null);
  useEffect(() => { get(q("/api/delta/journal", { scenario })).then(setRows).catch(() => setRows([])); }, [scenario]);
  if (STATIC) return <p className="muted small">Dziennik decyzji (kto, kiedy i dlaczego przyjął lub odrzucił rekomendację) działa w instalacji z bazą danych; wersja demonstracyjna jest tylko do odczytu.</p>;
  if (!rows) return <p className="muted small">…</p>;
  if (!rows.length) return <p className="muted small">Brak decyzji w tym trybie. Rozwiń rekomendację i wybierz: przyjęta / odrzucona / zrealizowana.</p>;
  return (
    <table className="table small journal"><thead><tr><th>kiedy</th><th>status</th><th>rekomendacja</th><th>kto</th></tr></thead><tbody>
      {rows.map((r, i) => (
        <tr key={i} className="clickable" onClick={() => onPick(r.reco_id)}>
          <td>{r.at.slice(5, 16).replace("T", " ")}</td><td><b>{r.status}</b></td>
          <td>{r.title || r.reco_id}<div className="muted">{r.area_name}{r.comment ? ` — ${r.comment}` : ""}</div></td><td>{r.author || "—"}</td>
        </tr>
      ))}
    </tbody></table>
  );
}

// ------------------------------------------------------------------ briefing do druku
function PrintBriefing({ brief, recs, summary, label, issued, map, onClose }: any) {
  useEffect(() => { document.body.classList.add("printing"); return () => document.body.classList.remove("printing"); }, []);
  const active = (summary?.hazards || []).filter((h: any) => h.max_level >= 2);
  return createPortal(
    <div className="print-wrap">
      <div className="print-toolbar no-print">
        <button className="btn primary" onClick={() => window.print()}>Drukuj / zapisz PDF</button>
        <button className="btn" onClick={onClose}>Zamknij</button>
      </div>
      <article className="print-page">
        <header>
          <div className="eyebrow">Pożoga · Delta · briefing na odprawę</div>
          <h1>Obraz sytuacji i rekomendacje — wydanie {issued}</h1>
          {label && <div className="print-label">{label}</div>}
        </header>
        {map && <figure><img src={map} alt="Mapa zagrożeń w chwili wydruku" /><figcaption>Mapa w chwili wydruku: poziom zagrożenia (rampa niskie → bardzo wysokie), obszary ostrzeżeń, jednostki, rekomendacje (numery = ranga).</figcaption></figure>}
        <section>
          <h2>Zagrożenia (72 h)</h2>
          {active.length === 0 ? <p>Brak zagrożeń na poziomie umiarkowanym lub wyższym.</p> : (
            <table><thead><tr><th>zagrożenie</th><th>najwyższy poziom</th><th>komórki ≥ umiark.</th><th>szczyt</th></tr></thead><tbody>
              {active.map((h: any) => <tr key={h.hazard}><td>{h.name}</td><td>{h.level_name}</td><td>{fmt(h.cells_2plus)}</td><td>{h.peak_date}</td></tr>)}
            </tbody></table>
          )}
        </section>
        <section>
          <h2>Rekomendacje (15 najważniejszych)</h2>
          <table><thead><tr><th>#</th><th>rekomendacja</th><th>obszar</th><th>pierwsze działanie</th><th>status</th></tr></thead><tbody>
            {recs.map((r: any) => (
              <tr key={r.id}><td>{r.rank}</td><td>{r.title}</td><td>{r.area_name}</td><td>{r.actions?.[0]}</td><td>{r.status || "nowa"}</td></tr>
            ))}
          </tbody></table>
        </section>
        <section>
          <h2>Briefing</h2>
          <pre>{brief?.text ?? "—"}</pre>
        </section>
        <footer className="small">
          Rekomendacje wylicza deterministyczny silnik Delta z jawnych progów; wspierają decyzję, nie zastępują jej.
          Źródła: IMGW-PIB, Open-Meteo, ISOK (Wody Polskie), OpenStreetMap, NASA FIRMS. Wydrukowano {new Date().toLocaleString("pl-PL")}.
        </footer>
      </article>
    </div>,
    document.body,
  );
}

// ------------------------------------------------------------------ ocena odtworzenia
function Evaluation({ replay, onPick }: { replay: any; onPick: (id: string) => void }) {
  const [d, setD] = useState<any>(null);
  const [view, setView] = useState<"chart" | "table">("chart");
  const [hover, setHover] = useState<any>(null);
  useEffect(() => { get(q("/api/delta/eval", { scenario: replay.id })).then(setD).catch(() => setD({ rows: [], summary: {} })); }, [replay.id]);
  if (!d) return <p className="muted small">…</p>;
  const s = d.summary || {};
  const rows = [...(d.rows || [])].sort((a: any, b: any) => (b.lead_days ?? -99) - (a.lead_days ?? -99));
  const ev = rows.filter((r: any) => r.outcome !== "fałszywy alarm");
  const fa = rows.filter((r: any) => r.outcome === "fałszywy alarm");
  const leads = ev.map((r: any) => r.lead_days ?? 0);
  const lo = Math.min(-1, ...leads), hi = Math.max(3, ...leads);
  const W = 300, L = 120, R = 26, bw = (W - L - R) / (hi - lo), zero = L + -lo * bw, rh = 18;
  const color = (o: string) => (o === "trafienie" ? "#0aac23" : o === "spóźnienie" ? "#fbb315" : "#dc3c3d");
  return (
    <div className="eval">
      <p className="small">Czy Delta podniosłaby zagrożenie powodziowe do poziomu <b>wysokiego</b> wcześniej, niż wodowskazy w obszarze komendy przekroczyły stan alarmowy (lub ostrzegawczy)? Liczone dzień po dniu, „rano w dniu wydania”, z danymi znanymi tego dnia.</p>
      <div className="eval-tiles">
        <div><b>{s.trafienie ?? 0}</b><span>trafienia</span></div>
        <div><b>{s["spóźnienie"] ?? 0}</b><span>spóźnienia</span></div>
        <div><b>{s.chybienie ?? 0}</b><span>chybienia</span></div>
        <div><b>{s["fałszywy alarm"] ?? 0}</b><span>fałszywe alarmy</span></div>
        <div><b>{s.mediana_wyprzedzenia_dni ?? "—"}</b><span>mediana wyprzedzenia [dni]</span></div>
      </div>
      <div className="seg" style={{ margin: "8px 0" }}>
        <button className={view === "chart" ? "on" : ""} onClick={() => setView("chart")}>Wykres</button>
        <button className={view === "table" ? "on" : ""} onClick={() => setView("table")}>Tabela</button>
      </div>
      {view === "chart" ? (
        <div className="eval-chart" onMouseLeave={() => setHover(null)}>
          <div className="small muted">Wyprzedzenie sygnału względem przekroczenia [dni] — w prawo: wcześniej. Komendy z przekroczeniem stanu ostrzegawczego lub alarmowego.</div>
          <svg width={W} height={ev.length * rh + 28} role="img" aria-label="Wyprzedzenie per komenda">
            <line x1={zero} x2={zero} y1={0} y2={ev.length * rh} stroke="#8a8f98" strokeWidth={1} />
            {[lo, 0, hi].map((t) => <text key={t} x={zero + t * bw} y={ev.length * rh + 14} fontSize={10} fill="#a0a4ab" textAnchor="middle">{t > 0 ? `+${t}` : t}</text>)}
            {ev.map((r: any, i: number) => {
              const lead = r.lead_days ?? 0, y = i * rh;
              const x0 = lead >= 0 ? zero : zero + lead * bw, w = Math.max(2, Math.abs(lead) * bw);
              return (
                <g key={r.area_id} onMouseEnter={() => setHover({ r, y })}>
                  <rect x={0} y={y} width={W} height={rh} fill="transparent" />
                  <text x={L - 6} y={y + 12} fontSize={10.5} fill="#e6e6e6" textAnchor="end">{r.area_name.replace(/Komenda (Powiatowa|Miejska) Państwowej Straży Pożarnej w /, "")}</text>
                  {r.outcome === "chybienie"
                    ? <text x={zero + 4} y={y + 12} fontSize={10} fill="#dc3c3d">brak sygnału</text>
                    : <rect x={x0} y={y + 3} width={w} height={rh - 6} rx={3} fill={color(r.outcome)} />}
                  {r.outcome !== "chybienie" && <text x={lead >= 0 ? x0 + w + 4 : x0 - 4} y={y + 12} fontSize={10} fill="#e6e6e6" textAnchor={lead >= 0 ? "start" : "end"}>{lead > 0 ? `+${lead}` : lead}</text>}
                </g>
              );
            })}
          </svg>
          <div className="lg-row small"><span><i className="st st-good" />trafienie</span><span><i className="st st-warning" />spóźnienie</span><span><i className="st st-critical" />chybienie</span></div>
          {hover && (
            <div className="eval-tip small">
              <b>{hover.r.area_name}</b><br />
              {hover.r.outcome}{hover.r.lead_days != null ? ` · wyprzedzenie ${hover.r.lead_days} d` : ""}<br />
              pierwszy sygnał: {hover.r.first_signal ?? "—"} · stan ostrzegawczy: {hover.r.obs_warn ?? "—"} · alarmowy: {hover.r.obs_alarm ?? "—"}<br />
              {(hover.r.stations || []).map((st: any) => `${st.name} (${st.river}) max ${fmt(st.max_cm)} cm`).join("; ")}
            </div>
          )}
        </div>
      ) : (
        <table className="table small"><thead><tr><th>komenda</th><th>sygnał</th><th>ostrz.</th><th>alarm.</th><th>wynik</th><th>d</th></tr></thead><tbody>
          {rows.map((r: any) => <tr key={r.area_id}><td>{r.area_name.replace(/Komenda (Powiatowa|Miejska) Państwowej Straży Pożarnej w /, "KP ")}</td><td>{r.first_signal?.slice(5) ?? "—"}</td><td>{r.obs_warn?.slice(5) ?? "—"}</td><td>{r.obs_alarm?.slice(5) ?? "—"}</td><td>{r.outcome}</td><td>{r.lead_days ?? "—"}</td></tr>)}
        </tbody></table>
      )}
      {fa.length > 0 && <p className="small muted">Fałszywe alarmy (sygnał ≥ wysokie, bez przekroczenia nawet stanu ostrzegawczego na wodowskazach komendy): {fa.map((r: any) => r.area_name.replace(/Komenda (Powiatowa|Miejska) Państwowej Straży Pożarnej w /, "KP ")).join(", ")}.</p>}
      <Backtest rows={d.backtest || []} />
      <p className="small muted">Ograniczenia: średnie dobowe stany wód (kulminacje chwilowe wyższe), bieżące stany ostrzegawcze/alarmowe, brak archiwalnych ostrzeżeń IMGW (rzeczywisty system miałby je wcześniej), komendy bez wodowskazów z ustalonymi stanami są nieweryfikowalne.</p>
    </div>
  );
}

function Backtest({ rows }: { rows: any[] }) {
  if (!rows.length) return null;
  const VAR: Record<string, string> = { gust_max: "porywy", precip: "opad dobowy", tmin: "Tmin (mróz)", snow: "śnieg", tmax: "Tmax (upał)" };
  const p = (x: number | null) => (x == null ? "—" : `${Math.round(x * 100)}%`);
  return (
    <>
      <h4>Backtest progów ({rows[0]?.period})</h4>
      <p className="small muted">Prognoza z wyprzedzeniem 1–3 dni vs reanaliza ERA5 w tych samych punktach. POD — jaki odsetek zdarzeń prognoza wychwyciła; FAR — jaki odsetek sygnałów był fałszywy; CSI — łączna trafność.</p>
      <table className="table small"><thead><tr><th>zjawisko</th><th>próg</th><th>wyprz.</th><th>zdarzeń</th><th>POD</th><th>FAR</th><th>CSI</th></tr></thead><tbody>
        {rows.filter((r) => r.events > 0 || r.hits + r.false_alarms > 0).map((r) => (
          <tr key={`${r.variable}${r.lead}${r.level}`}><td>{VAR[r.variable] ?? r.variable}</td><td>{r.level === 2 ? "≥ umiark." : "≥ wysokie"} ({fmt(r.threshold)})</td><td>{r.lead} d</td><td>{fmt(r.events)}</td><td>{p(r.pod)}</td><td>{p(r.far)}</td><td>{p(r.csi)}</td></tr>
        ))}
      </tbody></table>
    </>
  );
}

// ------------------------------------------------------------------ nowcast 0–12 h
function hourLabel(iso: string | null) {
  if (!iso) return "—";
  return new Date(iso).toLocaleString("pl-PL", { weekday: "short", hour: "2-digit", minute: "2-digit", timeZone: "Europe/Warsaw" });
}

function NowcastRecs({ recs, onPick }: { recs: any[]; onPick: (r: any) => void }) {
  return (
    <section>
      <h3>Najbliższe godziny</h3>
      {!recs?.length ? <p className="small muted">Brak zagrożeń na poziomie wysokim w najbliższych 12 h.</p> : recs.slice(0, 12).map((r) => (
        <div key={r.id} className="rec" onClick={() => onPick(r)}>
          <div className="rec-head"><span className="rank">{r.rank}</span><span className={`chip lvl-chip lvl-${r.level}`}>{HZ_ICON[r.hazard]} {r.hazard_name} — {r.level_name}</span></div>
          <div className="small"><b>{r.area_name}</b> · od {hourLabel(r.first)}, szczyt {hourLabel(r.peak)} · {r.n_cells} kom.</div>
          <div className="small muted">{r.reasons.join("; ")}</div>
          <div className="small">→ {r.actions[0]}</div>
        </div>
      ))}
    </section>
  );
}
