import React, { useEffect, useRef, useState } from "react";
import { GeoJsonLayer } from "@deck.gl/layers";
import { get, RISK_COLORS, PROB_COLORS, probBin, STATIC } from "./api";
import { useLive } from "./live/store";
import { exerciseIndex } from "./live/player";
import { FIRE_REPLAYS, modeInfo, useApp } from "./context";
import { getTheme, INK } from "./theme";
import { HzIcon } from "./icons";

/** Wspólne drobne komponenty: poziom zagrożenia, okruszki obszaru, baner i przełącznik trybu, wybór obszaru. */

export const LEVEL_NAMES = ["brak", "niskie", "umiarkowane", "wysokie", "bardzo wysokie"];
/** Krótkie nazwy zjawisk do tekstu (podpowiedzi na mapie, listy) — w interfejsie ikona SVG: `HzIcon`. */
export const HZ_SHORT: Record<string, string> = { wildfire: "pożary", flood: "powódź", wind: "wichura", heat: "upał", cold: "mróz" };
/** @deprecated — emoji zastąpione przez `HzIcon`; zostawione puste dla zgodności tekstów. */
export const HZ_ICON: Record<string, string> = { wildfire: "", flood: "", wind: "", heat: "", cold: "" };
export const LEVEL_OF: Record<string, string> = { pl: "kraj", woj: "województwo", kppsp: "komenda PSP", gmi: "gmina" };

/** Poziom zawsze słowem + kolorem (nigdy sam kolor): kwadratowy znacznik w barwie poziomu, ikona zjawiska, słowo. */
export function LevelChip({ level, hazard, label, title }: { level: number; hazard?: string | null; label?: string; title?: string }) {
  return (
    <span className={`lvl-chip lvl-${level}`} title={title}>
      <i className="lvl-mark" aria-hidden />
      {hazard ? <HzIcon hazard={hazard} className="lvl-hz" title={HZ_SHORT[hazard]} /> : null}
      <span>{label ?? LEVEL_NAMES[level] ?? "—"}</span>
    </span>
  );
}

export function LevelDot({ level }: { level: number }) {
  return <i className="lvl-dot" style={{ background: RISK_COLORS[Math.max(0, Math.min(4, level))] }} />;
}

export function AreaBreadcrumb() {
  const { area, go, view } = useApp();
  const to = view === "raport" ? "pulpit" : view;
  return (
    <nav className="crumbs" aria-label="Obszar">
      {area.parents.map((p) => (
        <React.Fragment key={p.id}>
          <button className="link" onClick={() => go(to, { area: p.id })}>{p.short}</button><span className="sep">›</span>
        </React.Fragment>
      ))}
      <b>{area.short}</b>{area.type ? <small className="muted"> · {area.type}</small> : null}
    </nav>
  );
}

export function ModeBanner() {
  const { mode, deltaMeta, rday, setMode, fireReplay } = useApp();
  if (!mode) return null;
  const m = modeInfo(mode, deltaMeta);
  return (
    <div className={`mode-banner ${m.kind}`} role="status">
      <b>{m.kind === "replay" ? "ODTWORZENIE" : "ĆWICZENIE"}</b>
      <span>{m.name}{m.kind === "replay" && rday && !fireReplay ? ` · wydanie z ${rday}` : ""} — {m.kind === "replay" ? "dane archiwalne, nie stan bieżący" : "dane syntetyczne, nie stan rzeczywisty"}</span>
      <button className="link" onClick={() => setMode("")}>wróć do stanu rzeczywistego</button>
    </div>
  );
}

export function ModeSelect() {
  const { mode, setMode, deltaMeta } = useApp();
  const live = useLive();
  const [ex, setEx] = useState<{ id: string; title: string }[]>([]);
  useEffect(() => { if (STATIC) exerciseIndex().then(setEx); }, []);
  const val = live.exercise ? `live:${live.exercise}` : mode;
  const pick = (v: string) => {
    if (v.startsWith("live:")) { live.startExercise(v.slice(5)); return; }
    if (live.exercise) live.stopExercise();
    setMode(v);
  };
  return (
    <label className={`mode-select menu-row ${mode ? "on" : ""}`} title="Stan rzeczywisty, ćwiczenie (dane syntetyczne) albo odtworzenie zdarzenia (dane archiwalne)">
      <span className="menu-label">Tryb pracy</span>
      <select value={val} onChange={(e) => pick(e.target.value)} aria-label="Tryb pracy">
        <option value="">Stan rzeczywisty</option>
        {(deltaMeta?.scenarios || []).map((s: any) => <option key={s.id} value={s.id}>Ćwiczenie: {s.name.split(" — ")[0]}</option>)}
        {(deltaMeta?.replays || []).map((s: any) => <option key={s.id} value={s.id}>Odtworzenie: {s.name.split(" — ")[1] || s.name}</option>)}
        {FIRE_REPLAYS.map((s) => <option key={s.id} value={s.id}>Odtworzenie: {s.name.split(" — ")[1]}</option>)}
        {ex.map((s) => <option key={s.id} value={`live:${s.id}`}>Ćwiczenie na żywo z AI: {s.title}</option>)}
      </select>
    </label>
  );
}

/** Wybór obszaru: szczebel + wyszukiwarka. `first` — okno pierwszej wizyty („Gdzie pracujesz?”). */
export function AreaPicker({ onClose, first }: { onClose: () => void; first?: boolean }) {
  const { go, setMyArea, myArea, areaId } = useApp();
  const [level, setLevel] = useState<string | null>(null);
  const [q, setQ] = useState("");
  const [res, setRes] = useState<any[]>([]);
  const [remember, setRemember] = useState(true);
  const inp = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (!level) { setRes([]); return; }
    if (level !== "woj" && q.trim().length < 2) { setRes([]); return; }
    const t = setTimeout(() => get(`/api/area?q=${encodeURIComponent(q.trim())}&level=${level}&limit=40`).then(setRes).catch(() => setRes([])), 150);
    return () => clearTimeout(t);
  }, [q, level]);
  useEffect(() => { if (level) inp.current?.focus(); }, [level]);
  const pick = (id: string) => {
    if (remember) setMyArea(id);
    go("pulpit", { area: id });
    onClose();
  };
  const LEVELS: [string, string, string][] = [
    ["pl", "Kraj", "KG PSP · cała Polska"], ["woj", "Województwo", "KW PSP · wojewoda"],
    ["kppsp", "Komenda PSP", "komenda powiatowa / miejska"], ["gmi", "Gmina", "wójt, burmistrz, OSP"]];
  return (
    <div className="modal-back" onClick={onClose}>
      <div className="modal area-picker" role="dialog" aria-label="Wybór obszaru" onClick={(e) => e.stopPropagation()}>
        <h2>{first ? "Gdzie pracujesz?" : "Wybierz obszar"}</h2>
        <p className="small muted">{first ? "Pożoga pokaże sytuację, zadania i zagrożoną infrastrukturę dla Twojego obszaru. Zawsze możesz przejść szczebel wyżej lub niżej." : "Pulpit, mapy i listy zawężą się do wybranego obszaru."}</p>
        <div className="level-buttons">
          {LEVELS.map(([id, name, sub]) => (
            <button key={id} className={level === id ? "on" : ""} onClick={() => (id === "pl" ? pick("pl") : setLevel(id))}>
              <b>{name}</b><small>{sub}</small>
            </button>
          ))}
        </div>
        {level && (
          <>
            <input ref={inp} value={q} onChange={(e) => setQ(e.target.value)} placeholder={level === "woj" ? "filtruj województwa…" : level === "kppsp" ? "np. Kłodzko, Wrocław…" : "nazwa gminy…"} />
            <ul className="area-results">
              {res.map((r) => (
                <li key={r.id}><button onClick={() => pick(r.id)}>
                  <b>{r.short}</b>{r.type ? <small> · {r.type}</small> : null}
                  {r.parents?.length ? <small className="muted"> — {r.parents.join(" · ")}</small> : null}
                </button></li>
              ))}
              {level !== "woj" && q.trim().length < 2 && <li className="muted small">Wpisz co najmniej 2 litery.</li>}
            </ul>
          </>
        )}
        <div className="modal-foot">
          <label className="toggle small"><input type="checkbox" checked={remember} onChange={() => setRemember(!remember)} /><span>zapamiętaj jako mój obszar</span></label>
          {myArea && myArea !== areaId && !first && <button className="link" onClick={() => { go("pulpit", { area: myArea }); onClose(); }}>wróć do mojego obszaru</button>}
          <button className="link" onClick={onClose}>{first ? "pomiń — cała Polska" : "zamknij"}</button>
        </div>
      </div>
    </div>
  );
}

/** Obrys bieżącego obszaru na mapie deck.gl (ten sam we wszystkich widokach mapowych). */
export function areaOutlineLayer(area: { id: string; outline?: any }) {
  if (area.id === "pl" || !area.outline) return null;
  return new GeoJsonLayer({ id: "area-outline", data: area.outline, filled: false, stroked: true,
    getLineColor: [...INK[getTheme()], 200], lineWidthMinPixels: 2, getDashArray: [4, 3], pickable: false });
}

/** Fokus obszaru: przyciemnienie wszystkiego poza wybranym obszarem (wyłącznik w legendzie mapy). */
const FKEY = "pozoga.focusMask";
const fsubs = new Set<() => void>();
let focusMask = (() => { try { return localStorage.getItem(FKEY) !== "0"; } catch { return true; } })();
export function setFocusMask(v: boolean) {
  focusMask = v; try { localStorage.setItem(FKEY, v ? "1" : "0"); } catch { /* */ }
  fsubs.forEach((f) => f());
}
export const useFocusMask = () => React.useSyncExternalStore((f) => { fsubs.add(f); return () => fsubs.delete(f); }, () => focusMask);
export function areaMaskLayer(area: { id: string; outline?: any }, on: boolean) {
  if (!on || area.id === "pl" || !area.outline) return null;
  const geoms: any[] = [];
  const walk = (g: any) => {
    if (!g) return;
    if (g.type === "FeatureCollection") g.features.forEach((f: any) => walk(f.geometry));
    else if (g.type === "Feature") walk(g.geometry);
    else if (g.type === "Polygon") geoms.push(g.coordinates[0]);
    else if (g.type === "MultiPolygon") g.coordinates.forEach((p: any) => geoms.push(p[0]));
  };
  walk(area.outline);
  if (!geoms.length) return null;
  const world = [[-179, -85], [179, -85], [179, 85], [-179, 85], [-179, -85]];
  const dark = getTheme() === "dark";
  return new GeoJsonLayer({ id: "area-mask", data: { type: "Feature", geometry: { type: "Polygon", coordinates: [world, ...geoms] }, properties: {} } as any,
    filled: true, stroked: false, getFillColor: dark ? [8, 10, 13, 120] : [30, 34, 40, 64], pickable: false });
}

/** Kamera na obszar (kraj = widok domyślny). */
export function fitArea(map: any, area: { id: string; bbox: number[] }, padding = 40) {
  if (!map || !area?.bbox) return;
  const [w, s, e, n] = area.bbox;
  map.fitBounds([[w, s], [e, n]], { padding, maxZoom: 10.5, duration: 900 });
}

/** „Pulpit: gmina · komenda” dla komórki siatki — powrót do kontekstu jednym kliknięciem. */
export function AreaBackLink({ h3 }: { h3: string | null | undefined }) {
  const { go } = useApp();
  const [units, setUnits] = useState<any[] | null>(null);
  useEffect(() => { setUnits(null); if (h3) get(`/api/area/at/${h3}`).then(setUnits).catch(() => setUnits([])); }, [h3]);
  if (!units?.length) return null;
  return (
    <div className="back-link small">
      <span className="muted">Pulpit:</span>
      {units.filter((u) => u.level !== "woj").map((u) => (
        <button key={u.id} className="link" onClick={() => go("pulpit", { area: u.id })}>{u.level === "gmi" ? `gm. ${u.short}` : u.short}</button>
      ))}
    </div>
  );
}

/** Przełącznik zawężenia listy: tylko bieżący obszar albo cały kraj (bez zmiany obszaru). */
export function ScopeToggle({ whole, setWhole }: { whole: boolean; setWhole: (v: boolean) => void }) {
  const { area } = useApp();
  if (area.id === "pl") return null;
  return (
    <div className="seg scope-toggle" role="group" aria-label="Zakres listy">
      <button className={!whole ? "on" : ""} onClick={() => setWhole(false)}>{area.short}</button>
      <button className={whole ? "on" : ""} onClick={() => setWhole(true)}>cały kraj</button>
    </div>
  );
}

/** Pasek prawdopodobieństwa P(≥ umiarkowane): długość = szansa, barwa ze skali sekwencyjnej warstwy „Szansa zagrożenia”. */
export function ProbBar({ p, title }: { p: number; title?: string }) {
  const c = PROB_COLORS[Math.max(0, probBin(Math.max(p, 0.1)))];
  return (
    <span className="probbar" title={title ?? "szansa zagrożenia ≥ umiarkowane (prognoza zespołowa / model skutków)"}>
      <span className="probbar-track"><span className="probbar-fill" style={{ width: `${Math.round(p * 100)}%`, background: c }} /></span>
      <span className="probbar-val">{Math.round(p * 100)}%</span>
    </span>
  );
}

/** „~40 interwencji (zakres 25–60) · szansa ≥ umiarkowane 70%” — model skutków w karcie zadania i meldunku. */
export function impactText(im: { n: number; lo: number; hi: number; p2: number; ens: boolean } | null | undefined): string | null {
  if (!im) return null;
  const n = Math.round(im.n);
  const word = n === 1 ? "interwencja" : n % 10 >= 2 && n % 10 <= 4 && (n % 100 < 12 || n % 100 > 14) ? "interwencje" : "interwencji";
  const range = im.ens && im.hi > im.lo + 0.5 ? ` (zakres ${Math.round(im.lo)}–${Math.round(im.hi)})` : "";
  return `spodziewane ~${n} ${word}${range}`;
}

/** Skrót nazwy komendy PSP: „Komenda Powiatowa Państwowej Straży Pożarnej w Bytowie” → „KP PSP Bytów”-podobnie
 *  („KP PSP w Bytowie”). Pełna nazwa zostaje w podpowiedzi. */
export function shortUnit(name?: string | null): string {
  if (!name) return "";
  return name
    .replace(/Komenda Wojewódzka Państwowej Straży Pożarnej/g, "KW PSP")
    .replace(/Komenda Powiatowa Państwowej Straży Pożarnej/g, "KP PSP")
    .replace(/Komenda Miejska Państwowej Straży Pożarnej/g, "KM PSP")
    .replace(/Państwowej Straży Pożarnej/g, "PSP");
}

/** Nazwa osoby bez dopisku „(konto demo)” — konta demo oznacza już znacznik „Demo” w nagłówku. Działa też na zdaniach. */
export const cleanName = (n?: string | null) => (n ?? "").replace(/\s*\(konto demo\)/g, "");

/** Zima: mechanizmy zjawiska „cold” z powodów (jak engine.cold_mech): gołoledź, śnieg, mróz — w kolejności wystąpienia. */
const MECH_KEYS: [string, string][] = [["marzn", "gołoledź"], ["gołoledź", "gołoledź"], ["oblodzen", "gołoledź"], ["śnieg", "śnieg"],
  ["zawiej", "śnieg"], ["zamie", "śnieg"], ["tmin", "mróz"], ["mróz", "mróz"], ["mroź", "mróz"]];
export function coldMechs(reasons?: string[] | null): string[] {
  const out: string[] = [];
  for (const r of reasons || []) {
    const t = r.toLowerCase();
    const m = MECH_KEYS.find(([k]) => t.includes(k))?.[1];
    if (m && !out.includes(m)) out.push(m);
  }
  return out;
}
/** Nazwa zjawiska do nagłówka: zima z mechanizmem („Gołoledź”, „Śnieg i mróz”), pozostałe bez zmian. */
export function hazardLabel(h: { hazard: string; name: string; reasons?: string[] }): string {
  if (h.hazard !== "cold") return h.name;
  const m = coldMechs(h.reasons);
  if (!m.length) return h.name;
  const s = m.length > 1 ? `${m.slice(0, -1).join(", ")} i ${m[m.length - 1]}` : m[0];
  return s[0].toUpperCase() + s.slice(1);
}
