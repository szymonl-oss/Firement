import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { get, STATIC, fmt } from "../api";
import { ExerciseStart } from "../live/player";
import { useApp, modeInfo } from "../context";
import { LevelDot } from "../ui";
import { PrintBriefing } from "../RecCard";
import { Registry, q } from "../Delta";
import type { Kind } from "../Infra";
import TimeBar from "../TimeBar";
import Meldunek from "../Meldunek";
import SituationMap, { type MapApi } from "./SituationMap";
import LayerPanel from "./LayerPanel";
import Inspector from "./Inspector";
import { useProfile, PROFILES } from "../profile";
import { loadLayers, saveLayers, PRESETS, presetOf, useMinLevel, setMinLevel } from "./catalog";
import { HZ_SHORT } from "../ui";
import { useHazardData, buildHazards, buildRecs } from "./layers/hazards";
import { useFireData, buildFires, buildFiresUnder } from "./layers/fires";
import { useForceData, buildForces } from "./layers/forces";
import { useInfraData, useInfraLayers, buildHotInfra, useBigAreas, buildBigAreas, splitBig } from "./layers/infra";
import { useObjectsPsp, buildObjectsPsp, filterRows, inView, OBJ_CATS, OBJ_MIN_ZOOM } from "./layers/objectsPsp";
import { MapLegend, useSourceStatus, isStale, type LegendRow } from "./Legend";
import { BaseBar, buildOverlay, type Overlay } from "./Place";
import { CADASTRE, useBasemap } from "./basemap";
import { LEVEL_NAMES } from "../ui";
import { useRadar, buildRadar } from "./layers/radar";
import { useAirq, buildAirq, airqAgeH, hhmm as aqTime } from "./layers/airq";
import { useAircraft, buildAircraft, acKind, AC_MIN_ZOOM } from "./layers/aircraft";
import { useOutages, buildOutages, critInside, isNow as outNow } from "./layers/outages";
import { useSnow, buildSnow, hallsAtRisk, SNOW_HIGH } from "./layers/snow";
import { useObserved, buildObserved } from "./layers/observed";
import { useRadarAccum, buildRadarAccum, hhmm, calText } from "./layers/radar24";
import type { Selection, Focus } from "./types";
import { useLive } from "../live/store";
import { buildCalls, buildCoverage, buildDrawing, buildLive, buildTactical } from "../live/layer";
import type { Geom } from "../live/store";
import Kdr from "../live/Kdr";
import PlanReport from "../plan/PlanReport";
import { buildPlan } from "../plan/planLayer";
import { parsePlanId, loadPlan, bboxFocus } from "../plan/planApi";
import DepartureCard from "../wyjazd/DepartureCard";
import { buildDeparture, departureRoute, withRoute, type Departure } from "../wyjazd/card";
import { buildDepartureLayer } from "../wyjazd/layer";

export type External = { sel?: Selection; focus?: Focus; n: number } | null;

/** Jedna scalona mapa sytuacyjna: zagrożenia, pożary i infrastruktura naraz. Warstwy zapamiętane w przeglądarce;
 *  prawy panel zbiera listy (zadania, ostrzeżenia, pożary, zagrożone obiekty, siły, briefing, dziennik). */
/** Tryb akcji: warstwy dobrane do rodzaju zdarzenia (drogowe → szpitale i lądowiska, chemiczne → obiekty wrażliwe,
 *  woda / lód i powódź → obrysy wód i punkty wody, pożar → punkty wody i OSP). Jednostki PSP — przy każdym zdarzeniu
 *  (domyślny widok ich nie rysuje: tysiące kropek zasłaniały mapę). */
const ACTION_LAYERS: Record<string, string[]> = {
  mz_drogowe: ["psp", "infra:szpital", "infra:pogotowie", "water_pts"],
  budowlane: ["psp", "infra:szpital", "infra:pogotowie", "water_pts"],
  chemiczne: ["psp", "hotinfra", "infra:szkola", "infra:przedszkole", "infra:dps", "infra:szpital", "bigareas"],
  cbrne: ["psp", "infra:szkola", "infra:przedszkole", "infra:dps", "infra:szpital"],
  co_gaz: ["psp", "infra:szkola", "infra:przedszkole", "infra:dps"],
  woda_lod: ["psp", "bigareas", "water_pts", "hydro"],
  podtopienie: ["psp", "bigareas", "hydro", "isok"],
  pozar_budynku: ["psp", "water_pts", "osp"],
  pozar_lasu: ["psp", "water_pts", "osp", "hotspots"],
  poszukiwania: ["psp", "osp", "bigareas"],
  wichura: ["psp", "osp"],
  inne: ["psp"],
};

export default function MapWorkspace({ ext }: { ext: External }) {
  const { area, areaId, scenario, mode, deltaMeta, params, extra, time, setTime, go, fireReplay, rday } = useApp();
  const live = useLive();
  const prof = useProfile();
  const profLayers = (PRESETS.find((p) => p.id === PROFILES[prof.id].preset) ?? PRESETS[0]).layers;
  const [onSaved, setOnRaw] = useState<Set<string>>(() => loadLayers(profLayers));
  const setOn = (f: (s: Set<string>) => Set<string>) => setOnRaw((s) => { const n = f(s); saveLayers(n); return n; });
  const toggle = (ids: string[], v: boolean) => setOn((s) => { const n = new Set(s); ids.forEach((i) => (v ? n.add(i) : n.delete(i))); return n; });
  const setBounds = (b: string) => setOn((s) => { const n = new Set([...s].filter((x) => !x.startsWith("bounds:"))); if (b !== "none") n.add(`bounds:${b}`); return n; });
  const reset = () => { setOn(() => new Set(profLayers)); setHazard("all"); };   // „domyślne” = preset profilu widoku
  const applyPreset = (id: string) => {
    const p = PRESETS.find((x) => x.id === id)!;
    setOn((s) => new Set([...p.layers, ...[...s].filter((x) => x.startsWith("bounds:"))]));
    setHazard(p.hazard);
  };
  const minLevel = useMinLevel();
  const addInfra = (k: string) => setOn((s) => (s.has(`infra:${k}`) ? s : new Set([...s, `infra:${k}`])));

  const [sel, setSel] = useState<Selection>(null);
  const [overlay, setOverlay] = useState<Overlay>(null);
  const bm = useBasemap();
  const startDrawRef = useRef<((type: any, cb: any, label?: string) => () => void) | null>(null);
  // tryb akcji: otwarta karta zdarzenia dokłada (bez zapisu) warstwy istotne dla rodzaju zdarzenia; zamknięcie przywraca
  const [actionOff, setActionOff] = useState(false);
  const actInc = sel?.type === "op" ? live.incidents.find((i) => String(i.id) === sel.id) : undefined;
  const actExtra = actInc && !actionOff ? (ACTION_LAYERS[actInc.kind] ?? []).filter((l) => !onSaved.has(l)) : [];
  const on = useMemo(() => (actExtra.length ? new Set([...onSaved, ...actExtra]) : onSaved), [onSaved, actExtra.join(",")]);
  useEffect(() => setActionOff(false), [actInc?.id]);
  const [focus, setFocus] = useState<Focus>(null);
  const [zoom, setZoom] = useState(5.6);
  const [hazard, setHazard] = useState(params.get("hz") || "all");
  const [windowDays, setWindowDays] = useState(7);
  const [spread, setSpread] = useState<any>(null);
  const [burned, setBurned] = useState<any>(null);
  const [onlyQ1, setOnlyQ1] = useState(false);
  const [onlyHot, setOnlyHot] = useState(false);
  const [whole, setWhole] = useState(false);
  const [panel, setPanel] = useState(params.get("panel") || "decide");   // pierwsza: „Do decyzji” (gotowe wnioski)
  useEffect(() => { const v = params.get("panel"); if (v) { setPanel(v); setWhole(false); } }, [location.hash]);   // nawigacja z linku: zakładka i zakres obszaru od nowa
  const [registry, setRegistry] = useState(params.get("rejestr") === "1");
  const [printing, setPrinting] = useState(false);
  const [report, setReport] = useState<string | null | false>(false);
  // panele: mapa na pierwszym planie — warstwy domyślnie zwinięte (wybór zapamiętany), panel boczny otwiera się sam,
  // gdy ma treść (zaznaczenie, akcje, zgłoszenia, zadania); poniżej 1500 px najwyżej jeden panel naraz
  const [leftOpen, setLeftRaw] = useState(() => window.innerWidth > 760 && localStorage.getItem("pozoga.leftOpen") === "1");
  const [rightOpen, setRightRaw] = useState(false);
  const rightTouched = useRef(false);
  const narrow = () => window.innerWidth < 1500;
  const setLeftOpen = (v: boolean) => { setLeftRaw(v); try { localStorage.setItem("pozoga.leftOpen", v ? "1" : "0"); } catch { /* */ } if (v && narrow()) setRightRaw(false); };
  const setRightOpen = (v: boolean, auto = false) => { if (!auto) rightTouched.current = true; setRightRaw(v); if (v && narrow()) setLeftRaw(false); };
  const mapApi = useRef<MapApi | null>(null);
  const tipRef = useRef<HTMLDivElement>(null);
  const picking = useRef(false);
  const [pickingPoint, setPickingPoint] = useState<string | false>(false);
  useEffect(() => {   // wskazanie punktu na mapie (nowe zgłoszenie): jedno kliknięcie, kursor celownika
    live.setPickPoint((cb, label) => {
      const m = mapApi.current?.map();
      if (!m) return () => {};
      const end = () => { m.getCanvas().style.cursor = ""; setPickingPoint(false); setTimeout(() => { picking.current = false; }, 0); };
      const h = (e: any) => { end(); cb(e.lngLat.lat, e.lngLat.lng); };
      picking.current = true; setPickingPoint(label || "Kliknij na mapie miejsce zdarzenia."); setRightOpen(true);
      m.getCanvas().style.cursor = "crosshair";
      m.once("click", h);
      return () => { m.off("click", h); end(); };
    });
    return () => live.setPickPoint(null);
  }, []);   // eslint-disable-line react-hooks/exhaustive-deps
  // rysowanie na mapie taktycznej: klik — wierzchołek, Enter / dwuklik — koniec, Backspace — cofnij, Esc — anuluj
  type Draw = { type: "Point" | "LineString" | "Polygon"; pts: [number, number][]; label: string; cb: (g: Geom) => void };
  const [draw, setDraw] = useState<Draw | null>(null);
  const drawRef = useRef<Draw | null>(null);
  const drawEnd = useRef<(() => void) | null>(null);
  const finishDraw = (ok: boolean) => {
    const d = drawRef.current;
    if (!d) return;
    const pts = d.pts.filter((p, i) => i === 0 || Math.abs(p[0] - d.pts[i - 1][0]) > 1e-7 || Math.abs(p[1] - d.pts[i - 1][1]) > 1e-7);
    if (ok && d.type !== "Point" && pts.length < (d.type === "Polygon" ? 3 : 2)) return;
    drawEnd.current?.();
    drawRef.current = null; setDraw(null);
    if (ok) d.cb(d.type === "Polygon" ? { type: "Polygon", coordinates: [[...pts, pts[0]]] } : d.type === "LineString"
      ? { type: "LineString", coordinates: pts } : { type: "Point", coordinates: pts[0] });
  };
  useEffect(() => {
    const start = (type: any, cb: any, label?: string) => {
      const m = mapApi.current?.map();
      if (!m) return () => {};
      drawEnd.current?.();
      const d: Draw = { type, pts: [], label: label || "Rysuj na mapie", cb };
      drawRef.current = d; setDraw({ ...d }); setRightOpen(true);
      picking.current = true;
      m.getCanvas().style.cursor = "crosshair";
      m.doubleClickZoom.disable();
      const click = (e: any) => {
        const cur = drawRef.current;
        if (!cur) return;
        cur.pts = [...cur.pts, [e.lngLat.lng, e.lngLat.lat]];
        setDraw({ ...cur });
        if (cur.type === "Point") finishDraw(true);
      };
      const dbl = () => finishDraw(true);
      m.on("click", click); m.on("dblclick", dbl);
      const end = () => {
        m.off("click", click); m.off("dblclick", dbl);
        m.getCanvas().style.cursor = ""; setTimeout(() => { m.doubleClickZoom.enable(); picking.current = false; }, 0);
        drawEnd.current = null;
      };
      drawEnd.current = end;
      return () => { drawRef.current = null; setDraw(null); end(); };
    };
    startDrawRef.current = start;
    live.setPickShape(start);
    const key = (e: KeyboardEvent) => {
      if (!drawRef.current || (e.target as HTMLElement)?.tagName === "INPUT" || (e.target as HTMLElement)?.tagName === "TEXTAREA") return;
      if (e.key === "Enter") { e.preventDefault(); finishDraw(true); }
      else if (e.key === "Escape") { e.preventDefault(); finishDraw(false); }
      else if (e.key === "Backspace") { e.preventDefault(); const c = drawRef.current; c.pts = c.pts.slice(0, -1); setDraw({ ...c }); }
    };
    window.addEventListener("keydown", key);
    return () => { live.setPickShape(null); window.removeEventListener("keydown", key); drawEnd.current?.(); };
  }, []);   // eslint-disable-line react-hooks/exhaustive-deps
  const openLive = live.incidents.filter((i) => i.status !== "zakończone");
  const newCalls = live.calls.filter((c) => c.status === "nowe");
  const pendingAi = live.proposals.filter((x) => x.status === "oczekuje").length;
  // asystent: prośba z karty zdarzenia albo Ctrl+J — zakładka „Asystent” z kontekstem zdarzenia
  useEffect(() => { if (live.askAi) { setSel(null); setPanel("ai"); setRightOpen(true); } }, [live.askAi?.n]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!live.available) return;
    const h = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "j") { e.preventDefault(); live.openAi(sel?.type === "op" ? +sel.id : null); }
    };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [live.available, live.openAi, sel]);

  const replay = mode ? deltaMeta?.replays?.find((s: any) => s.id === mode) : null;
  const ready = !(replay && !rday);
  const scope = areaId !== "pl" && !whole ? areaId : undefined;
  const boundsLevel = [...on].find((x) => x.startsWith("bounds:"))?.slice(7) ?? "none";

  const plural = (n: number, one: string, few: string, many: string) =>
  n === 1 ? one : [2, 3, 4].includes(n % 10) && ![12, 13, 14].includes(n % 100) ? few : many;

  // ------------------------------------------------------------------ dane
  const hz = useHazardData(on, time, scenario, ready, { summary: true, warn: true });
  const fires = useFireData(on, time, windowDays, sel, boundsLevel);
  const forces = useForceData(on, true);
  const [infraMeta, setInfraMeta] = useState<{ kinds: Kind[]; sectors: string[]; source?: string } | null>(null);
  useEffect(() => { get("/api/infra/meta").then(setInfraMeta).catch(() => setInfraMeta({ kinds: [], sectors: [] })); }, []);
  const kinds = useMemo(() => Object.fromEntries((infraMeta?.kinds || []).map((k) => [k.id, k])), [infraMeta]);
  const infraData = useInfraData(on, kinds);

  const [recs, setRecs] = useState<any[]>([]);
  const wantRecs = true;
  const reloadRecs = () => get(q("/api/delta/recommendations", { scenario, scope })).then(setRecs).catch(() => setRecs([]));
  useEffect(() => {
    if (!ready || !wantRecs) return;
    let live = true;
    get(q("/api/delta/recommendations", { scenario, scope })).then((r) => live && setRecs(r)).catch(() => live && setRecs([]));
    return () => { live = false; };
  }, [scenario, scope, ready, wantRecs]);
  const [brief, setBrief] = useState<any>(null);
  const [briefWanted, setBriefWanted] = useState(false);
  useEffect(() => {
    if (!ready || !briefWanted) return;
    setBrief(null);
    get(q("/api/delta/briefing", { scenario, scope })).then(setBrief).catch(() => setBrief(null));
  }, [scenario, scope, ready, briefWanted]);
  const [hot, setHot] = useState<any[]>([]);
  const wantHot = true;
  useEffect(() => {
    if (!ready || !wantHot) return;
    get(q("/api/infra/exposure", { scope, scenario: scenario ? encodeURIComponent(scenario) : undefined })).then(setHot).catch(() => setHot([]));
  }, [scope, scenario, ready, wantHot]);
  const hotIds = useMemo(() => new Set(hot.map((h) => h.id)), [hot]);
  const [ncMeta, setNcMeta] = useState<any>(null);
  useEffect(() => { get("/api/delta/nowcast/meta").then(setNcMeta).catch(() => setNcMeta(null)); }, []);
  const [ensInfo, setEnsInfo] = useState<any>(null);   // prognoza zespołowa pobrana? (notka warstwy P)
  useEffect(() => { get("/api/delta/quality").then((x: any) => setEnsInfo(x?.ensemble ?? null)).catch(() => setEnsInfo(null)); }, []);
  const [alerts, setAlerts] = useState<any[]>([]);
  const [danger, setDanger] = useState<any[]>([]);
  useEffect(() => {
    if (!time.ready) return;
    let live = true;
    get(`/api/alerts?day=${time.incEnd}`).then((a) => live && setAlerts(a)).catch(() => live && setAlerts([]));
    get(`/api/forest_danger?day=${time.fireDay}`).then((d) => live && setDanger(d)).catch(() => live && setDanger([]));
    return () => { live = false; };
  }, [time.incEnd, time.fireDay, time.ready]);
  const [status, setStatus] = useState<any>(null);
  useEffect(() => {
    if (!ready) return;
    let live = true;
    setStatus(null);
    get(q(`/api/area/${areaId}`, { scenario: scenario ? encodeURIComponent(scenario) : undefined }))
      .then((d) => live && d.area.id === areaId && setStatus(d)).catch(() => live && setStatus(null));
    return () => { live = false; };
  }, [areaId, scenario, ready]);

  // ------------------------------------------------------------------ linki, tryb, zaznaczenie z zewnątrz
  useEffect(() => { setWhole(false); }, [areaId]);
  useEffect(() => { const h = params.get("hz"); if (h) setHazard(h); }, [params.get("hz")]);
  useEffect(() => {   // stary link „nowcast” → oś czasu na najbliższe godziny
    if (params.get("nc") === "1") go("mapa", { keepParams: true, params: { nc: undefined, t: mode ? undefined : "h0" } });
  }, [params.get("nc")]);
  useEffect(() => { if (params.get("rejestr") === "1") setRegistry(true); }, [params.get("rejestr")]);
  // wyspa poleceń (agent/actions.ts): warstwy, preset, przybliżenie — wykonane od razu, z funkcją „Cofnij” w detail.undo
  const agentRef = useRef<(d: any) => void>(() => undefined);
  agentRef.current = (d: any) => {
    if (d.type === "layers") {
      const before = new Set(onSaved);
      toggle(d.ids, d.on);
      d.undo = () => setOn(() => before);
    } else if (d.type === "preset") {
      const before = new Set(onSaved), hz = hazard;
      applyPreset(d.id);
      d.undo = () => { setOn(() => before); setHazard(hz); };
    } else if (d.type === "zoom") {
      const m = mapApi.current?.map();
      if (!m) return;
      const z = m.getZoom();
      m.easeTo({ zoom: z + 1.5 * d.dir, duration: 400 });
      d.undo = () => mapApi.current?.map()?.easeTo({ zoom: z, duration: 400 });
    } else return;
    d.done = true;
  };
  useEffect(() => {
    const f = (e: Event) => agentRef.current((e as CustomEvent).detail);
    window.addEventListener("pozoga:agent", f);
    return () => window.removeEventListener("pozoga:agent", f);
  }, []);

  const recParam = params.get("rec");
  useEffect(() => {   // link z alertu: ?rec={id} — spoza obszaru: lista całego kraju
    if (!recParam || !recs.length) return;
    const r = recs.find((x) => x.id === recParam);
    if (r) { setSel({ type: "rec", id: recParam }); setPanel("recs"); setFocus({ lat: r.lat, lon: r.lon, zoom: r.regional ? 7 : 9 }); setRightOpen(true); }
    else if (scope) setWhole(true);
  }, [recs, recParam]);
  const objParam = params.get("obj");
  useEffect(() => {   // link: ?obj={id} obiektu infrastruktury
    if (!objParam) return;
    const k = objParam.split(":")[1];
    if (k) addInfra(k);
    setSel({ type: "infra", id: objParam, kind: k }); setRightOpen(true);
  }, [objParam]);
  const llParam = params.get("ll");
  useEffect(() => {   // link: ?ll={lat},{lon},{zoom} — kamera (np. pozycja z listy „Teraz”)
    const m = llParam?.split(",").map(Number);
    if (m && m.length >= 2 && m.every(Number.isFinite)) setFocus({ lat: m[0], lon: m[1], zoom: m[2] ?? 11 });
  }, [llParam, area.id]);   // po zmianie obszaru kamera obszaru nie może nadpisać kamery z linku
  const kdrParam = params.get("kdr");
  useEffect(() => {   // link: ?kdr={id} — widok dowódcy na miejscu: mapa na cały ekran + arkusz roju
    if (!kdrParam || !/^\d+$/.test(kdrParam)) return;
    setSel({ type: "op", id: kdrParam }); setRightOpen(false); setLeftOpen(false);
  }, [kdrParam]);
  const opParam = params.get("op");
  useEffect(() => {   // link: #/mapa/{obszar}?op={id} — zdarzenie z dziennika akcji (Służba → zestawienie dobowe)
    if (!opParam || !/^\d+$/.test(opParam)) return;
    setSel({ type: "op", id: opParam }); setRightOpen(true);
  }, [opParam]);
  useEffect(() => {   // link: #/incident/{id}
    if (!extra || !/^\d+$/.test(extra)) return;
    setSel({ type: "incident", id: extra }); setRightOpen(true);
    get(`/api/ontology/incident/${extra}`).then((d) => {
      const i = d.incident;
      setFocus({ lat: i.lat, lon: i.lon, zoom: 11 });
      if (!STATIC) setTime(i.start_ts.slice(0, 10));
    }).catch(() => undefined);
  }, [extra]);
  useEffect(() => {
    if (!ext) return;
    if (ext.sel !== undefined) { setSel(ext.sel); setRightOpen(true); }
    if (ext.focus) setFocus(ext.focus);
  }, [ext?.n]);
  useEffect(() => {
    // tryb ma swój rejon — kamera tam tylko, gdy pracujemy na poziomie kraju; odtworzenie pożarowe: okno i kamera
    if (sel && (sel.type === "cell" || sel.type === "rec")) setSel(null);
    if (fireReplay) {   // odtworzenie pożarowe bez warstwy pożarów nic by nie pokazało
      setWindowDays(fireReplay.window); if (fireReplay.focus) setFocus(fireReplay.focus);
      setOn((s) => (s.has("incidents") ? s : new Set([...s, "incidents"])));
      return;
    }
    const sc = deltaMeta?.scenarios?.find((s: any) => s.id === mode) || deltaMeta?.replays?.find((s: any) => s.id === mode);
    if (sc?.focus && areaId === "pl") setFocus(sc.focus);
  }, [mode, deltaMeta]);

  // ------------------------------------------------------------------ warstwy
  // podpowiedź i wybór stabilne między renderami (warstwy są memoizowane)
  const tip = useCallback((html: string | null, info: any) => {
    const el = tipRef.current;
    if (!el) return;
    if (!html) { el.style.display = "none"; return; }
    el.innerHTML = html; el.style.display = "block"; el.style.left = `${info.x + 12}px`; el.style.top = `${info.y + 12}px`;
  }, []);
  const pick = useCallback((s: Selection) => {
    if (picking.current) return;      // klik wskazuje miejsce zgłoszenia — nie zaznacza obiektów pod spodem
    setSel(s); if (s) setRightOpen(true); if (s?.type === "rec") setPanel("recs"); if (s?.type === "op" || s?.type === "call") setPanel("live");
  }, []);
  const selRec = sel?.type === "rec" ? recs.find((r) => r.id === sel.id) : null;
  const shownRecs = useMemo(() => recs.filter((r) => hazard === "all" || r.hazard === hazard), [recs, hazard]);
  const selId = sel?.id;

  const underL = useMemo(() => buildFiresUnder(fires, { on, boundsLevel, tip, pick }), [fires.bounds, fires.risk, on, boundsLevel]);
  const src = useSourceStatus();
  const hzStale = isStale(src.hz);
  const hzL = useMemo(() => buildHazards(hz, { on, hazard, dim: hzStale, zoom, recs: shownRecs, selRec, tip, pick, minLevel }),
    [hz.cells, hz.warn, hz.hydro, hz.zones, on, hazard, zoom >= 12, zoom >= 8, zoom >= 7, selRec, minLevel, hzStale]);
  // umiarkowane ukryte progiem ≥ wysokie: ile komórek i których zjawisk — jedna linijka zamiast zamalowanej mapy
  const hiddenModerate = useMemo(() => {
    if (minLevel < 3 || !time.delta) return null;
    const by: Record<string, number> = {};
    let n = 0;
    if (on.has("hz")) for (const c of hz.cells) {
      const l = hazard === "all" ? c.mx : (c.lv?.[hazard] ?? 0);
      if (l !== 2) continue;
      n++;
      for (const [h, v] of Object.entries(c.lv || {})) if (v === 2 && (hazard === "all" || h === hazard)) by[h] = (by[h] || 0) + 1;
    }
    const recs = on.has("recs") ? shownRecs.filter((r) => r.level === 2).length : 0;
    const warn = on.has("warn") ? (hz.warn?.areas?.features || []).filter((f: any) => f.properties.level === 2).length : 0;
    if (!n && !recs && !warn) return null;
    const parts = [n ? `${fmt(n)} ${n === 1 ? "komórka" : "komórek"}` : null, recs ? `${recs} ${plural(recs, "zadanie", "zadania", "zadań")}` : null,
      warn ? `ostrzeżenia 1. stopnia w ${warn} ${warn === 1 ? "powiecie" : "powiatach"}` : null].filter(Boolean).join(", ");
    // zima: nazwa mechanizmu z zadań (gołoledź / śnieg / mróz), inaczej ogólnie „zima”
    const mechs = [...new Set(shownRecs.filter((r: any) => r.hazard === "cold" && r.level === 2 && r.mech_name).map((r: any) => r.mech_name as string))];
    const coldName = mechs.length ? mechs.join(", ") : "zima";
    return { parts, hz: Object.entries(by).sort((a, b) => b[1] - a[1]).map(([h]) => h === "cold" ? coldName : HZ_SHORT[h] || h) };
  }, [hz.cells, hz.warn, shownRecs, hazard, minLevel, on, time.delta]);
  const infraL = useInfraLayers({ on, kinds, data: infraData, onlyQ1, onlyHot, hotIds, zoom, selId: sel?.type === "infra" ? selId : undefined, tip, pick });
  const fireL = useMemo(() => buildFires(fires, { on, selection: sel, scenario: spread, burned, tip, pick }),
    [fires.incidents, fires.hotspots, fires.staticSrc, fires.weather, fires.hull, on, sel, spread, burned]);
  const forceL = useMemo(() => buildForces(forces, { on, zoom, selId: sel?.type === "unit" ? selId : undefined, tip, pick }),
    [forces.units, forces.points, forces.stations, on, zoom >= 8, zoom < 7, zoom < 9, sel]);
  const bigFeats = useBigAreas(on.has("bigareas"));
  const bigStale = isStale(src.bigareas);
  const getMapFn = useCallback(() => mapApi.current?.map() ?? null, []);
  const objData = useObjectsPsp(on, zoom, getMapFn);
  const airq = useAirq(on.has("airq") && ready);
  const airqL = useMemo(() => buildAirq(airq, { on: on.has("airq"), tip, zoom }), [airq, on, zoom >= 8]);
  const ac = useAircraft(on.has("aircraft") && ready, getMapFn);
  const outs = useOutages(on.has("outages") && ready);
  const outCrit = useMemo(() => critInside(outs, on.has("outages") ? objData.rows : []), [outs, on, objData.rows.length, objData.ver]);
  const snow = useSnow(on.has("snow") && ready);
  const snowHalls = useMemo(() => hallsAtRisk(snow, on.has("snow") ? objData.rows : []), [snow, on, objData.rows.length, objData.ver]);
  const snowL = useMemo(() => buildSnow(snow, { on: on.has("snow"), tip, halls: snowHalls }), [snow, on, snowHalls]);
  const outL = useMemo(() => buildOutages(outs, { on: on.has("outages"), tip, crit: outCrit }), [outs, on, outCrit]);
  const objL = useMemo(() => buildObjectsPsp({ data: objData, on, zoom, selKey: sel?.type === "psp" ? selId : undefined, tip, pick }),
    [objData.rows.length, objData.ver, objData.view, objData.density, objData.dense, objData.cats.join(","), on, Math.floor(zoom * 2), sel]);
  const bigL = useMemo(() => buildBigAreas({ on, feats: bigFeats, kinds, zoom, selId: sel?.type === "infra" ? selId : undefined, tip, pick, dim: bigStale }),
    [on, bigFeats, kinds, Math.floor(zoom * 2), zoom >= 6.5, selId, sel?.type, bigStale]);
  // legenda „Co widzisz”: pokazane / ukryte przez filtr / dlaczego — te same filtry, które rysują warstwy
  const legendRows = useMemo((): LegendRow[] => {
    const rows: LegendRow[] = [];
    if (on.has("hz")) {
      const n = hz.cells.filter((c: any) => (hazard === "all" ? c.mx : (c.lv?.[hazard] ?? 0)) >= minLevel).length;
      rows.push({ id: "hz", shown: `${fmt(n)} ${plural(n, "komórka", "komórki", "komórek")} ≥ ${LEVEL_NAMES[minLevel]}${hazard !== "all" ? ` (${HZ_SHORT[hazard] || hazard})` : ""}`,
        hidden: hiddenModerate ? { text: `poziom umiarkowany${hiddenModerate.hz.length ? ` (${hiddenModerate.hz.join(", ")})` : ""}: ${hiddenModerate.parts}`,
          action: { label: "pokaż", fn: () => setMinLevel(2) } }
          : minLevel === 2 ? undefined : { text: "poziom niski — zawsze (nie wymaga decyzji)" } });
    }
    if (on.has("recs")) {
      const vis = shownRecs.filter((r) => (r.level ?? 3) >= minLevel).length, other = recs.length - shownRecs.length;
      rows.push({ id: "recs", shown: `${vis} ${plural(vis, "zadanie", "zadania", "zadań")}`,
        hidden: other ? { text: `${other} innych zjawisk (filtr zjawiska)`, action: { label: "wszystkie", fn: () => setHazard("all") } } : undefined });
    }
    if (on.has("warn")) { const n = (hz.warn?.areas?.features || []).length; rows.push({ id: "warn", shown: `${n} ${plural(n, "powiat", "powiaty", "powiatów")}` }); }
    if (on.has("bigareas") && bigFeats.length) {
      const b = splitBig(bigFeats, on, zoom);
      rows.push({ id: "bigareas", shown: `${b.big.length} obrysów, ${b.small.length} jako punkt`,
        hidden: b.hidden || b.other ? { text: [b.hidden ? `${b.hidden} za małych przy tym przybliżeniu (przybliż; wody pokazuje podkład)` : "",
          b.other ? `${b.other} rysuje włączony pełny sektor` : ""].filter(Boolean).join("; ") } : undefined });
    }
    if (on.has("hotinfra")) rows.push({ id: "hotinfra", shown: `${hot.length} obiektów` });
    for (const c of OBJ_CATS) if (on.has(`obj:${c.id}`)) {
      if (!objData.dense) {
        const n = (objData.density?.woj || []).filter((w: any) => w.kategoria === c.id).reduce((s: number, w: any) => s + w.n, 0);
        rows.push({ id: `obj:${c.id}`, shown: `${fmt(n)} w Polsce (heksagony)`, hidden: { text: `punkty od przybliżenia ${OBJ_MIN_ZOOM}`,
          action: { label: "przybliż", fn: () => mapApi.current?.map()?.zoomTo(OBJ_MIN_ZOOM + 0.2) } } });
      } else {
        const n = filterRows(objData.rows.filter((r) => r.cat === c.id), on).filter((r) => inView(r, objData.view)).length;
        rows.push({ id: `obj:${c.id}`, shown: objData.loading ? "wczytywanie…" : `${fmt(n)} w kadrze` });
      }
    }
    if (on.has("airq")) {
      const n = airq?.s.length ?? 0, bad = airq?.s.filter((x) => (x.idx ?? 0) >= 3).length ?? 0, age = airqAgeH(airq);
      rows.push({ id: "airq", shown: airq ? `${n} stacji${bad ? `, ${bad} z indeksem dostateczny lub gorszym` : ""}` : "wczytywanie…",
        hidden: age != null && age > 3 ? { text: `dane sprzed ${Math.round(age)} h — kopia z eksportu dziennego` } : undefined });
    }
    if (on.has("aircraft")) {
      const n = ac.data?.ac.length ?? 0, sp = ac.data?.ac.filter((a) => acKind(a) !== "other").length ?? 0;
      rows.push(zoom < AC_MIN_ZOOM ? { id: "aircraft", hidden: { text: `od przybliżenia ${AC_MIN_ZOOM} (kadr ≤ ok. 150 km)`, action: { label: "przybliż", fn: () => mapApi.current?.map()?.zoomTo(AC_MIN_ZOOM + 0.2) } } }
        : { id: "aircraft", shown: ac.err ? `niedostępne (${ac.err})` : ac.data ? `${n} w promieniu ${Math.round(ac.data.r * 1.852)} km${sp ? `, w tym ${sp} LPR / śmigłowce / gaśnicze` : ""}` : "wczytywanie…" });
    }
    if (on.has("outages")) {
      const a = outs?.o.filter((x) => x.k === "awaria").length ?? 0, now = outs?.o.filter((x) => outNow(x)).length ?? 0;
      const crit = [...outCrit.values()].reduce((m, x) => m + x.length, 0);
      const miss = outs ? Object.entries(outs.op).filter(([, v]) => !v.startsWith("ok")).map(([k]) => k) : [];
      rows.push({ id: "outages", shown: outs === undefined ? "wczytywanie…" : !outs ? "niedostępne (usługi operatorów nie odpowiadają)"
        : `${outs.o.length} (${a} awarii, ${now} trwa teraz)${crit ? `, ${crit} szpitali / DPS / SUW w obszarze` : ""}`,
        hidden: outs && miss.length ? { text: `bez danych: ${miss.join(", ")}` } : undefined });
    }
    if (on.has("snow")) {
      const mx = snow ? Math.max(...snow.max) / 100 / snow.sk : 0, hi = snowHalls.filter((x) => x.v.ratio >= SNOW_HIGH).length;
      const ppl = on.has("obj:ludzie") || on.has("obj:pozar");
      rows.push({ id: "snow", shown: snow === undefined ? "wczytywanie…" : !snow ? "niedostępne (brak prognozy)"
        : `maks. ${Math.round(mx * 100)}% s_k strefy 1 w 72 h${ppl ? ` · hal ≥ 50%: ${snowHalls.length}${hi ? ` (≥ 80%: ${hi})` : ""}` : ""}`,
        hidden: snow && !ppl ? { text: "hale — włącz Obiekty PSP: ludzie lub pożar i wybuch" } : undefined });
    }
    if (on.has("psp")) { const n = forces.units.filter((u: any) => u[2] === "PSP").length; rows.push({ id: "psp", shown: `${n} jednostek` }); }
    if (on.has("osp")) {
      const n = forces.units.filter((u: any) => u[2] !== "PSP" && u[3]).length;
      rows.push({ id: "osp", shown: zoom >= 8 ? `${fmt(n)} jednostek` : "0", hidden: zoom < 8 ? { text: `${fmt(n)} jednostek — od przybliżenia 8`, action: { label: "przybliż", fn: () => mapApi.current?.map()?.zoomTo(8) } } : undefined });
    }
    if (on.has("wody")) rows.push(zoom >= 10 ? { id: "wody", shown: "wszystkie rzeki, strumienie, jeziora i stawy" }
      : { id: "wody", shown: zoom >= 8 ? "rzeki i wody ≥ 10 ha" : "duże rzeki i jeziora", hidden: { text: "strumienie i stawy — od przybliżenia 10–11",
        action: { label: "przybliż", fn: () => mapApi.current?.map()?.zoomTo(10.2) } } });
    for (const [id, c] of Object.entries(CADASTRE)) if (on.has(id)) rows.push(zoom >= c.minzoom ? { id, shown: "widoczne" }
      : { id, hidden: { text: `${c.label} — od przybliżenia ${c.minzoom} (usługa GUGiK)`, action: { label: "przybliż", fn: () => mapApi.current?.map()?.zoomTo(c.minzoom + 0.2) } } });
    return rows;
  }, [on, hz.cells, hz.warn, hazard, minLevel, hiddenModerate, shownRecs, recs, bigFeats, Math.floor(zoom * 2), hot, forces.units,
    objData.rows.length, objData.density, objData.dense, objData.loading, objData.view, airq, ac.data, ac.err, outs, outCrit, snow, snowHalls]);
  const hotL = useMemo(() => buildHotInfra({ on, hot, kinds, zoom, selId: sel?.type === "infra" ? selId : undefined, tip, pick }),
    [on, hot, kinds, zoom < 6.5, zoom >= 10, sel]);
  const zoomTo = useCallback((lat: number, lon: number, z: number) => setFocus({ lat, lon, zoom: z }), []);
  const listAll = useCallback(() => { setPanel("recs"); setRightOpen(true); }, []);
  const zq = Math.round(zoom * 2);
  const recL = useMemo(() => buildRecs({ on, recs: shownRecs, selRec, tip, pick, minLevel, zoom: zq / 2, zoomTo, listAll }),
    [on, shownRecs, selRec, minLevel, zq]);
  const radar = useRadar(on.has("radar"), !mode);
  const radarL = useMemo(() => buildRadar(radar, { on: on.has("radar") && !mode, tip }), [radar, on, mode]);
  const acL = useMemo(() => buildAircraft(ac.data, { on: on.has("aircraft"), tip, zoom }), [ac.data, on, zoom >= 9, zoom >= 10.5]);
  // zalew z satelity: stan rzeczywisty — ostatnia obserwacja; odtworzenie — do dnia wydania; dzień historyczny — do tego dnia;
  // ćwiczenia (scenariusze syntetyczne) — brak
  const obsDate = time.kind === "hist" ? time.t : replay ? (rday || null) : mode ? null : undefined;
  const observed = useObserved(on.has("observed") && ready, obsDate);
  const obsL = useMemo(() => buildObserved(observed, { on: on.has("observed"), zoom, tip, pick }), [observed, on, zoom < 9.5]);
  const [rainH, setRainH] = useState<number>(() => +(localStorage.getItem("pozoga.rainH") || 24) || 24);
  useEffect(() => { localStorage.setItem("pozoga.rainH", String(rainH)); }, [rainH]);
  const rain = useRadarAccum(on.has("radar24") && ready, !mode && time.kind !== "hist", rainH);
  const rainL = useMemo(() => buildRadarAccum(rain, { on: on.has("radar24") && !mode && time.kind !== "hist", tip, pick }), [rain, on, mode, time.kind]);
  const liveL = useMemo(() => buildLive(live.incidents, { on: live.available, selId: sel?.type === "op" ? sel.id : undefined, tip, pick }),
    [live.incidents, live.available, sel]);
  const callsL = useMemo(() => buildCalls(live.calls, live.proposals, { on: live.available, selId: sel?.type === "call" ? sel.id : undefined,
    zoom, tip, pick }), [live.calls, live.proposals, live.available, sel, zoom < 10.5]);
  // obiekty postawione przez AI, jeszcze niepotwierdzone (rejestr skutków czynności AI) — przerywany kontur na mapie
  const aiFeat = useMemo(() => {
    const m = new Map<number, number>();
    for (const p of live.proposals) if (p.awaiting_confirm) for (const f of p.effects?.features || []) m.set(f, p.id);
    return m;
  }, [live.proposals]);
  const tacL = useMemo(() => {
    const t = sel?.type === "op" && live.tac && String(live.tac.incident_id) === sel.id ? live.tac : null;
    const t2 = t && aiFeat.size ? { ...t, features: t.features.map((f) => (aiFeat.has(f.id) ? { ...f, ai_pending: aiFeat.get(f.id) } : f)) } : t;
    return buildTactical(t2, { tip });
  }, [live.tac, sel, aiFeat]);
  const drawL = useMemo(() => buildDrawing(draw), [draw]);
  // gotowy plan (?plan=delta__… | incident__…): raport po lewej, warstwa planu na mapie, kadr na strefę
  const planParam = params.get("plan");
  const [plan, setPlan] = useState<any | null>(null);
  const [planErr, setPlanErr] = useState<string | null>(null);
  const planFit = useRef<string | null>(null);
  const planRef = parsePlanId(planParam);
  const planDep = planRef?.kind === "incident" ? live.tac : null;     // ćwiczenie: plan zmienia się razem z obrazem taktycznym
  useEffect(() => {
    if (!planParam) { setPlan(null); setPlanErr(null); planFit.current = null; return; }
    const ref = parsePlanId(planParam);
    if (!ref) { setPlanErr("Nieznany plan"); return; }
    let on = true;
    setPlanErr(null);
    loadPlan(ref, scenario, live.source.tactical).then((p) => {
      if (!on) return;
      setPlan(p);
      setLeftRaw(false);          // raport planu zajmuje lewą stronę (bez zmiany zapamiętanego wyboru)
      if (planFit.current !== planParam) { planFit.current = planParam; const f = bboxFocus(p.map?.bbox); if (f) setFocus(f); }
    }).catch((e) => { if (on) { setPlan(null); setPlanErr(String(e?.message || e)); } });
    return () => { on = false; };
  }, [planParam, scenario, planDep, live.source]);   // eslint-disable-line react-hooks/exhaustive-deps
  const planL = useMemo(() => (planParam ? buildPlan(plan, { tip }) : []), [plan, planParam]);
  // karta wyjazdowa (?wyjazd=lat,lon[&wa=adres] | inc:{id}): panel po lewej, warstwa na mapie, kadr na miejsce
  // (okrąg 300 m w kadrze; na szerokim ekranie punkt przesunięty w prawo spod panelu, na telefonie panel jest u dołu)
  const depFocus = (lat: number, lon: number): Focus => (window.innerWidth > 900
    ? { lat, lon, zoom: 15.5, pad: { left: Math.min(520, window.innerWidth * 0.4) } }
    : { lat, lon, zoom: 15, pad: { bottom: window.innerHeight * 0.6 } });
  const depParam = params.get("wyjazd"), depAddr = params.get("wa");
  const [dep, setDep] = useState<Departure | null>(null);
  const [depErr, setDepErr] = useState<string | null>(null);
  const depFit = useRef<string | null>(null);
  const depInc = depParam?.match(/^inc:(\d+)$/)?.[1];
  useEffect(() => {
    if (!depParam) { setDep(null); setDepErr(null); depFit.current = null; return; }
    let on = true;
    setDepErr(null);
    const ll = depParam.split(",").map(Number);
    const run = async () => {
      if (depInc) {
        const d = await live.source.detail(+depInc);
        const tac = await live.source.tactical?.get(+depInc).catch(() => null) ?? null;
        return buildDeparture({ lat: d.lat, lon: d.lon, incident: d, tactical: tac, address: d.address ?? null });
      }
      if (ll.length !== 2 || !ll.every(Number.isFinite)) throw new Error("Nieprawidłowe miejsce karty wyjazdowej (oczekiwane: szerokość,długość)");
      return buildDeparture({ lat: ll[0], lon: ll[1], address: depAddr });
    };
    if (depFit.current !== depParam) setDep(null);
    run().then((x) => {
      if (!on) return;
      setDep(x); setLeftRaw(false);
      setSel((s) => (s?.type === "place" ? null : s));     // karta „Co tu jest?” ustępuje karcie wyjazdowej
      if (depFit.current !== depParam) { depFit.current = depParam; setFocus(depFocus(x.lat, x.lon)); }
      // trasa z najbliższej JRG — osobno (graf województwa ładuje się kilka sekund), karta już widoczna
      departureRoute(x).then((r) => { if (on) setDep((cur) => (cur === x ? withRoute(x, r ?? { from: "", warnings: [], coords: [], graph: "", via: "demo",
        error: "brak współrzędnych najbliższej jednostki" }) : cur)); })
        .catch((e) => { if (on) setDep((cur) => (cur === x ? withRoute(x, { from: x.reach.psp[0]?.name || "", warnings: [], coords: [], graph: "", via: "demo",
          error: `nie udało się policzyć (${String(e?.message || e)})` }) : cur)); });
    }).catch((e) => { if (on) { setDep(null); setDepErr(String(e?.message || e)); } });
    return () => { on = false; };
  }, [depParam, depAddr, live.source]);   // eslint-disable-line react-hooks/exhaustive-deps
  const depL = useMemo(() => (depParam ? buildDepartureLayer(dep, { tip }) : []), [dep, depParam]);
  const covL = useMemo(() => buildCoverage(live.cov, (live.cov || []).flatMap((c) => c.moves || []).map((m) => ({
    from: [m.from_lon, m.from_lat] as [number, number], to: [m.to_lon, m.to_lat] as [number, number],
    label: `Przesunięcie: ${m.unit_name} → ${m.to_name || ""}` })), { tip }), [live.cov]);
  const startMeasure = (t: "LineString" | "Polygon") => startDrawRef.current?.(t, (g: any) => setTimeout(() => pick({ type: "measure", id: String(Date.now()), props: g }), 0),   // po zwolnieniu trybu rysowania
    t === "LineString" ? "Zmierz: klikaj kolejne punkty linii" : "Pole: klikaj wierzchołki obszaru");
  const ovL = useMemo(() => buildOverlay(overlay), [overlay]);
  const layers = useMemo(() => [...underL, ...rainL, ...hzL, ...covL, ...obsL, ...bigL, ...infraL.areas, ...infraL.lines, ...forceL, ...infraL.pts, ...snowL, ...objL, ...outL, ...hotL, ...fireL, ...airqL, ...radarL, ...acL, ...recL,
    ...planL, ...tacL, ...callsL, ...liveL, ...depL, ...drawL, ...ovL],
    [underL, rainL, obsL, hzL, covL, bigL, infraL, snowL, objL, outL, fireL, forceL, hotL, airqL, radarL, acL, recL, planL, tacL, callsL, liveL, depL, drawL, ovL]);

  // panel boczny otwiera się sam, gdy jest w nim coś do zrobienia — dopóki użytkownik sam go nie zamknął / otworzył
  const hasWork = !!sel || openLive.length > 0 || newCalls.length > 0 || pendingAi > 0 || shownRecs.length > 0 || !!params.get("panel");
  useEffect(() => { if (!rightTouched.current && window.innerWidth > 760 && hasWork && !rightOpen && !(leftOpen && narrow())) setRightOpen(true, true); }, [hasWork]);   // nie zamyka otwartych warstw
  const closeSel = () => { if (sel) { setSel(null); setSpread(null); setBurned(null); } else setRightOpen(false); };
  const st = status?.status;
  const m = modeInfo(mode, deltaMeta);

  return (
    <div className="workspace">
      <div className="status-strip" aria-label="Stan obszaru">
        {time.kind === "hist" ? (
          <span className="ss-main"><b>{area.short}: dzień {time.t}</b>
            <span className="muted">{fireReplay ? ` · ${fireReplay.name.split(" — ").pop()}` : ""} · widok historyczny: pożary, wykrycia i ryzyko pożarowe</span></span>
        ) : st ? (
          <>
            <span className="ss-main"><LevelDot level={st.level} /><b>{area.short}:</b> {st.text}</span>
            {live.available && openLive.length > 0 && <button className="ss-item link ss-live" onClick={() => { setSel(null); setPanel("live"); setRightOpen(true); }}
              title="Zdarzenia w toku (dziennik akcji na żywo)">akcje <b>{openLive.length}</b></button>}
            {live.available && newCalls.length > 0 && <button className="ss-item link ss-calls" onClick={() => { sessionStorage.setItem("pozoga.liveSeg", "calls"); window.dispatchEvent(new CustomEvent("pozoga:liveSeg", { detail: "calls" })); setSel(null); setPanel("live"); setRightOpen(true); }}
              title="Zgłoszenia w kolejce czekające na przydział">zgłoszenia <b>{newCalls.length}</b>{newCalls.some((c) => c.priority === 1) ? <span className="ss-p1"> · P1 {newCalls.filter((c) => c.priority === 1).length}</span> : null}</button>}
            {STATIC && !live.player && <ExerciseStart className="ss-item link ss-ex" label="▶ ćwiczenie na żywo z AI" />}
            {live.available && pendingAi > 0 && <button className="ss-item link ss-ai" onClick={() => live.openAi(null)}
              title="Propozycje asystenta AI czekające na decyzję (Ctrl+J — asystent)"><span className="ai-tag">AI</span> propozycje <b>{pendingAi}</b></button>}
            {/* tylko to, co niezerowe — zera nie wymagają uwagi; siły tylko przy niskiej gotowości */}
            {status.recommendations?.open > 0 && <button className="ss-item link" onClick={() => { setPanel("recs"); setRightOpen(true); }} title="Otwarte zadania (nowe + przyjęte)">zadania <b>{fmt(status.recommendations?.open)}</b></button>}
            {status.fires?.active > 0 && <button className="ss-item link" onClick={() => { setPanel("fires"); setRightOpen(true); }} title="Aktywne pożary w obszarze">pożary <b>{fmt(status.fires?.active)}</b></button>}
            {status.infra?.total > 0 && <button className="ss-item link" onClick={() => { setPanel("hot"); setRightOpen(true); }} title="Obiekty krytyczne w strefach zagrożenia ≥ wysokie">zagrożone obiekty <b>{fmt(status.infra?.total)}</b></button>}
            {status.forces?.total > 0 && status.forces.ready / status.forces.total < 0.8 && <span className="ss-item ss-warn" title="Jednostki gotowe / wszystkie (rejestr) — poniżej 80%">siły gotowe tylko <b>{fmt(status.forces?.ready)}/{fmt(status.forces?.total)}</b></span>}
            <button className="ss-item link ss-decide" onClick={() => { setSel(null); setPanel("decide"); setRightOpen(true); }} title="Sytuacja w 3 zdaniach i decyzje do podjęcia">Do decyzji →</button>
            {m.kind !== "live" && <span className="ss-item muted">{m.kind === "replay" ? "ODTWORZENIE" : "ĆWICZENIE"}</span>}
          </>
        ) : <span className="muted small">{ready ? "…" : "wybierz dzień wydania"}</span>}
        <button className="ss-item link ss-report" onClick={() => setReport(mapApi.current?.snapshot() ?? null)} title="Meldunek sytuacyjny dla obszaru do druku / PDF">Meldunek</button>
        <button className="ss-item link" onClick={() => go("pulpit")}>Pulpit →</button>
      </div>
      <div className={`map-area${leftOpen ? " left-open" : ""}${rightOpen ? " right-open" : ""}${kdrParam ? " kdr-mode" : ""}`}>
        {leftOpen && <LayerPanel on={on} toggle={toggle} setBounds={setBounds} reset={reset} hazard={hazard} setHazard={setHazard}
          preset={presetOf(on, hazard)} applyPreset={applyPreset} minLevel={minLevel}
          summary={hz.summary} windowDays={windowDays} setWindowDays={setWindowDays} infra={infraMeta} onlyQ1={onlyQ1} setOnlyQ1={setOnlyQ1}
          onlyHot={onlyHot} setOnlyHot={setOnlyHot} onClose={() => setLeftOpen(false)} rainH={rainH} setRainH={setRainH} />}
        <SituationMap layers={layers} area={area} focus={focus} isok={on.has("isok")} effisDay={on.has("effis") ? time.fireDay : null}
          gfmRange={on.has("observed") && observed?.day ? `${observed.from}/${observed.day}` : null}
          apiRef={mapApi} onZoom={setZoom} tipRef={tipRef}
          cadastre={Object.keys(CADASTRE).filter((id) => on.has(id))} hydro={on.has("wody")} onContext={(lon, lat) => pick({ type: "place", id: `${lon.toFixed(6)},${lat.toFixed(6)}`, lon, lat })}>
          <BaseBar onMeasure={startMeasure} />
          {!leftOpen && <button className="map-btn map-btn-left" onClick={() => setLeftOpen(true)}>☰ Warstwy</button>}
          {!rightOpen && <button className="map-btn map-btn-right" onClick={() => setRightOpen(true)}>Panel «</button>}
          <div className="map-notes">
          {bm.t3d && <div className="map-note small" title="Rzeźba terenu z NMT 1 m GUGiK (Mapterhorn). Warstwy aplikacji (siatka zagrożeń, obrysy, punkty) leżą na poziomie morza — w górach mogą się przesuwać względem podkładu; do dokładnej lokalizacji wyłącz 3D.">
            3D: rzeźba terenu · nakładki rysowane płasko</div>}
          {pickingPoint && <div className="map-note map-banner small pick-banner"><b>{pickingPoint}</b></div>}
          {draw && <div className="map-note map-banner small pick-banner draw-banner">
            <b>{draw.label}</b>{draw.type !== "Point" && <span> · punkty: {draw.pts.length}</span>}
            {draw.type !== "Point" && <button className="btn primary small" disabled={draw.pts.length < (draw.type === "Polygon" ? 3 : 2)}
              onClick={() => finishDraw(true)}>Zakończ (Enter)</button>}
            {draw.pts.length > 0 && draw.type !== "Point" && <button className="btn small" onClick={() => { const c = drawRef.current!; c.pts = c.pts.slice(0, -1); setDraw({ ...c }); }}>Cofnij</button>}
            <button className="btn small" onClick={() => finishDraw(false)}>Anuluj (Esc)</button></div>}
          {on.has("radar") && !mode && radar?.ts && time.kind !== "hist" && <div className="map-note small" title={radar.stale ? "Skan starszy niż 30 min (opóźnienie danych IMGW) — nie zasila prognozy na najbliższe godziny." : undefined}>
            Radar {hhmm(radar.ts)}: {radar.cells.length
              ? `${radar.cells.length} ${radar.cells.length === 1 ? "komórka burzowa" : "komórek burzowych"}`
              : "brak burz ≥ 45 dBZ"}{radar.stale ? " · dane opóźnione" : ""}</div>}
          {on.has("airq") && airq && <div className="map-note small" title={airq.zrodlo}>
            Powietrze GIOŚ: odczyt stacji {aqTime(airq.s.reduce((m, x) => (x.at && x.at > m ? x.at : m), ""))}{(airqAgeH(airq) ?? 0) > 3 ? " (kopia z eksportu dziennego)" : ""} — nie pomiar w miejscu zdarzenia</div>}
          {on.has("aircraft") && ac.data && zoom >= AC_MIN_ZOOM && <div className="map-note small" title="ADS-B widzi tylko statki z transponderem w zasięgu odbiorników społecznościowych; nisko lecące śmigłowce bywają niewidoczne.">
            ADS-B {new Date(ac.data.t).toLocaleTimeString("pl-PL", { hour: "2-digit", minute: "2-digit" })}: ADSB.lol (ODbL) · brak na mapie ≠ brak w powietrzu</div>}
          {on.has("outages") && outs && <div className="map-note small" title={outs.zrodlo}>
            Prąd: mapy wyłączeń PGE i Tauron z {new Date(outs.pobrano || Date.now()).toLocaleTimeString("pl-PL", { hour: "2-digit", minute: "2-digit" })} — źródło nieoficjalne; Enea, Energa, Stoen: brak danych</div>}
          {on.has("snow") && snow && <div className="map-note small" title={snow.zrodlo}>
            Śnieg: ECMWF, bieg {new Date(snow.bieg || 0).toLocaleString("pl-PL", { day: "numeric", month: "numeric", hour: "2-digit", minute: "2-digit" })} — przesiew względem s_k strefy 1 (założenie), sprawdź strefę i projekt budynku</div>}
          {on.has("prob") && time.delta && hz.cells.length > 0 && !hz.cells.some((c: any) => c.p != null) && <div className="map-note small"
            title={!mode && ensInfo?.members ? `Prognoza zespołowa ECMWF: ${ensInfo.members} członków${ensInfo.run ? `, bieg ${new Date(ensInfo.run).toLocaleString("pl-PL", { day: "numeric", month: "numeric", hour: "2-digit", minute: "2-digit" })}` : ""}.` : undefined}>
            {!mode && ensInfo?.members
              ? `Szansa zagrożenia: prognoza zespołowa ECMWF (${ensInfo.members} członków) nie daje w tym wydaniu ≥ 10% szans na poziom umiarkowany w żadnej komórce.`
              : <>Szansa zagrożenia: brak prognozy zespołowej{mode ? " (ćwiczenia i odtworzenia liczone deterministycznie)" : ""} — poziomy z prognozy deterministycznej.</>}</div>}
          {on.has("radar24") && !mode && time.kind !== "hist" && rain && <div className="map-note small" title={calText(rain.calibration)}>
            Opad {rain.hours} h: {rain.from ? `${hhmm(rain.from)}–${hhmm(rain.to)}, maks. ${fmt(rain.max_mm)} mm` : "brak klatek radaru w oknie"}
            {rain.from && rain.hours_covered < rain.hours ? ` (${rain.hours_covered} z ${rain.hours} h)` : ""}{rain.gauges?.length ? ` · ${rain.gauges.length} ${rain.gauges.length === 1 ? "posterunek" : [2, 3, 4].includes(rain.gauges.length % 10) && ![12, 13, 14].includes(rain.gauges.length % 100) ? "posterunki" : "posterunków"}` : ""}</div>}
          {on.has("observed") && observed?.day && time.kind !== "hist" && <div className="map-note small" title="Copernicus EMS Global Flood Monitoring (Sentinel-1). Mokry śnieg i zamarznięta gleba dają fałszywe sygnały.">
            Zalew z satelity {observed.from?.slice(5).split("-").reverse().join(".")}–{observed.day.slice(5).split("-").reverse().join(".")}: {fmt(observed.obs_km2)} km²{observed.bld_obs ? `, ~${fmt(observed.bld_obs)} bud.` : ""}</div>}
          </div>
          {time.kind === "hist" && on.has("hz") && hz.archive !== undefined && <div className="map-note small">{hz.archive
            ? <>Dzień historyczny — zagrożenia z archiwum: wydanie {hz.archive.id.replace("T", " ")} (prognoza na ten dzień).</>
            : <>Dzień historyczny — w archiwum wydań brak wydania z tego dnia (archiwum prowadzone od XII 2026); widać pożary i ryzyko.</>}</div>}
          <TimeBar ncMeta={mode ? null : ncMeta} />
          <MapLegend on={on} rows={legendRows} src={src} areaOutline={area.id !== "pl"}
            modeNote={m.kind === "exercise" ? `Ćwiczenie: ${m.name} — dane syntetyczne` : m.kind === "replay" ? `Odtworzenie: ${m.name} — dane archiwalne` : null}
            action={actInc && (ACTION_LAYERS[actInc.kind]?.length ?? 0) > 0 ? { label: `Tryb akcji #${actInc.id} (${actInc.kind_label}): dołożone warstwy dobrane do rodzaju zdarzenia${actionOff ? " — wyłączony" : ""}`,
              extra: actExtra, off: actionOff, toggle: () => setActionOff((v) => !v) } : null} />
        </SituationMap>
        {planParam && <PlanReport plan={plan} err={planErr} loading={!plan && !planErr}
          onClose={() => go("mapa", { keepParams: true, params: { plan: undefined } })}
          onShow={() => { const f = bboxFocus(plan?.map?.bbox); if (f) setFocus({ ...f }); }}
          onDecision={(id) => go("mapa", { keepParams: true, params: { rec: id } })}
          mapImage={() => mapApi.current?.snapshot() ?? null} />}
        {depParam && <DepartureCard dep={dep} err={depErr} loading={!dep && !depErr} sample={!!deltaMeta?.sample_resources}
          onClose={() => go("mapa", { keepParams: true, params: { wyjazd: undefined, wa: undefined } })}
          onShow={() => dep && setFocus(depFocus(dep.lat, dep.lon))}
          link={`${location.origin}${location.pathname}#/mapa/pl?wyjazd=${encodeURIComponent(depParam)}${depAddr ? `&wa=${encodeURIComponent(depAddr)}` : ""}`}
          mapImage={() => mapApi.current?.snapshot() ?? null} />}
        {kdrParam && /^\d+$/.test(kdrParam) && <Kdr id={+kdrParam} onFocus={(lat, lon, zoom) => setFocus({ lat, lon, zoom: zoom ?? 14 })}
          onExit={() => { go("mapa", { keepParams: true, params: { kdr: undefined } }); setRightOpen(true); }} />}
        {rightOpen && <Inspector panel={panel} setPanel={setPanel} sel={sel} setSel={pick} setFocus={setFocus} onClose={closeSel}
          recs={recs} reloadRecs={reloadRecs} hazard={hazard} whole={whole} setWhole={setWhole}
          warn={hz.warn} summary={hz.summary} units={forces.units} reloadUnits={forces.reloadUnits} openRegistry={() => setRegistry(true)}
          brief={brief} wantBrief={() => setBriefWanted(true)} ncMeta={ncMeta} hot={hot} infraKinds={infraMeta?.kinds || []} addInfra={addInfra}
          alerts={alerts} danger={danger} onScenario={setSpread} onBurned={setBurned} onPrint={() => setPrinting(true)}
          getMap={() => mapApi.current?.map() ?? null} setOverlay={setOverlay} onMeasure={startMeasure} statusText={status?.status?.text} />}
      </div>
      {printing && <PrintBriefing brief={brief} recs={shownRecs.slice(0, 15)} summary={hz.summary}
        label={[scope ? area.name : null, m.kind === "exercise" ? `ĆWICZENIE · ${m.name}` : m.kind === "replay" ? `ODTWORZENIE · ${m.name.split(" — ").pop()}${rday ? ` · wydanie ${rday}` : ""}` : null].filter(Boolean).join(" · ") || null}
        issued={status?.issued ?? deltaMeta?.issued} map={mapApi.current?.snapshot() ?? null} onClose={() => setPrinting(false)} />}
      {report !== false && <Meldunek map={report} onClose={() => setReport(false)} />}
      {registry && <Registry meta={deltaMeta} units={forces.units} onClose={() => setRegistry(false)} onChanged={forces.reloadUnits} />}
    </div>
  );
}
