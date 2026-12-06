import React, { useEffect, useState } from "react";
import { STATIC, get } from "../api";
import type { Detail } from "./store";

type Wx = { brief: string; labels: string[]; usable_for_auto: boolean;
  now: Record<string, { value?: number | null; near?: boolean; label?: string; station?: string; source?: string; km?: number; age_min?: number }>;
  forecast: { label: string | null; run: string | null; rows: { in_h: number; value: Record<string, number | null> }[] };
  skill: Record<string, { mae: number; n: number; days: number; scope: string; lead_h: number } | null>;
  evidence: { source: string; id?: string; time?: string; value?: string; method?: string }[] };
type Obj = { id: string; nazwa: string | null; nazwa_rodzaju: string; kategoria: string; odleglosc_m: number; zrodlo: string;
  identyfikator: string; potwierdzone?: string; strefa_zalewowa_isok?: string | null };
type Near = { liczba: number; wg_kategorii: Record<string, number>; obiekty: Obj[]; pominiete: number; uwaga: string; uwaga_limit?: string };

const CAT: Record<string, [string, string]> = { ludzie: ["Ludzie", "#d64545"], materialy: ["Materiały niebezpieczne", "#8e44ad"],
  pozar: ["Pożar i wybuch", "#e67e22"], dziedzictwo: ["Zabytki", "#a0782c"], krytyczna: ["Infrastruktura krytyczna", "#2c7fb8"],
  dostep: ["Woda i dostęp", "#16a085"] };

/** Pogoda w miejscu zdarzenia (pomiar przed prognozą, z odległością i wiekiem) i obiekty ważne dla PSP w promieniu —
 *  każda liczba ze źródłem; braki opisane wprost. W demo statycznym (bez serwera) tylko informacja. */
export function WxObjSection({ d }: { d: Detail }) {
  const [wx, setWx] = useState<Wx | null>(null);
  const [obj, setObj] = useState<Near | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    if (STATIC) return;
    let on = true;
    get<Wx>(`/api/wx/point?lat=${d.lat}&lon=${d.lon}&hours=6`).then((r) => on && setWx(r)).catch((e) => on && setErr(String(e?.message || e)));
    get<Near>(`/api/objects/psp?lat=${d.lat}&lon=${d.lon}&km=1&limit=30`).then((r) => on && setObj(r)).catch(() => on && setObj(null));
    return () => { on = false; };
  }, [d.lat, d.lon]);
  if (STATIC) {
    return (
      <details className="info-box wx-box" data-testid="wx-box">
        <summary>Pogoda i obiekty w pobliżu</summary>
        <p className="small muted">W demo pogoda zdarzenia pochodzi ze scenariusza ćwiczenia (etykieta „ćwiczenie”). W wersji z serwerem tutaj jest
          pomiar z najbliższej stacji IMGW / DWD / ČHMÚ (odległość, wiek), prognoza ICON z DWD skorygowana o zmierzony błąd i obiekty
          ważne dla PSP z OSM, BDOT10k, rejestrów NID i RSPO/SIO oraz wykazu Seveso — każdy ze źródłem.</p>
        <SkillMeasured />
      </details>
    );
  }
  return (
    <>
      <details className="info-box wx-box" data-testid="wx-box" open>
        <summary>Pogoda w miejscu zdarzenia</summary>
        {err && <p className="small err">Nie udało się pobrać: {err}</p>}
        {!wx && !err && <p className="small muted">…</p>}
        {wx && <>
          <p className="small wx-now">{wx.brief}</p>
          {wx.labels.length > 0 && <p className="small">{wx.labels.map((l) => <span key={l} className="basis-lab warn">{l}</span>)}</p>}
          {wx.forecast.rows.length > 0 && (
            <table className="small">
              <thead><tr><th>za</th><th>wiatr km/h</th><th>z kier.</th><th>poryw</th><th>°C</th><th>opad mm</th></tr></thead>
              <tbody>{wx.forecast.rows.filter((r) => r.in_h >= 0).slice(0, 7).map((r) => (
                <tr key={r.in_h}><td>{r.in_h} h</td><td>{fmt(r.value.wind)}</td><td>{fmt(r.value.wdir)}°</td><td>{fmt(r.value.gust)}</td>
                  <td>{fmt(r.value.temp)}</td><td>{fmt(r.value.precip, 1)}</td></tr>))}</tbody>
            </table>)}
          {wx.forecast.label && <p className="small muted">Prognoza: {wx.forecast.label}{wx.forecast.run ? `, bieg ${new Date(wx.forecast.run).toLocaleString("pl-PL", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" })}` : ""}
            {skillText(wx.skill)}</p>}
          <details className="prop-basis small"><summary>Na podstawie ({wx.evidence.length})</summary>
            <ul>{wx.evidence.map((e, k) => <li key={k}><b>{e.source}</b>{e.id ? ` · ${e.id}` : ""}{e.value ? ` · ${e.value}` : ""}
              {e.time ? <span className="muted"> · {e.time}</span> : null}{e.method ? <span className="muted"> · {e.method}</span> : null}</li>)}</ul>
          </details>
        </>}
      </details>
      <details className="info-box obj-box" data-testid="obj-box">
        <summary>Obiekty ważne dla PSP w promieniu 1 km{obj ? ` (${obj.liczba})` : ""}</summary>
        {!obj ? <p className="small muted">…</p> : <>
          <p className="small">{Object.entries(obj.wg_kategorii).map(([c, n]) => (
            <span key={c} className="chip"><span className="obj-cat" style={{ background: CAT[c]?.[1] }} />{CAT[c]?.[0] || c}: {n}</span>))}</p>
          <ul className="small">{obj.obiekty.map((o) => (
            <li key={o.id}><span className="obj-cat" style={{ background: CAT[o.kategoria]?.[1] }} />
              {o.nazwa ? <><b>{o.nazwa}</b> — </> : null}{o.nazwa_rodzaju}, {o.odleglosc_m} m
              <span className="muted"> · {o.zrodlo}{o.potwierdzone ? ` (też w: ${o.potwierdzone})` : ""}{o.strefa_zalewowa_isok ? ` · strefa zalewowa ${o.strefa_zalewowa_isok}` : ""}</span></li>))}</ul>
          {obj.pominiete > 0 && <p className="small muted">…i {obj.pominiete} kolejnych.</p>}
          {obj.uwaga_limit && <p className="small muted">{obj.uwaga_limit}</p>}
          <p className="small demo-note">{obj.uwaga}</p>
        </>}
      </details>
    </>
  );
}

function fmt(v: number | null | undefined, dec = 0): string {
  return v == null ? "—" : v.toFixed(dec).replace(".", ",");
}

function skillText(s: Wx["skill"]): string {
  const w = s?.wind_3, g = s?.gust_3;
  const part = (x: typeof w, name: string) => x ? `${name} ±${fmt(x.mae, 1)} km/h (${x.n} porównań, ${x.scope})` : null;
  const t = [part(w, "wiatr"), part(g, "poryw")].filter(Boolean);
  return t.length ? ` · zmierzony błąd z ${(w || g)!.days} dni, wyprzedzenie do 6 h: ${t.join(", ")}` : " · błąd prognozy jeszcze nie zmierzony";
}

type SkillRow = { model: string; field: string; b0: number; b1: number; n: number; mae: number; bias: number; stations: number };
type Skill = { generated: string; days: number; from: string | null; to: string | null; stations: number; preliminary: boolean;
  sources: { source: string; stations: number }[]; rows: SkillRow[]; units: Record<string, string>; method: string };
const FIELD: Record<string, string> = { gust: "poryw", wind: "wiatr", wdir: "kierunek", temp: "temperatura", rh: "wilgotność", precip: "opad" };

/** Zmierzony błąd prognozy ICON na stacjach (potok godzinny wx-hourly) — prawdziwe liczby, także w demo. */
export function SkillMeasured() {
  const [sk, setSk] = useState<Skill | null | undefined>(undefined);
  useEffect(() => {
    let on = true;
    fetch("/data/wx/skill.json").then((r) => (r.ok ? r.json() : null)).then((j) => on && setSk(j)).catch(() => on && setSk(null));
    return () => { on = false; };
  }, []);
  if (sk === undefined) return null;
  if (!sk || !sk.days || !sk.rows.length)
    return <p className="small muted" data-testid="wx-skill" data-days="0">Zmierzony błąd prognozy: jeszcze brak pomiarów (potok godzinny dopiero zbiera dane).</p>;
  const pick = (m: string, f: string) => sk.rows.find((r) => r.model === m && r.field === f && r.b0 === 0) || null;
  const models = Array.from(new Set(sk.rows.map((r) => r.model))).sort();
  return (
    <div className="small" data-testid="wx-skill" data-days={sk.days}>
      <p><b>Zmierzony błąd prognozy ICON (0–6 h)</b> — z {sk.days} {sk.days === 1 ? "doby" : "dób"} ({sk.from} – {sk.to}), {sk.stations} stacji
        {sk.preliminary && <span className="basis-lab warn">miara wstępna (&lt; 30 dób)</span>}</p>
      <table className="small">
        <thead><tr><th>model</th>{["gust", "wind", "wdir", "temp", "rh"].map((f) => <th key={f}>{FIELD[f]}</th>)}</tr></thead>
        <tbody>{models.map((m) => (
          <tr key={m}><td>{m.toUpperCase()}</td>{["gust", "wind", "wdir", "temp", "rh"].map((f) => {
            const r = pick(m, f);
            return <td key={f} title={r ? `${r.n} par, ${r.stations} stacji, obciążenie ${r.bias > 0 ? "+" : ""}${r.bias}` : "brak par"}>
              {r ? `±${r.mae.toLocaleString("pl-PL", { maximumFractionDigits: f === "wdir" ? 0 : 1 })} ${sk.units[f] || ""}` : "—"}</td>;
          })}</tr>))}</tbody>
      </table>
      <p className="muted">Stacje: {sk.sources.map((x) => `${x.source} ${x.stations}`).join(", ")}. {sk.method}.</p>
    </div>
  );
}
