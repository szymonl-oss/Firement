import React, { useEffect, useRef, useState } from "react";
import { get, RISK_COLORS } from "./api";
import { modeInfo, useApp } from "./context";

/** Wspólne drobne komponenty: poziom zagrożenia, okruszki obszaru, baner i przełącznik trybu, wybór obszaru. */

export const LEVEL_NAMES = ["brak", "niskie", "umiarkowane", "wysokie", "bardzo wysokie"];
export const HZ_ICON: Record<string, string> = { wildfire: "🔥", flood: "🌊", wind: "🌪", heat: "☀", cold: "❄" };
export const LEVEL_OF: Record<string, string> = { pl: "kraj", woj: "województwo", kppsp: "komenda PSP", gmi: "gmina" };

/** Poziom zawsze słowem + kolorem (nigdy sam kolor). */
export function LevelChip({ level, hazard, label }: { level: number; hazard?: string | null; label?: string }) {
  return (
    <span className={`chip lvl-chip lvl-${level}`}>
      {hazard ? `${HZ_ICON[hazard] ?? ""} ` : ""}{label ?? LEVEL_NAMES[level] ?? "—"}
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
  const { mode, deltaMeta, rday, setMode } = useApp();
  if (!mode) return null;
  const m = modeInfo(mode, deltaMeta);
  return (
    <div className={`mode-banner ${m.kind}`} role="status">
      <b>{m.kind === "replay" ? "ODTWORZENIE" : "ĆWICZENIE"}</b>
      <span>{m.name}{m.kind === "replay" && rday ? ` · wydanie z ${rday}` : ""} — {m.kind === "replay" ? "dane archiwalne, nie stan bieżący" : "dane syntetyczne, nie stan rzeczywisty"}</span>
      <button className="link" onClick={() => setMode("")}>wróć do stanu rzeczywistego</button>
    </div>
  );
}

export function ModeSelect() {
  const { mode, setMode, deltaMeta } = useApp();
  return (
    <label className={`mode-select ${mode ? "on" : ""}`} title="Tryb pracy: stan rzeczywisty, ćwiczenie albo odtworzenie zdarzenia">
      <span className="eyebrow">tryb</span>
      <select value={mode} onChange={(e) => setMode(e.target.value)} aria-label="Tryb pracy">
        <option value="">Stan rzeczywisty</option>
        {(deltaMeta?.scenarios || []).map((s: any) => <option key={s.id} value={s.id}>Ćwiczenie: {s.name.split(" — ")[0]}</option>)}
        {(deltaMeta?.replays || []).map((s: any) => <option key={s.id} value={s.id}>Odtworzenie: {s.name.split(" — ")[1] || s.name}</option>)}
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
          <label className="toggle small"><input type="checkbox" checked={remember} onChange={() => setRemember(!remember)} />zapamiętaj jako mój obszar</label>
          {myArea && myArea !== areaId && !first && <button className="link" onClick={() => { go("pulpit", { area: myArea }); onClose(); }}>wróć do mojego obszaru</button>}
          <button className="link" onClick={onClose}>{first ? "pomiń — cała Polska" : "zamknij"}</button>
        </div>
      </div>
    </div>
  );
}
