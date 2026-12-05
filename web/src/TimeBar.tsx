import React, { useState } from "react";
import { useApp } from "./context";
import { hourLabel } from "./Delta";

/** Jedna oś czasu mapy sytuacyjnej: najbliższe godziny (nowcast, tylko stan rzeczywisty) · dziś / +24 / +48 / +72 h ·
 *  dzień historyczny (pożary i ryzyko). Ten sam moment steruje wszystkimi warstwami.
 *  Domyślnie zwinięta do jednego przycisku z bieżącym momentem — nie zasłania mapy. */

const addDays = (d: string, n: number) => new Date(Date.parse(d) + n * 864e5).toISOString().slice(0, 10);
const daysBetween = (a: string, b: string) => Math.round((Date.parse(b) - Date.parse(a)) / 864e5);

export default function TimeBar({ ncMeta }: { ncMeta: any }) {
  const { time, setTime, mode, deltaMeta, fireMeta, rday, setRday, fireReplay, setMode } = useApp();
  const replay = mode ? deltaMeta?.replays?.find((s: any) => s.id === mode) : null;
  const today = deltaMeta?.issued || fireMeta?.default_day || new Date().toISOString().slice(0, 10);
  const base = replay && rday ? rday : today;
  const hours: string[] = ncMeta?.hours || [];
  const staticDays: string[] | null = fireMeta?.static_days || null;
  const hist = time.kind === "hist";
  const from = fireMeta?.risk_from, to = fireMeta?.risk_to;

  const [open, setOpen] = useState(false);
  const now = hist ? `dzień ${time.t}` : time.kind === "h" ? `+${time.h} h` : `${time.k === 0 ? (replay ? "dzień wydania" : "dziś") : `+${time.k * 24} h`} ${addDays(base, time.k || 0).slice(5)}`;
  if (!open && !replay) return (
    <button className={`timebar timebar-chip btn small${time.kind === "d" && time.k === 0 ? "" : " tb-chip-on"}`} onClick={() => setOpen(true)}
      aria-expanded={false} title="Moment, który pokazuje mapa: najbliższe godziny, dziś, +24/48/72 h albo dzień z przeszłości">
      Moment: <b>{now}</b> ▴</button>);
  return (
    <div className="timebar timebar-v2" role="group" aria-label="Oś czasu">
      <div className="tb-row">
        <span className="eyebrow tb-label">moment</span>
        <div className="seg tb-seg">
          {!mode && hours.length > 0 && (
            <button className={time.kind === "h" ? "on" : ""} onClick={() => setTime("h0")}
              title="Nowcast: godzinowa prognoza ICON-D2/ICON-EU na najbliższe 12 h (porywy, burze, nawalny opad)">najbliższe 12 h</button>
          )}
          {!fireReplay && [0, 1, 2, 3].map((k) => (
            <button key={k} className={time.kind === "d" && time.k === k ? "on" : ""} onClick={() => setTime(`d${k}`)}>
              {k === 0 ? (replay ? "dzień wydania" : "dziś") : `+${k * 24} h`}<small> {addDays(base, k).slice(5)}</small>
            </button>
          ))}
          <button className={hist ? "on" : ""} onClick={() => !hist && setTime(staticDays?.[0] && staticDays[0] !== today ? staticDays[0] : addDays(today, -1))}
            title="Dzień z przeszłości: pożary, wykrycia i ryzyko pożarowe">historia…</button>
        </div>
        {fireReplay && <button className="link small" onClick={() => setMode("")}>← wróć do stanu rzeczywistego</button>}
        {!replay && <button className="link small tb-close" onClick={() => setOpen(false)} aria-label="Zwiń oś czasu">zwiń ▾</button>}
      </div>

      {time.kind === "h" && hours.length > 0 && (
        <div className="tb-row">
          <input type="range" min={0} max={hours.length - 1} value={Math.min(time.h, hours.length - 1)} onChange={(e) => setTime(`h${e.target.value}`)}
            aria-label="Godzina prognozy" />
          <span className="small tb-val"><b>{hourLabel(hours[Math.min(time.h, hours.length - 1)])}</b> <span className="muted">· +{time.h} h · przebieg {hourLabel(ncMeta.run_at)}</span></span>
        </div>
      )}
      {hist && (
        <div className="tb-row">
          {staticDays ? (
            <div className="seg">
              {staticDays.map((d) => <button key={d} className={time.t === d ? "on" : ""} onClick={() => setTime(d)}>{d}</button>)}
            </div>
          ) : from && to ? (
            <>
              <input type="range" min={0} max={daysBetween(from, to)} value={Math.max(0, Math.min(daysBetween(from, time.t), daysBetween(from, to)))}
                onChange={(e) => setTime(addDays(from, +e.target.value))} aria-label="Dzień historyczny" />
              <input type="date" min={from} max={to} value={time.t} onChange={(e) => e.target.value && setTime(e.target.value)} aria-label="Data" />
            </>
          ) : null}
        </div>
      )}
      {replay && (
        <div className="tb-row">
          <span className="eyebrow tb-label">wydanie</span>
          <input type="range" min={0} max={replay.days.length - 1} value={Math.max(0, replay.days.indexOf(rday))}
            onChange={(e) => { setRday(replay.days[+e.target.value]); setTime("d0"); }} aria-label="Dzień wydania" />
          <span className="small tb-val"><b>{rday}</b> <span className="muted">rano · {replay.days[0]} … {replay.days[replay.days.length - 1]}</span></span>
        </div>
      )}
      <div className="small muted tb-note">
        {hist ? <>Dzień {time.t}: pożary, wykrycia i ryzyko pożarowe; zagrożenia Delta — z archiwum wydań, jeśli jest wydanie z tego dnia.</>
          : time.kind === "h" ? <>Zagrożenia: godzina prognozy · ryzyko pożaru: {time.fireDay} · pożary do {time.incEnd}.</>
          : <>Zagrożenia i ryzyko pożaru: {time.fireDay}{time.k > 0 ? " (prognoza)" : ""} · pożary do {time.incEnd}.</>}
      </div>
    </div>
  );
}
